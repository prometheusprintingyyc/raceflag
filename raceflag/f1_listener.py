from __future__ import annotations
import asyncio
import json
import logging
import time
from dataclasses import replace as _replace
from datetime import datetime, timezone, timedelta
from urllib.parse import quote

import httpx
import websockets

from raceflag.state import (
    AppState, WeatherInfo, RaceControlMessage, SessionInfo, DriverPosition,
    TRACK_STATUS_MAP, FLAG_COLORS, TEAM_COLORS, COUNTRY_FLAGS, IDLE_STATUSES,
)

logger = logging.getLogger(__name__)

# SignalR Core endpoint — works without auth for public streams (f1_sensor SIGNALR_USE_CORE=True)
SIGNALR_NEGOTIATE = "https://livetiming.formula1.com/signalrcore/negotiate"
SIGNALR_WS = "wss://livetiming.formula1.com/signalrcore"
RECORD_SEP = "\x1e"

# Kept for test compatibility; not used in the Core connect flow
CONNECTION_DATA = '[{"name":"Streaming"}]'

TOPICS = [
    "TrackStatus", "RaceControlMessages", "SessionInfo", "SessionStatus",
    "LapCount", "ExtrapolatedClock", "WeatherData", "TimingData",
    "TimingAppData", "DriverList", "Heartbeat", "SessionData",
]

FLAG_COLOR_MAP: dict[str, str] = {
    "GREEN": FLAG_COLORS["track_clear"],
    "YELLOW": FLAG_COLORS["yellow_flag"],
    "RED": FLAG_COLORS["red_flag"],
    "CHEQUERED": FLAG_COLORS["checkered"],
    "SAFETY CAR": FLAG_COLORS["safety_car"],
    "VSC": FLAG_COLORS["virtual_sc"],
}

_TYRE_MAP = {"SOFT": "S", "MEDIUM": "M", "HARD": "H", "INTERMEDIATE": "I", "INTER": "I", "WET": "W"}


def _deep_update(base: dict, patch: dict) -> None:
    """Recursively merge patch into base in-place."""
    for key, value in patch.items():
        if key in base and isinstance(base[key], dict) and isinstance(value, dict):
            _deep_update(base[key], value)
        else:
            base[key] = value


def parse_track_status(data: dict) -> str:
    return TRACK_STATUS_MAP.get(str(data.get("Status", "")), "unknown")


def parse_weather(data: dict) -> WeatherInfo:
    return WeatherInfo(
        air_temp=float(data.get("AirTemp", 0)),
        track_temp=float(data.get("TrackTemp", 0)),
        humidity=float(data.get("Humidity", 0)),
        wind_speed=float(data.get("WindSpeed", 0)),
        wind_direction=str(data.get("WindDirection", "")),
        rain=str(data.get("Rainfall", "0")) != "0",
    )


def parse_session_info(data: dict) -> SessionInfo:
    meeting = data.get("Meeting", {})
    country = meeting.get("Country", {}).get("Name", "")
    return SessionInfo(
        name=meeting.get("Name", ""),
        circuit=meeting.get("Circuit", {}).get("ShortName", ""),
        venue=meeting.get("Location", ""),
        country_flag=COUNTRY_FLAGS.get(country, ""),
        session_type=data.get("Name", data.get("Type", "")),
        is_active=True,
    )


def parse_race_control(data: dict) -> RaceControlMessage:
    utc_str = data.get("Utc", "")
    try:
        dt = datetime.fromisoformat(utc_str.replace("Z", "+00:00"))
        time_str = dt.strftime("%H:%M:%S")
    except ValueError:
        time_str = utc_str
    flag_key = str(data.get("Flag", "")).upper()
    return RaceControlMessage(
        time=time_str,
        message=str(data.get("Message", "")),
        flag_color=FLAG_COLOR_MAP.get(flag_key),
    )


def _reading_time(utc) -> datetime:
    """When F1 read the session clock. The last reading is re-sent to a box that connects
    mid-session, so it can be many minutes old. Without a believable time (missing, ahead
    of the box's clock, or older than any session) it is taken as just read."""
    now = datetime.now(timezone.utc)
    try:
        whole, _, fraction = str(utc).rstrip("Z").partition(".")
        read = datetime.strptime(whole, "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=timezone.utc, microsecond=int(fraction[:6].ljust(6, "0")))
    except ValueError:
        return now
    return read if timedelta(0) <= now - read <= timedelta(hours=6) else now


class F1Listener:
    def __init__(self, state: AppState, on_track_status_change=None):
        self._state = state
        self._on_track_status_change = on_track_status_change
        self._running = False
        self._driver_list: dict = {}
        self._timing_lines: dict = {}
        self._timing_app_lines: dict = {}
        self._session_part = 0  # qualifying: 1, 2 or 3 (Q1-Q3); 0 otherwise
        self._bulk = False  # true while rebuild() applies a batch
        self.suspended: bool = False

    def _ensure_active(self) -> None:
        """Mark session active on first feed message — any data means a live session is running."""
        if not self._state.session.is_active:
            self._state.set_session(_replace(self._state.session, is_active=True))
            logger.info("Session marked active from incoming feed data")

    def _merge_timing_lines(self, data: dict) -> None:
        """Merge a TimingData update into the accumulated per-driver state."""
        lines = data.get("Lines", {})
        if not isinstance(lines, dict):
            return
        for racing_number, line in lines.items():
            if not isinstance(line, dict):
                continue
            if racing_number not in self._timing_lines:
                self._timing_lines[racing_number] = {}
            _deep_update(self._timing_lines[racing_number], line)
            # Qualifying: one set of gaps per part, a list in snapshots and patched
            # by number afterwards (like the tyre stints below).
            stats = self._timing_lines[racing_number].get("Stats")
            if isinstance(stats, list):
                self._timing_lines[racing_number]["Stats"] = {
                    str(i): part for i, part in enumerate(stats)
                }

    def _merge_timing_app_lines(self, data: dict) -> None:
        """Merge a TimingAppData update into the accumulated per-driver state."""
        lines = data.get("Lines", {})
        if not isinstance(lines, dict):
            return
        for racing_number, line in lines.items():
            if not isinstance(line, dict):
                continue
            if racing_number not in self._timing_app_lines:
                self._timing_app_lines[racing_number] = {}
            _deep_update(self._timing_app_lines[racing_number], line)
            # A snapshot sends every stint as a list; live updates patch them by number.
            # Store the numbered form so a later patch adds to a stint, not over it.
            stints = self._timing_app_lines[racing_number].get("Stints")
            if isinstance(stints, list):
                self._timing_app_lines[racing_number]["Stints"] = {
                    str(i): stint for i, stint in enumerate(stints)
                }

    def _current_gap(self, line: dict) -> str:
        """Gap to the car ahead, else to the leader. Each session type names it differently."""
        if self._session_part:
            stats = line.get("Stats")
            part = stats.get(str(self._session_part - 1)) if isinstance(stats, dict) else None
            line = part if isinstance(part, dict) else {}
        for key in (
            "IntervalToPositionAhead",                            # race
            "GapToLeader",
            "TimeDiffToPositionAhead", "TimeDifftoPositionAhead",  # practice, qualifying
            "TimeDiffToFastest",
        ):
            value = line.get(key, "")
            if isinstance(value, dict):
                value = value.get("Value", "")
            if value:
                return str(value)
        return ""

    def _current_tyre(self, racing_number: str) -> str:
        stints = self._timing_app_lines.get(racing_number, {}).get("Stints", {})
        if not stints:
            return ""
        try:
            latest = stints[max(stints, key=lambda k: int(k))]
            return _TYRE_MAP.get(latest.get("Compound", "").upper(), "")
        except (ValueError, TypeError):
            return ""

    def _rebuild_positions(self) -> None:
        """Rebuild the full driver position list from accumulated timing data."""
        if self._bulk:
            return
        positions: list[DriverPosition] = []
        for racing_number, line in self._timing_lines.items():
            driver_info = self._driver_list.get(str(racing_number), {})
            team = driver_info.get("TeamName", "")
            team_colour = "#" + driver_info.get("TeamColour", "888888")
            pos_str = line.get("Position", "0")
            try:
                pos = int(pos_str)
            except (ValueError, TypeError):
                continue
            if pos == 0:
                continue
            last_lap = line.get("LastLapTime", "")
            if isinstance(last_lap, dict):
                last_lap = last_lap.get("Value", "")
            try:
                pit_count = int(line.get("NumberOfPitStops", 0) or 0)
            except (ValueError, TypeError):
                pit_count = 0
            positions.append(DriverPosition(
                position=pos,
                code=driver_info.get("Tla", str(racing_number)),
                full_name=driver_info.get("FullName", "").title(),
                team=team,
                team_color=TEAM_COLORS.get(team, team_colour),
                gap=self._current_gap(line),
                last_lap_time=str(last_lap),
                tyre=self._current_tyre(racing_number),
                pit_count=pit_count,
            ))
        if positions:
            positions.sort(key=lambda p: p.position)
            self._state.set_driver_positions(positions)

    def _update_driver_positions(self, data: dict) -> None:
        if "SessionPart" in data:
            try:
                self._session_part = int(data["SessionPart"] or 0)
            except (ValueError, TypeError):
                self._session_part = 0
        self._merge_timing_lines(data)
        self._rebuild_positions()

    def _handle_feed(self, topic: str, data: dict, is_snapshot: bool = False, _bypass_suspended: bool = False) -> None:
        if self.suspended and not _bypass_suspended:
            return
        logger.debug("Feed received: %s", topic)

        # Session-ending status must be handled before _ensure_active to avoid
        # briefly marking the session active only to immediately clear it
        if topic == "SessionStatus":
            status_msg = str(data.get("Status") or data.get("Message") or "").strip()
            if status_msg in ("Finished", "Finalised", "Ends", "Inactive"):
                is_race = self._state.session.session_type.lower() in ("race", "sprint")
                self._state.set_session(_replace(self._state.session, is_active=False, extrapolating=False))
                self._state.set_lights_out_at(None)
                new_status = "finished" if (status_msg in ("Finished", "Finalised") or is_race) else "break"
                self._state.set_track_status(new_status)
                logger.info("Session ended: %s", status_msg)
                if self._on_track_status_change and not is_snapshot:
                    self._on_track_status_change(new_status)
                return
            if status_msg == "Started":
                is_race = self._state.session.session_type.lower() in ("race", "sprint")
                if is_race and not is_snapshot:
                    # Race lights-out, live or replay (verified on Belgian GP 2024: Started lands
                    # with GREEN LIGHT - PIT EXIT OPEN, 1:52 before lap 2). Checked before the
                    # break/finished reset: a pre-race "Inactive" leaves track_status
                    # "finished", which must not swallow lights-out. The flag router decides
                    # whether the start effect plays (once per race, again after a red flag).
                    logger.info("Race lights-out (SessionStatus Started) — reporting race_start")
                    if not self._state.replay_mode and self._state.lights_out_at is None:
                        # Sync measures from the first live lights-out of the session.
                        self._state.set_lights_out_at(time.monotonic())
                    self._state.set_track_status("track_clear")
                    if self._on_track_status_change:
                        self._on_track_status_change("race_start")
                elif self._state.track_status in ("break", "finished"):
                    self._state.set_track_status("unknown")
                    logger.info("New session segment started — clearing break state")
                    if self._on_track_status_change and not is_snapshot:
                        self._on_track_status_change("unknown")

        self._ensure_active()

        if topic == "TrackStatus":
            status = parse_track_status(data)
            self._state.set_track_status(status)
            if self._on_track_status_change and not is_snapshot:
                self._on_track_status_change(status)
        elif topic == "SessionInfo":
            self._state.set_session(parse_session_info(data))
        elif topic == "WeatherData":
            self._state.set_weather(parse_weather(data))
        elif topic == "RaceControlMessages":
            messages = data.get("Messages", {})
            items = messages.items() if isinstance(messages, dict) else []
            for _, msg_data in items:
                if isinstance(msg_data, dict):
                    self._state.add_race_control_message(parse_race_control(msg_data))
                    _flag = str(msg_data.get("Flag", "")).upper()
                    _msg = str(msg_data.get("Message", "")).upper()
                    if _flag == "CHEQUERED" or "CHEQUERED" in _msg or "CHECKERED" in _msg:
                        self._state.set_track_status("checkered")
                        if self._on_track_status_change and not is_snapshot:
                            self._on_track_status_change("checkered")
                    elif "PIT EXIT OPEN" in _msg and self._state.track_status in IDLE_STATUSES:
                        # A session or segment goes green on an already clear track with no
                        # new TrackStatus; this message is the only sign (feature 005).
                        self._state.set_track_status("track_clear")
                        if self._on_track_status_change and not is_snapshot:
                            self._on_track_status_change("pit_exit_open")
        elif topic == "LapCount":
            session = self._state.session
            self._state.set_session(_replace(session,
                current_lap=int(data.get("CurrentLap", session.current_lap)),
                total_laps=int(data.get("TotalLaps", session.total_laps)),
            ))
        elif topic == "ExtrapolatedClock":
            running = bool(data.get("Extrapolating", False))
            # A replay's Utc is from race day; its clock counts from when it is played.
            live = running and not _bypass_suspended
            taken = _reading_time(data.get("Utc") if live else None)
            self._state.set_session(_replace(self._state.session,
                time_remaining=str(data.get("Remaining", "")),
                time_remaining_at=taken.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                extrapolating=running,
            ))
        elif topic == "DriverList":
            _deep_update(self._driver_list, data)
        elif topic == "TimingData":
            self._update_driver_positions(data)
        elif topic == "TimingAppData":
            self._merge_timing_app_lines(data)
            self._rebuild_positions()

    async def _negotiate(self) -> tuple[str, str]:
        """Returns (connection_token, cookie) using SignalR Core negotiate."""
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                SIGNALR_NEGOTIATE,
                params={"negotiateVersion": "1"},
                headers={"User-Agent": "BestHTTP"},
            )
            resp.raise_for_status()
            data = resp.json()
            token = data.get("connectionToken") or data.get("ConnectionToken", "")
            cookie = ""
            for part in resp.headers.get("set-cookie", "").split(","):
                part = part.strip()
                if "AWSALBCORS=" in part:
                    cookie = "AWSALBCORS=" + part.split("AWSALBCORS=")[1].split(";")[0]
                    break
            return token, cookie

    def _process_message(self, raw: str) -> list[str]:
        """Process a Core protocol frame. Returns any response frames to send (e.g. pong)."""
        responses: list[str] = []
        for segment in raw.split(RECORD_SEP):
            segment = segment.strip()
            if not segment:
                continue
            try:
                payload = json.loads(segment)
            except json.JSONDecodeError:
                continue
            msg_type = payload.get("type")
            if msg_type == 1:
                # Invocation: server pushing feed data
                target = payload.get("target", "")
                arguments = payload.get("arguments", [])
                if target == "feed" and len(arguments) >= 2:
                    self._handle_feed(arguments[0], arguments[1])
            elif msg_type == 3:
                # Completion: initial state snapshot returned after Subscribe.
                # Process SessionStatus last so a terminated session isn't
                # overridden by other topics that call _ensure_active().
                # is_snapshot=True suppresses LED callbacks — state is restored
                # silently so LEDs start in idle rather than replaying the last flag.
                result = payload.get("result")
                if isinstance(result, dict):
                    items = sorted(result.items(), key=lambda kv: kv[0] == "SessionStatus")
                    for topic, data in items:
                        if isinstance(data, dict):
                            self._handle_feed(topic, data, is_snapshot=True)
            elif msg_type == 6:
                # Ping: respond with pong to keep connection alive
                responses.append(json.dumps({"type": 6}) + RECORD_SEP)
            elif msg_type == 7:
                logger.warning("SignalR Core server closed: %s", payload.get("error", ""))
        return responses

    async def start(self) -> None:
        self._running = True
        while self._running:
            try:
                token, cookie = await self._negotiate()
                ws_url = f"{SIGNALR_WS}?id={quote(token, safe='')}"
                ws_headers = {"User-Agent": "BestHTTP"}
                if cookie:
                    ws_headers["Cookie"] = cookie
                logger.info("Connecting to F1 live timing feed...")
                async with websockets.connect(ws_url, additional_headers=ws_headers) as ws:
                    # Protocol handshake
                    await ws.send(json.dumps({"protocol": "json", "version": 1}) + RECORD_SEP)
                    hs_raw = await ws.recv()
                    for seg in hs_raw.split(RECORD_SEP):
                        seg = seg.strip()
                        if seg:
                            hs = json.loads(seg)
                            if "error" in hs:
                                raise ConnectionError(f"Handshake error: {hs['error']}")

                    # Subscribe to timing topics
                    await ws.send(json.dumps({
                        "type": 1,
                        "target": "Subscribe",
                        "arguments": [TOPICS],
                        "invocationId": "0",
                    }) + RECORD_SEP)
                    logger.info("Connected — subscribed to timing topics")
                    self._state.set_feed_connected(True)

                    async for raw in ws:
                        if not self._running:
                            break
                        responses = self._process_message(raw)
                        for resp in responses:
                            await ws.send(resp)
            except Exception as e:
                self._state.set_feed_connected(False)
                logger.warning("SignalR connection lost: %s — reconnecting in 5s", e)
                if self._running:
                    await asyncio.sleep(5)

    def process_replay_event(self, topic: str, data: dict, is_snapshot: bool = False) -> None:
        """Process one archived event during replay, bypassing the suspended check."""
        self._handle_feed(topic, data, is_snapshot, _bypass_suspended=True)

    def rebuild(self, events: list[tuple[str, dict]]) -> None:
        """Show a replay as it stood after `events` (a jump): no flag callbacks, and the
        driver table is worked out once at the end, not per event."""
        self.reset_timing_state()
        self._state.clear_race_control_messages()
        self._state.set_track_status("unknown")
        track_status = None
        self._bulk = True
        try:
            for topic, data in events:
                self.process_replay_event(topic, data, True)
                if topic == "TrackStatus":
                    track_status = data
        finally:
            self._bulk = False
        self._rebuild_positions()
        # The race's Started clears a pre-race "finished" without saying what the track is.
        if self._state.track_status == "unknown" and track_status is not None:
            self._state.set_track_status(parse_track_status(track_status))

    def reset_timing_state(self) -> None:
        """Clear accumulated timing data so stale replay state doesn't persist after stop."""
        self._driver_list = {}
        self._timing_lines = {}
        self._timing_app_lines = {}
        self._session_part = 0
        self._state.set_driver_positions([])
        self._state.clear_time_remaining()

    async def stop(self) -> None:
        self._running = False
