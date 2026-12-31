from __future__ import annotations
import json
import logging
import math
import queue
import threading
import time
from pathlib import Path
from typing import Callable, Protocol, runtime_checkable

from raceflag.clock import local_minutes
from raceflag.led_modes import MODES, decide_output, in_window, scale_rgb

logger = logging.getLogger(__name__)

PREVIEW_TIMEOUT_S = 60.0  # a lamp preview with no update for this long ends on its own


@runtime_checkable
class LEDStrip(Protocol):
    def begin(self) -> None: ...
    def set_pixel(self, n: int, r: int, g: int, b: int) -> None: ...
    def show(self) -> None: ...
    def num_pixels(self) -> int: ...
    def fill(self, r: int, g: int, b: int) -> None: ...


class MockStrip:
    def __init__(self, count: int):
        self._count = count
        self.pixels: list[tuple[int, int, int]] = [(0, 0, 0)] * count
        self.show_calls = 0

    def begin(self) -> None:
        pass

    def set_pixel(self, n: int, r: int, g: int, b: int) -> None:
        if 0 <= n < self._count:
            self.pixels[n] = (r, g, b)

    def show(self) -> None:
        self.show_calls += 1

    def num_pixels(self) -> int:
        return self._count

    def fill(self, r: int, g: int, b: int) -> None:
        for i in range(self._count):
            self.set_pixel(i, r, g, b)

    def get_pixels(self) -> list[tuple[int, int, int]]:
        return list(self.pixels)


class LEDController:
    _CONTINUOUS_ANIMATIONS = frozenset({"red_flag", "yellow_flag", "safety_car", "virtual_sc"})

    def __init__(self, strip: LEDStrip, effects_path: Path, delay_seconds: float = 0.0,
                 is_session_live: Callable[[], bool] | None = None):
        self._strip = strip
        self._effects_path = Path(effects_path)
        self._delay_seconds = delay_seconds
        self._effects: dict = self._load_effects()
        self._effects_mtime: float = 0.0
        self._queue: queue.Queue = queue.Queue()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._idle_active: bool = True
        self._timed_effect: str = ""
        self._timed_effect_expiry: float = 0.0
        self._active_animation: str = ""  # continuous animation, no auto-expiry
        # LED modes (feature 014). Mode is runtime-only and always starts as "on".
        self._is_session_live: Callable[[], bool] = is_session_live or (lambda: False)
        self._mode: str = "on"
        self._schedule: tuple[int, int] = (8 * 60, 23 * 60)
        self._timezone: str = ""
        self._lamp: tuple[str, int] = ("#FFFFFF", 100)
        self._lamp_use_schedule: bool = False
        self._preview: tuple[str, int] | None = None
        self._preview_expiry: float = 0.0
        self._preview_lock = threading.Lock()  # guards _preview/_preview_expiry across threads
        self._local_minutes: int = 0
        self._local_minutes_at: float = float("-inf")

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            if self._thread.is_alive():
                import logging
                logging.getLogger(__name__).warning("LED controller thread did not stop within 2s")

    def set_delay(self, seconds: float) -> None:
        self._delay_seconds = seconds

    def get_pixel_state(self) -> list[tuple[int, int, int]] | None:
        get_pixels = getattr(self._strip, "get_pixels", None)
        return get_pixels() if get_pixels else None

    def get_segment_breaks(self) -> list[int]:
        """Return the last pixel index of each segment except the final one."""
        first_effect = next(iter(self._effects.values()), {})
        segments = first_effect.get("segments", [])
        return [seg["end"] for seg in segments[:-1]] if len(segments) > 1 else []

    def _flush_queue(self) -> None:
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def _flush_queue_before(self, cutoff: float) -> None:
        """Flush only items that arrived strictly before `cutoff`; keep newer ones."""
        keepers = []
        while not self._queue.empty():
            try:
                item = self._queue.get_nowait()
                if item[1] >= cutoff:
                    keepers.append(item)
            except queue.Empty:
                break
        for item in keepers:
            self._queue.put(item)

    def set_hotspot_mode(self, active: bool) -> None:
        if active:
            self._flush_queue()
            self._timed_effect = ""
            self._active_animation = "hotspot"
            self._idle_active = False
        else:
            self._active_animation = ""
            self._idle_active = True

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        self._mode = mode

    def set_schedule(self, on_min: int, off_min: int) -> None:
        self._schedule = (on_min, off_min)

    def set_timezone(self, tz_name: str) -> None:
        self._timezone = tz_name
        self._local_minutes_at = float("-inf")  # recompute on the next tick

    def set_lamp(self, hex_color: str, brightness: int) -> None:
        self._lamp = (hex_color, brightness)

    def set_lamp_use_schedule(self, enabled: bool) -> None:
        self._lamp_use_schedule = enabled

    def start_preview(self, hex_color: str, brightness: int) -> None:
        with self._preview_lock:
            self._preview = (hex_color, brightness)
            self._preview_expiry = time.monotonic() + PREVIEW_TIMEOUT_S

    def end_preview(self) -> None:
        with self._preview_lock:
            self._preview = None

    def set_idle(self, active: bool) -> None:
        if active:
            self._flush_queue()
            self._active_animation = ""
            # _timed_effect is intentionally not cleared — checkered, race_start, and
            # track_clear should play their full duration even when the session ends
            # immediately after (e.g. SessionStatus Finished arrives within seconds of
            # the checkered RC message). The _run loop transitions to idle naturally
            # when the timed effect expires.
        self._idle_active = active

    def force_idle(self) -> None:
        """Return to idle immediately, cutting any timed effect short. Used by the Idle test button."""
        self._flush_queue()
        self._timed_effect = ""
        self._active_animation = ""
        self._idle_active = True

    def trigger(self, flag_state: str) -> None:
        self._queue.put((flag_state, time.monotonic()))

    def trigger_at(self, flag_state: str, arrival: float) -> None:
        """Like trigger, with an explicit arrival time. Used to re-time queued flags after a delay change."""
        self._queue.put((flag_state, arrival))

    def force_trigger(self, flag_state: str) -> None:
        """Trigger immediately, bypassing the delay queue. Used by test buttons."""
        self._flush_queue()
        self._timed_effect = ""
        self._idle_active = False
        if flag_state in self._CONTINUOUS_ANIMATIONS:
            self._active_animation = flag_state
        else:
            self._queue.put((flag_state, time.monotonic() - self._delay_seconds))

    def trigger_timed(self, flag_state: str, duration: float, flush_before: float | None = None) -> None:
        # flush_before: when set, only discard queue items that arrived before that timestamp.
        # Items queued after the status was received (during the LED delay window) are preserved
        # so they can override this timed effect when their delay expires.
        if flush_before is not None:
            self._flush_queue_before(flush_before)
        else:
            self._flush_queue()
        self._timed_effect_expiry = time.monotonic() + duration
        self._timed_effect = flag_state
        self._idle_active = False
        self._active_animation = ""

    def _hex_to_rgb(self, hex_color: str) -> tuple[int, int, int]:
        h = hex_color.lstrip("#")
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

    def _load_effects(self) -> dict:
        try:
            mtime = self._effects_path.stat().st_mtime
            data = json.loads(self._effects_path.read_text())
            self._effects_mtime = mtime
            return data
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return {}

    def _maybe_reload_effects(self) -> None:
        try:
            mtime = self._effects_path.stat().st_mtime
            if mtime != self._effects_mtime:
                loaded = self._load_effects()
                if loaded:
                    self._effects = loaded
        except OSError:
            pass

    def _apply_effect(self, flag_state: str) -> None:
        effect = self._effects.get(flag_state)
        if not effect:
            return
        for seg in effect.get("segments", []):
            r, g, b = self._hex_to_rgb(seg["color"])
            pattern = seg.get("pattern", "solid")
            start, end = seg["start"], seg["end"]
            if pattern == "solid":
                for i in range(start, min(end + 1, self._strip.num_pixels())):
                    self._strip.set_pixel(i, r, g, b)
            elif pattern in ("blink", "pulse", "chase", "rainbow"):
                for i in range(start, min(end + 1, self._strip.num_pixels())):
                    self._strip.set_pixel(i, r, g, b)
        self._strip.show()

    def _step_red_flag_animation(self) -> None:
        """Rolling wave in red — half-rectified sine so pixels go fully dark between peaks."""
        t = time.monotonic()
        wave_length = 14.0  # ~1.5 cycles across 21 LEDs
        speed = 1.5         # cycles per second
        for i in range(self._strip.num_pixels()):
            phase = (i / wave_length - t * speed) * 2 * math.pi
            brightness = max(0.0, math.sin(phase))
            self._strip.set_pixel(i, int(255 * brightness), 0, 0)
        self._strip.show()

    def _step_virtual_sc_animation(self) -> None:
        """All LEDs flash yellow on/off every 0.5 seconds."""
        t = time.monotonic()
        on = int(t * 2) % 2 == 0
        for i in range(self._strip.num_pixels()):
            self._strip.set_pixel(i, 255 if on else 0, 215 if on else 0, 0)
        self._strip.show()

    def _step_safety_car_animation(self) -> None:
        """Segments 1+2 and segment 3 alternate yellow every 0.5 seconds."""
        t = time.monotonic()
        seg12_on = int(t * 2) % 2 == 0  # flips every 0.5 s
        for i in range(self._strip.num_pixels()):
            on = seg12_on if i <= 16 else not seg12_on
            self._strip.set_pixel(i, 255 if on else 0, 215 if on else 0, 0)
        self._strip.show()

    def _step_yellow_flag_animation(self) -> None:
        """Rolling wave in yellow — half-rectified sine so pixels go fully dark between peaks."""
        t = time.monotonic()
        wave_length = 14.0
        speed = 1.5
        for i in range(self._strip.num_pixels()):
            phase = (i / wave_length - t * speed) * 2 * math.pi
            brightness = max(0.0, math.sin(phase))
            self._strip.set_pixel(i, int(255 * brightness), int(215 * brightness), 0)
        self._strip.show()

    def _step_track_clear_animation(self) -> None:
        """Alternates all LEDs between green and red every 0.5 seconds."""
        t = time.monotonic()
        if int(t * 2) % 2 == 0:
            r, g, b = 0, 255, 0
        else:
            r, g, b = 255, 0, 0
        for i in range(self._strip.num_pixels()):
            self._strip.set_pixel(i, r, g, b)
        self._strip.show()

    def _step_checkered_animation(self) -> None:
        """Rolling wave in white — half-rectified sine so pixels go fully dark between peaks."""
        t = time.monotonic()
        wave_length = 14.0
        speed = 1.5
        for i in range(self._strip.num_pixels()):
            phase = (i / wave_length - t * speed) * 2 * math.pi
            brightness = max(0.0, math.sin(phase))
            v = int(255 * brightness)
            self._strip.set_pixel(i, v, v, v)
        self._strip.show()

    def _step_race_start_animation(self) -> None:
        """Flashes all LEDs green at 2 Hz for the race start."""
        t = time.monotonic()
        on = int(t * 4) % 2 == 0  # 4 transitions/sec → 2 Hz
        r, g, b = (0, 255, 0) if on else (0, 0, 0)
        for i in range(self._strip.num_pixels()):
            self._strip.set_pixel(i, r, g, b)
        self._strip.show()

    def _step_hotspot_animation(self) -> None:
        """All LEDs flash white at 1 Hz to indicate setup/hotspot mode."""
        t = time.monotonic()
        on = int(t) % 2 == 0
        v = 255 if on else 0
        for i in range(self._strip.num_pixels()):
            self._strip.set_pixel(i, v, v, v)
        self._strip.show()

    def _step_idle_animation(self) -> None:
        """Chase effect: red on segments 1+2 (shared period), white on segment 3."""
        t = time.monotonic()
        # Segments 1+2 share a cycle period so they loop in sync regardless of length.
        # Segment 3 runs independently at its own rate.
        SHARED_PERIOD = 2.75  # seconds per cycle for segments 1 & 2
        SEG3_PERIOD   = 1.0
        tail = 2

        _IDLE_SEGMENTS = [
            (0,  10, 255,   0,   0, SHARED_PERIOD),
            (11, 16, 255,   0,   0, SHARED_PERIOD),
            (17, 20, 255, 255, 255, SEG3_PERIOD),
        ]

        for i in range(self._strip.num_pixels()):
            self._strip.set_pixel(i, 0, 0, 0)

        for start, end, r, g, b, period in _IDLE_SEGMENTS:
            length = end - start + 1
            head = int((t % period) / period * length)
            for j in range(tail + 1):
                idx = (head - j) % length
                fade = 1.0 - j / (tail + 1)
                self._strip.set_pixel(
                    start + idx,
                    int(r * fade), int(g * fade), int(b * fade),
                )

        self._strip.show()

    def _drain_queue(self) -> None:
        now = time.monotonic()
        # Snapshot the queue so items not yet due can be re-enqueued without blocking trigger().
        pending = []
        while not self._queue.empty():
            try:
                pending.append(self._queue.get_nowait())
            except queue.Empty:
                break
        for flag_state, arrival in pending:
            waited = now - arrival
            if waited >= self._delay_seconds:
                logger.info("LED firing: %s  waited=%.1fs delay=%.1fs", flag_state, waited, self._delay_seconds)
                self._idle_active = False
                self._timed_effect = ""
                if flag_state in self._CONTINUOUS_ANIMATIONS:
                    self._active_animation = flag_state
                else:
                    self._active_animation = ""
                    if self._mode != "off":
                        self._apply_effect(flag_state)
            else:
                logger.debug("LED holding: %s  waited=%.1fs remaining=%.1fs", flag_state, waited, self._delay_seconds - waited)
                self._queue.put((flag_state, arrival))

    def _current_local_minutes(self) -> int:
        # The schedule has minute resolution; recomputing once a second is plenty.
        now = time.monotonic()
        if now - self._local_minutes_at >= 1.0:
            self._local_minutes = local_minutes(self._timezone)
            self._local_minutes_at = now
        return self._local_minutes

    def _decide_output(self) -> str:
        now = time.monotonic()
        with self._preview_lock:
            if self._preview is not None and now >= self._preview_expiry:
                self._preview = None
        if self._timed_effect and now >= self._timed_effect_expiry:
            self._timed_effect = ""
            self._idle_active = True
        scheduled_on = True
        if self._mode == "auto" or (self._mode == "lamp" and self._lamp_use_schedule):
            scheduled_on = in_window(self._current_local_minutes(), *self._schedule)
        return decide_output(
            mode=self._mode,
            session_live=self._is_session_live(),
            effect_active=bool(self._timed_effect or self._active_animation),
            scheduled_on=scheduled_on,
            preview_active=self._preview is not None,
        )

    def _fill(self, r: int, g: int, b: int) -> None:
        self._strip.fill(r, g, b)
        self._strip.show()

    def _render_flag_or_idle(self) -> None:
        """Existing flag / timed-effect / idle-chase rendering ("normal" output)."""
        if self._timed_effect:
            if self._timed_effect in ("race_start", "green_flag"):
                self._step_race_start_animation()
            elif self._timed_effect == "checkered":
                self._step_checkered_animation()
            else:
                self._step_track_clear_animation()
        elif self._active_animation:
            if self._active_animation == "red_flag":
                self._step_red_flag_animation()
            elif self._active_animation == "yellow_flag":
                self._step_yellow_flag_animation()
            elif self._active_animation == "safety_car":
                self._step_safety_car_animation()
            elif self._active_animation == "virtual_sc":
                self._step_virtual_sc_animation()
        elif self._idle_active:
            self._step_idle_animation()

    def _tick(self) -> None:
        """Render one frame."""
        self._maybe_reload_effects()
        self._drain_queue()
        if self._active_animation == "hotspot":
            self._step_hotspot_animation()
            return
        output = self._decide_output()
        if output == "dark":
            self._fill(0, 0, 0)
        elif output == "lamp_preview":
            # The preview may end on another thread between decide and here.
            self._fill(*scale_rgb(*(self._preview or self._lamp)))
        elif output == "lamp":
            self._fill(*scale_rgb(*self._lamp))
        else:
            self._render_flag_or_idle()

    def _run(self) -> None:
        while not self._stop_event.is_set():
            self._tick()
            time.sleep(0.05)
