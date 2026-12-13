from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

import httpx

from raceflag.f1_account import LOGIN_NEEDED, auth_headers
from raceflag.state import TRACK_STATUS_MAP

logger = logging.getLogger(__name__)

BASE_URL = "https://livetiming.formula1.com/static"

# All streams consumed by live mode — replayed identically so state stays in sync
REPLAY_STREAMS = [
    "TrackStatus",
    "RaceControlMessages",
    "SessionInfo",
    "SessionStatus",
    "WeatherData",
    "TimingData",
    "TimingAppData",
    "DriverList",
    "LapCount",
    "ExtrapolatedClock",
]


# HH:MM:SS.mmm, with a days prefix once a stream passes 24 h (D.HH:MM:SS.mmm)
_TS_PREFIX = re.compile(r"(?:\d+\.)?\d\d:\d\d:\d\d\.\d{3}")

# A race never goes this long without data, so anything before such a gap is an earlier session.
_SESSION_GAP_S = 6 * 3600


def _parse_ts(ts: str) -> float:
    h, m, s = ts.split(":")
    days, _, h = h.rpartition(".")
    return int(days or 0) * 86400 + int(h) * 3600 + int(m) * 60 + float(s)


def _parse_jsonstream_line(line: str) -> tuple[float, dict] | None:
    line = line.strip()
    match = _TS_PREFIX.match(line)
    if match is None:
        return None
    try:
        ts = _parse_ts(match.group())
        payload = json.loads(line[match.end():])
        return ts, payload
    except (ValueError, json.JSONDecodeError):
        return None


def _drop_earlier_session(
    events: list[tuple[float, str, dict]],
) -> list[tuple[float, str, dict]]:
    """Drop everything before the last long gap in a time-sorted event list."""
    for i in range(len(events) - 1, 0, -1):
        if events[i][0] - events[i - 1][0] >= _SESSION_GAP_S:
            logger.info("Dropped %d events from an earlier session", i)
            return events[i:]
    return events


def _finished(session: dict, now: datetime) -> bool:
    """True once the session's scheduled end has passed. Index times are local to the track."""
    try:
        local = datetime.fromisoformat(session.get("EndDate") or session["StartDate"])
        offset = session.get("GmtOffset") or "00:00:00"
        sign = -1 if offset.startswith("-") else 1
        hours, minutes = offset.lstrip("+-").split(":")[:2]
        utc = local - sign * timedelta(hours=int(hours), minutes=int(minutes))
    except (KeyError, ValueError):
        return False
    return utc.replace(tzinfo=timezone.utc) <= now


def _session_status(data: dict) -> str:
    return str(data.get("Status") or data.get("Message") or "").strip()


def _clock_seconds(text: str) -> int | None:
    try:
        h, m, s = str(text).split(":")
        return int(h) * 3600 + int(m) * 60 + int(float(s))
    except ValueError:
        return None


END_AFTER_SECONDS = 120  # a replay plays this long past the end of its session


class F1LoginRequired(Exception):
    """The archive refused the request (401/403): the F1 login is missing, expired or not accepted."""

    def __init__(self) -> None:
        super().__init__(LOGIN_NEEDED)


_LOGIN_REFUSED = (401, 403)


class ReplayManager:
    def __init__(
        self,
        on_feed: Callable[[str, dict, bool], None] | None = None,
        get_token: Callable[[], str] | None = None,
    ) -> None:
        # Returns the saved F1 login token ("" when signed out); sent with archive requests.
        self._get_token = get_token or (lambda: "")
        # Called with (topic, data, is_snapshot) for every replayed event.
        # When set, all topics route through the same F1Listener that live mode uses,
        # so LED callbacks, weather, positions, and session state all update identically.
        self._on_feed = on_feed
        # (race_time_seconds, topic, payload) — sorted chronologically, anchored to lights-out
        self._events: list[tuple[float, str, dict]] = []
        self._session_name: str = ""
        self._play_wall_origin: float = 0.0
        self._paused: bool = False
        self._pause_wall: float = 0.0
        self._sync_offset: float = 0.0
        self._task: asyncio.Task | None = None
        self._last_pre_race_track_status: dict | None = None
        # Streams finished (downloaded, skipped or failed) in the current or last load.
        self._streams_done: int = 0
        # Jump (feature 006): how this session can be jumped through, and where playback starts.
        self.jump_info: dict | None = None
        self._position: float = 0.0
        self._next_index: int = 0

    # ── Jump to a lap or a session clock time ────────────────────────────────

    def _find_jump_info(self) -> dict | None:
        for _, topic, data in self._events:
            if topic == "SessionInfo" and data.get("Type"):
                kind = str(data["Type"]).lower()
                if kind == "race":
                    return {"by": "lap", "parts": []}
                parts = []
                if kind == "qualifying":
                    prefix = "SQ" if str(data.get("Name", "")).startswith("Sprint") else "Q"
                    parts = [f"{prefix}{n}" for n in (1, 2, 3)]
                return {"by": "time", "parts": parts}
        return None

    def find_lap(self, lap: int) -> float | None:
        """Race time at which the leader starts `lap`; lap 1 is the start itself."""
        if lap == 1:
            return 0.0
        for race_time, topic, data in self._events:
            if topic == "LapCount" and str(data.get("CurrentLap")) == str(lap):
                return race_time
        return None

    def end_time(self) -> float | None:
        """Race time at which playback stops: 2 minutes after the session finishes (the
        last part, in qualifying). None if the recording never says it did."""
        finished = None
        for race_time, topic, data in self._events:
            if topic != "SessionStatus":
                continue
            status = _session_status(data)
            if status == "Started":
                finished = None  # another part, or a restart
            elif status in ("Finished", "Finalised", "Ends") and finished is None:
                finished = race_time
        return None if finished is None else finished + END_AFTER_SECONDS

    def _part_windows(self) -> list[tuple[float, float]]:
        """(after, up to) for each qualifying part. A part begins with a Started that follows
        a stop with no Aborted since the last Started: a red flag stays in its part."""
        ends: list[float] = []
        parts = 0
        stopped_at: float | None = None
        aborted = False
        for race_time, topic, data in self._events:
            if topic != "SessionStatus":
                continue
            status = _session_status(data)
            if status == "Started":
                if parts == 0:
                    parts = 1
                elif stopped_at is not None and not aborted:
                    ends.append(stopped_at)
                    parts += 1
                stopped_at, aborted = None, False
            elif status == "Aborted":
                aborted = True
            elif status in ("Finished", "Ends", "Inactive") and stopped_at is None:
                stopped_at = race_time
        bounds = [float("-inf"), *ends, float("inf")]
        return [(bounds[i], bounds[i + 1]) for i in range(parts)]

    def part_at(self, race_time: float) -> int | None:
        """The qualifying part (1-3) that a moment falls in."""
        for number, (after, up_to) in enumerate(self._part_windows(), start=1):
            if after < race_time <= up_to:
                return min(number, 3)
        return None

    @property
    def current_time(self) -> float:
        """Race time playback has reached."""
        now = self._pause_wall if self._paused else time.monotonic()
        return max(0.0, now - self._play_wall_origin - self._sync_offset)

    def _clock_events(self) -> list[tuple[float, int, bool]]:
        found = []
        for race_time, topic, data in self._events:
            if topic == "ExtrapolatedClock":
                seconds = _clock_seconds(data.get("Remaining", ""))
                if seconds is not None:
                    found.append((race_time, seconds, bool(data.get("Extrapolating", False))))
        return found

    def find_time_left(self, seconds: int, part: int | None = None) -> float | None:
        """Race time at which the running session clock first reads `seconds` left; failing
        that, when a stopped clock first shows it."""
        after, up_to = float("-inf"), float("inf")
        if part is not None:
            windows = self._part_windows()
            if part > len(windows):
                return None
            after, up_to = windows[part - 1]
        clock = self._clock_events()
        stopped: float | None = None
        for i, (start, left, running) in enumerate(clock):
            if not after < start <= up_to:
                continue
            if running:
                end = min(clock[i + 1][0] if i + 1 < len(clock) else float("inf"), up_to)
                if 0 <= left - seconds <= end - start:
                    return start + (left - seconds)
            elif left == seconds and stopped is None:
                stopped = start
        return stopped

    def clock_at(self, race_time: float) -> tuple[str, bool] | None:
        """(time remaining, is it running) at that moment."""
        last = None
        for event in self._clock_events():
            if event[0] > race_time:
                break
            last = event
        if last is None:
            return None
        start, left, running = last
        if running:
            left = max(0, round(left - (race_time - start)))
        return f"{left // 3600:02d}:{left % 3600 // 60:02d}:{left % 60:02d}", running

    def rewind_to(self, race_time: float) -> list[tuple[str, dict]]:
        """Move playback to `race_time` and return everything that had happened by then.
        A paused replay stays paused; nothing plays until Resume."""
        self._position = max(0.0, race_time)
        # At the start, events at race time 0 are still to come.
        self._next_index = next(
            (i for i, (t, _, _) in enumerate(self._events)
             if (t >= 0 if self._position == 0 else t > self._position)),
            len(self._events))
        if self._task and self._paused:
            self._task.cancel()
            self._pause_wall = time.monotonic()
            self._play_wall_origin = self._pause_wall - self._position
            self._task = asyncio.create_task(self._playback_loop())
        return [(topic, data) for _, topic, data in self._events[:self._next_index]]

    @property
    def load_percent(self) -> int:
        """Progress of a load: streams finished out of REPLAY_STREAMS, 0-100."""
        return self._streams_done * 100 // len(REPLAY_STREAMS)

    async def get_sessions(self, year: int = 2025) -> list[dict]:
        """Fetch Index.json and return the season's finished sessions, newest first."""
        url = f"{BASE_URL}/{year}/Index.json"
        async with httpx.AsyncClient(timeout=15.0, headers=self._auth_headers()) as client:
            resp = await client.get(url)
            if resp.status_code in _LOGIN_REFUSED:
                raise F1LoginRequired()
            resp.raise_for_status()
            data = resp.json()

        now = datetime.now(timezone.utc)
        found: list[tuple[str, dict]] = []
        for meeting in data.get("Meetings", []):
            meeting_name = meeting.get("Name", "")
            if "testing" in meeting_name.lower():
                continue
            circuit = meeting.get("Circuit", {}).get("ShortName", "")
            for session in meeting.get("Sessions", []):
                path = session.get("Path", "")
                if not path or not _finished(session, now):
                    continue
                session_name = session.get("Name", "")
                start = session.get("StartDate", "")
                label = f"{start[:4] or year} {meeting_name}"
                if session_name != "Race":
                    label += f" ({session_name})"
                found.append((start, {
                    "name": label,
                    "path": path,
                    "date": start[:10],
                    "circuit": circuit,
                    "meeting": meeting_name,
                    "session": session_name,
                    "round": meeting.get("Number") or 0,
                }))
        found.sort(key=lambda item: item[0], reverse=True)
        return [entry for _, entry in found]

    def _auth_headers(self) -> dict:
        return auth_headers(self._get_token(), time.time())

    async def _fetch_stream(
        self,
        client: httpx.AsyncClient,
        base: str,
        topic: str,
    ) -> list[tuple[float, str, dict]]:
        """Download one .jsonStream and return (abs_time, topic, payload) tuples."""
        events: list[tuple[float, str, dict]] = []
        try:
            resp = await client.get(base + f"{topic}.jsonStream")
            if resp.status_code in _LOGIN_REFUSED:
                raise F1LoginRequired()
            if resp.status_code != 200:
                logger.debug("Stream %s returned %s — skipping", topic, resp.status_code)
                return events
            text = resp.text.lstrip("﻿")
            for line in text.strip().splitlines():
                parsed = _parse_jsonstream_line(line)
                if parsed is not None:
                    abs_ts, payload = parsed
                    events.append((abs_ts, topic, payload))
        except F1LoginRequired:
            raise
        except Exception as exc:
            logger.warning("Failed to fetch %s stream: %s", topic, exc)
        finally:
            self._streams_done += 1
        return events

    def _find_lights_out(self, events: list[tuple[float, str, dict]]) -> float:
        """Return the absolute session timestamp (seconds) of race lights-out."""
        # Primary: "RACE STARTED" anywhere in a RaceControlMessages payload
        for abs_ts, topic, payload in events:
            if topic == "RaceControlMessages" and "RACE STARTED" in json.dumps(payload):
                logger.info("Lights-out: RACE STARTED message at %.1fs", abs_ts)
                return abs_ts

        # Secondary: SessionStatus changes to "Started" — fires at lights-out
        for abs_ts, topic, payload in events:
            if topic == "SessionStatus":
                status_msg = str(payload.get("Status", "") or payload.get("Message", "")).strip()
                if status_msg == "Started":
                    logger.info("Lights-out: SessionStatus Started at %.1fs", abs_ts)
                    return abs_ts

        # Tertiary: LapCount CurrentLap transitions to 1 — fires at lights-out
        for abs_ts, topic, payload in events:
            if topic == "LapCount":
                try:
                    if int(payload.get("CurrentLap", 0)) == 1:
                        logger.info("Lights-out: LapCount CurrentLap=1 at %.1fs", abs_ts)
                        return abs_ts
                except (ValueError, TypeError):
                    pass

        # Quaternary: first AllClear after a non-clear formation-lap state
        saw_non_clear = False
        for abs_ts, topic, payload in events:
            if topic != "TrackStatus":
                continue
            status = str(payload.get("Status", ""))
            if status in ("2", "4", "5", "6", "7"):
                saw_non_clear = True
            elif status == "1" and saw_non_clear and abs_ts >= 60:
                logger.info("Lights-out: first post-formation AllClear at %.1fs", abs_ts)
                return abs_ts

        logger.warning("Could not detect lights-out — defaulting to session start (t=0)")
        return 0.0

    async def load_session(self, path: str, session_name: str = "") -> int:
        """Download all timing streams and return the count of real-time events (race_time >= 0)."""
        base = f"{BASE_URL}/{path}"
        self._streams_done = 0
        # Drop the last replay's playback. A finished one left here would look to a jump
        # like this session ending, and close it.
        if self._task:
            self._task.cancel()
            self._task = None
        self._paused = False
        async with httpx.AsyncClient(timeout=30.0, headers=self._auth_headers()) as client:
            results = await asyncio.gather(
                *[self._fetch_stream(client, base, topic) for topic in REPLAY_STREAMS],
                return_exceptions=True,
            )
        # The archive also answers 403 for a stream a session doesn't have, so one refused
        # stream is skipped; only when every stream is refused is the login the problem.
        if all(isinstance(r, F1LoginRequired) for r in results):
            raise F1LoginRequired()

        all_events: list[tuple[float, str, dict]] = []
        for result in results:
            if isinstance(result, list):
                all_events.extend(result)

        all_events.sort(key=lambda x: x[0])
        all_events = _drop_earlier_session(all_events)

        lights_out = self._find_lights_out(all_events)

        self._events = [(ts - lights_out, topic, data) for ts, topic, data in all_events]
        self._session_name = session_name or path
        self._position, self._next_index = 0.0, 0
        self.jump_info = self._find_jump_info()

        # Apply pre-lights-out events immediately as a snapshot so driver positions,
        # weather, and session info populate in the UI right after loading —
        # before the user presses Play. Capture the last TrackStatus so play()
        # can re-fire it live at lights-out without re-scanning the event list.
        self._last_pre_race_track_status = None
        if self._on_feed:
            for race_time, topic, data in self._events:
                if race_time >= 0:
                    break
                self._on_feed(topic, data, True)
                if topic == "TrackStatus":
                    self._last_pre_race_track_status = data

        realtime_count = sum(1 for rt, _, _ in self._events if rt >= 0)
        logger.info(
            "Replay loaded: %d total events, %d real-time, lights_out=%.1fs, session=%r",
            len(self._events), realtime_count, lights_out, self._session_name,
        )
        return realtime_count

    async def play(self, on_event: Callable[[str], None] | None = None) -> None:
        """Start playback. on_event is a legacy flag-only callback used when no on_feed is set."""
        self._paused = False
        self._play_wall_origin = time.monotonic() - self._position
        self._task = asyncio.create_task(self._playback_loop(on_event))

    async def _playback_loop(self, on_event: Callable[[str], None] | None = None) -> None:
        # Re-fire the last pre-race TrackStatus as a live (non-snapshot) event so
        # the display and LED update immediately at lights-out.  Without this, races
        # where TrackStatus was already AllClear during the formation lap (e.g. Belgian
        # GP) produce no TrackStatus change at race start, leaving the UI stuck on
        # "unknown" and the race_start LED animation never firing.
        # The snapshot itself was already applied in load_session(), so there is
        # nothing to re-process here — play() starts real-time immediately.
        while self._paused:  # jumped back to the start while paused
            await asyncio.sleep(0.05)
        if self._position == 0 and self._on_feed and self._last_pre_race_track_status is not None:
            self._on_feed("TrackStatus", self._last_pre_race_track_status, False)

        # Real-time playback from lights-out onwards
        end = self.end_time()
        for race_time, topic, data in self._events[self._next_index:]:
            if race_time < 0:
                continue

            # Always give buttons and page requests a turn: when playback is behind, events
            # are due back to back and it would otherwise hold the box until it caught up.
            await asyncio.sleep(0)

            # Wait until the wall clock matches this event's race time (accounting for
            # pause durations and the sync offset slider)
            while True:
                if self._paused:
                    await asyncio.sleep(0.05)
                    continue
                due = race_time if end is None else min(race_time, end)
                remaining = (self._play_wall_origin + due + self._sync_offset) - time.monotonic()
                if remaining <= 0:
                    break
                await asyncio.sleep(min(remaining, 0.05))
            if end is not None and race_time > end:
                break  # the session is over; the rest of the recording is not played

            if self._on_feed:
                self._on_feed(topic, data, False)
            elif on_event and topic == "TrackStatus":
                # Legacy path: no on_feed callback, drive LEDs directly via flag state
                flag_state = TRACK_STATUS_MAP.get(str(data.get("Status", "")))
                if flag_state:
                    on_event(flag_state)

    def pause(self) -> None:
        if not self._paused:
            self._pause_wall = time.monotonic()
            self._paused = True

    def resume(self) -> None:
        if self._paused:
            # Shift the wall-clock origin forward by the pause duration so
            # race_time positions stay correct after resuming
            self._play_wall_origin += time.monotonic() - self._pause_wall
            self._paused = False

    def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None
        self._paused = False
        self._sync_offset = 0.0
        self._events = []
        self._session_name = ""
        self._last_pre_race_track_status = None
        self._streams_done = 0
        self.jump_info = None
        self._position, self._next_index = 0.0, 0

    def set_sync_offset(self, seconds: float) -> None:
        self._sync_offset = max(-30.0, min(30.0, float(seconds)))
