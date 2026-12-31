import json
import pytest
from raceflag.f1_listener import F1Listener, parse_track_status, parse_weather, parse_race_control, parse_session_info
from raceflag.state import AppState


def test_parse_track_status_maps_1_to_track_clear():
    assert parse_track_status({"Status": "1"}) == "track_clear"


def test_parse_track_status_maps_5_to_red_flag():
    assert parse_track_status({"Status": "5"}) == "red_flag"


def test_parse_track_status_returns_unknown_for_unexpected():
    assert parse_track_status({"Status": "99"}) == "unknown"


def test_parse_weather_extracts_fields():
    data = {
        "AirTemp": "24.5", "TrackTemp": "38.1",
        "Humidity": "62", "WindSpeed": "14.2",
        "WindDirection": "NW", "Rainfall": "0",
    }
    w = parse_weather(data)
    assert w.air_temp == 24.5
    assert w.track_temp == 38.1
    assert w.humidity == 62.0
    assert w.wind_speed == 14.2
    assert w.wind_direction == "NW"
    assert w.rain is False


def test_parse_weather_sets_rain_true_when_nonzero():
    data = {
        "AirTemp": "20", "TrackTemp": "30", "Humidity": "80",
        "WindSpeed": "5", "WindDirection": "N", "Rainfall": "1",
    }
    w = parse_weather(data)
    assert w.rain is True


def test_parse_race_control_extracts_message():
    data = {"Utc": "2025-06-01T14:32:01", "Message": "TRACK CLEAR", "Flag": "GREEN"}
    msg = parse_race_control(data)
    assert msg.message == "TRACK CLEAR"
    assert "14:32:01" in msg.time


def test_parse_race_control_sets_flag_color_for_yellow():
    data = {"Utc": "2025-06-01T14:28:44", "Message": "YELLOW FLAG", "Flag": "YELLOW"}
    msg = parse_race_control(data)
    assert msg.flag_color == "#FFD600"


def test_parse_session_info_sets_is_active():
    data = {
        "Meeting": {
            "Name": "Monaco Grand Prix",
            "Location": "Monte Carlo",
            "Country": {"Name": "Monaco"},
            "Circuit": {"ShortName": "Monaco"},
        },
        "Name": "Practice 1",
        "Type": "Practice",
    }
    session = parse_session_info(data)
    assert session.is_active is True
    assert session.name == "Monaco Grand Prix"
    assert session.session_type == "Practice 1"


def test_f1_listener_updates_state_on_track_status():
    state = AppState()
    listener = F1Listener(state=state)
    listener._handle_feed("TrackStatus", {"Status": "2"})
    assert state.track_status == "yellow_flag"


def test_f1_listener_updates_state_on_weather():
    state = AppState()
    listener = F1Listener(state=state)
    listener._handle_feed("WeatherData", {
        "AirTemp": "22", "TrackTemp": "35", "Humidity": "70",
        "WindSpeed": "10", "WindDirection": "S", "Rainfall": "0",
    })
    assert state.weather.air_temp == 22.0


def test_f1_listener_marks_session_active_on_any_feed():
    state = AppState()
    listener = F1Listener(state=state)
    assert state.session.is_active is False
    listener._handle_feed("WeatherData", {
        "AirTemp": "22", "TrackTemp": "35", "Humidity": "70",
        "WindSpeed": "10", "WindDirection": "S", "Rainfall": "0",
    })
    assert state.session.is_active is True


def test_connection_data_uses_capital_streaming():
    from raceflag.f1_listener import CONNECTION_DATA
    data = json.loads(CONNECTION_DATA)
    assert data[0]["name"] == "Streaming"


def test_topics_include_session_status_and_heartbeat():
    from raceflag.f1_listener import TOPICS
    assert "SessionStatus" in TOPICS
    assert "Heartbeat" in TOPICS


def test_process_message_handles_type1_feed():
    from raceflag.f1_listener import RECORD_SEP
    state = AppState()
    listener = F1Listener(state=state)
    raw = json.dumps({
        "type": 1,
        "target": "feed",
        "arguments": ["TrackStatus", {"Status": "5"}],
    }) + RECORD_SEP
    listener._process_message(raw)
    assert state.track_status == "red_flag"


def test_process_message_handles_type3_snapshot():
    from raceflag.f1_listener import RECORD_SEP
    state = AppState()
    listener = F1Listener(state=state)
    raw = json.dumps({
        "type": 3,
        "result": {
            "TrackStatus": {"Status": "2"},
            "WeatherData": {
                "AirTemp": "25", "TrackTemp": "40", "Humidity": "55",
                "WindSpeed": "8", "WindDirection": "W", "Rainfall": "0",
            },
        },
    }) + RECORD_SEP
    listener._process_message(raw)
    assert state.track_status == "yellow_flag"
    assert state.weather.air_temp == 25.0


def test_process_message_type3_ignores_non_dict_values():
    from raceflag.f1_listener import RECORD_SEP
    state = AppState()
    listener = F1Listener(state=state)
    raw = json.dumps({
        "type": 3,
        "result": {"SomeStream": None, "TrackStatus": {"Status": "1"}},
    }) + RECORD_SEP
    listener._process_message(raw)
    assert state.track_status == "track_clear"


def test_process_message_responds_to_ping():
    from raceflag.f1_listener import RECORD_SEP
    state = AppState()
    listener = F1Listener(state=state)
    raw = json.dumps({"type": 6}) + RECORD_SEP
    responses = listener._process_message(raw)
    assert len(responses) == 1
    assert json.loads(responses[0].replace(RECORD_SEP, "")) == {"type": 6}


def test_handle_feed_session_status_started_marks_active():
    state = AppState()
    listener = F1Listener(state=state)
    assert state.session.is_active is False
    listener._handle_feed("SessionStatus", {"Status": "Started"})
    assert state.session.is_active is True


def test_handle_feed_session_status_finished_marks_inactive():
    state = AppState()
    listener = F1Listener(state=state)
    listener._handle_feed("WeatherData", {
        "AirTemp": "22", "TrackTemp": "35", "Humidity": "70",
        "WindSpeed": "10", "WindDirection": "S", "Rainfall": "0",
    })
    assert state.session.is_active is True
    listener._handle_feed("SessionStatus", {"Status": "Finished"})
    assert state.session.is_active is False


def test_handle_feed_session_status_ends_sets_break():
    state = AppState()
    listener = F1Listener(state=state)
    listener._handle_feed("WeatherData", {
        "AirTemp": "22", "TrackTemp": "35", "Humidity": "70",
        "WindSpeed": "10", "WindDirection": "S", "Rainfall": "0",
    })
    listener._handle_feed("SessionStatus", {"Status": "Ends"})
    assert state.session.is_active is False
    assert state.track_status == "break"


def test_handle_feed_session_status_inactive_does_not_reactivate():
    """SessionStatus Inactive (Q1→Q2 break) must not re-mark the session active."""
    state = AppState()
    listener = F1Listener(state=state)
    listener._handle_feed("WeatherData", {
        "AirTemp": "22", "TrackTemp": "35", "Humidity": "70",
        "WindSpeed": "10", "WindDirection": "S", "Rainfall": "0",
    })
    listener._handle_feed("SessionStatus", {"Status": "Ends"})
    listener._handle_feed("SessionStatus", {"Status": "Inactive"})
    assert state.session.is_active is False
    assert state.track_status == "break"


def test_handle_feed_session_status_finished_sets_break():
    """Finished means a segment ended — more segments may follow, so show BREAK not FINISHED."""
    state = AppState()
    listener = F1Listener(state=state)
    listener._handle_feed("WeatherData", {
        "AirTemp": "22", "TrackTemp": "35", "Humidity": "70",
        "WindSpeed": "10", "WindDirection": "S", "Rainfall": "0",
    })
    listener._handle_feed("SessionStatus", {"Status": "Finished"})
    assert state.session.is_active is False
    assert state.track_status == "break"


def test_handle_feed_session_status_finalised_sets_finished():
    """Finalised means the whole session is locked — show FINISHED."""
    state = AppState()
    listener = F1Listener(state=state)
    listener._handle_feed("WeatherData", {
        "AirTemp": "22", "TrackTemp": "35", "Humidity": "70",
        "WindSpeed": "10", "WindDirection": "S", "Rainfall": "0",
    })
    listener._handle_feed("SessionStatus", {"Status": "Finalised"})
    assert state.session.is_active is False
    assert state.track_status == "finished"


def test_handle_feed_session_status_finished_resets_track_status():
    state = AppState()
    listener = F1Listener(state=state)
    listener._handle_feed("TrackStatus", {"Status": "2"})
    assert state.track_status == "yellow_flag"
    listener._handle_feed("SessionStatus", {"Status": "Finished"})
    assert state.track_status == "break"


def test_timing_data_incremental_updates_accumulate():
    """Incremental TimingData must merge — not replace — so all 20 drivers remain visible."""
    state = AppState()
    listener = F1Listener(state=state)
    listener._driver_list = {
        "1": {"Tla": "VER", "FullName": "Max Verstappen", "TeamName": "Red Bull Racing", "TeamColour": "3671C6"},
        "44": {"Tla": "HAM", "FullName": "Lewis Hamilton", "TeamName": "Mercedes", "TeamColour": "27F4D2"},
    }
    listener._handle_feed("TimingData", {"Lines": {
        "1": {"Position": "1", "GapToLeader": ""},
        "44": {"Position": "2", "GapToLeader": "+1.234"},
    }})
    assert len(state.driver_positions) == 2

    # Second update only touches driver 44 — driver 1 must stay in the table
    listener._handle_feed("TimingData", {"Lines": {
        "44": {"GapToLeader": "+2.100"},
    }})
    assert len(state.driver_positions) == 2
    ver = next(p for p in state.driver_positions if p.code == "VER")
    ham = next(p for p in state.driver_positions if p.code == "HAM")
    assert ver.position == 1
    assert ham.gap == "+2.100"


def test_timing_data_gap_dict_format():
    """GapToLeader can be a dict {Value: '...'} — extract the value string."""
    state = AppState()
    listener = F1Listener(state=state)
    listener._driver_list = {
        "33": {"Tla": "VER", "FullName": "Max Verstappen", "TeamName": "Red Bull Racing", "TeamColour": "3671C6"},
    }
    listener._handle_feed("TimingData", {"Lines": {
        "33": {"Position": "1", "GapToLeader": {"Value": "+0.000"}},
    }})
    assert state.driver_positions[0].gap == "+0.000"


def test_timing_app_data_provides_tyre():
    """TimingAppData stints should populate the tyre field."""
    state = AppState()
    listener = F1Listener(state=state)
    listener._driver_list = {
        "1": {"Tla": "VER", "FullName": "Max Verstappen", "TeamName": "Red Bull Racing", "TeamColour": "3671C6"},
    }
    listener._handle_feed("TimingData", {"Lines": {"1": {"Position": "1"}}})
    listener._handle_feed("TimingAppData", {"Lines": {
        "1": {"Stints": {"0": {"Compound": "SOFT", "TotalLaps": 10}}},
    }})
    assert state.driver_positions[0].tyre == "S"


def test_timing_data_last_lap_time_string():
    state = AppState()
    listener = F1Listener(state=state)
    listener._driver_list = {
        "1": {"Tla": "VER", "FullName": "Max Verstappen", "TeamName": "Red Bull Racing", "TeamColour": "3671C6"},
    }
    listener._handle_feed("TimingData", {"Lines": {
        "1": {"Position": "1", "LastLapTime": {"Value": "1:18.234"}},
    }})
    assert state.driver_positions[0].last_lap_time == "1:18.234"


def test_driver_list_merges_on_update():
    """DriverList updates are incremental — merge, don't replace."""
    state = AppState()
    listener = F1Listener(state=state)
    listener._handle_feed("DriverList", {
        "1": {"Tla": "VER", "FullName": "Max Verstappen", "TeamName": "Red Bull Racing", "TeamColour": "3671C6"},
    })
    listener._handle_feed("DriverList", {
        "44": {"Tla": "HAM", "FullName": "Lewis Hamilton", "TeamName": "Mercedes", "TeamColour": "27F4D2"},
    })
    assert "1" in listener._driver_list
    assert "44" in listener._driver_list


def test_suspended_flag_suppresses_callbacks():
    received = []
    state = AppState()
    listener = F1Listener(state=state, on_track_status_change=received.append)
    listener.suspended = True
    # Simulate an incoming TrackStatus update
    listener._handle_feed("TrackStatus", {"Status": "2"}, is_snapshot=False)
    assert received == [], "callback must not fire while suspended"


def test_suspended_false_allows_callbacks():
    received = []
    state = AppState()
    listener = F1Listener(state=state, on_track_status_change=received.append)
    listener.suspended = False
    listener._handle_feed("TrackStatus", {"Status": "2"}, is_snapshot=False)
    assert "yellow_flag" in received


# --- Live lights-out (features 004 / 016) -----------------------------------

_RACE_INFO = {"Meeting": {"Name": "Belgian Grand Prix"}, "Type": "Race", "Name": "Race"}


def _race_listener(monkeypatch, now=5000.0):
    state = AppState()
    calls = []
    listener = F1Listener(state=state, on_track_status_change=calls.append)
    monkeypatch.setattr("raceflag.f1_listener.time.monotonic", lambda: now)
    return state, listener, calls


def test_started_after_inactive_snapshot_is_lights_out(monkeypatch):
    """Belgian GP 2024: box connects pre-race (snapshot Inactive), track stays AllClear."""
    state, listener, calls = _race_listener(monkeypatch)
    listener._handle_feed("SessionInfo", _RACE_INFO, is_snapshot=True)
    listener._handle_feed("TrackStatus", {"Status": "1"}, is_snapshot=True)
    listener._handle_feed("SessionStatus", {"Status": "Inactive"}, is_snapshot=True)
    listener._handle_feed("Heartbeat", {})
    listener._handle_feed("SessionStatus", {"Status": "Started"})
    assert calls == ["race_start"]
    assert state.lights_out_at == 5000.0
    assert state.track_status == "track_clear"


def test_pre_race_allclear_is_plain_and_started_is_lights_out(monkeypatch):
    state, listener, calls = _race_listener(monkeypatch)
    listener._handle_feed("SessionInfo", _RACE_INFO, is_snapshot=True)
    listener._handle_feed("SessionStatus", {"Status": "Inactive"}, is_snapshot=True)
    listener._handle_feed("TrackStatus", {"Status": "1"})
    listener._handle_feed("SessionStatus", {"Status": "Started"})
    assert calls == ["track_clear", "race_start"]
    assert state.lights_out_at == 5000.0


def test_started_in_snapshot_is_not_lights_out(monkeypatch):
    """Reconnecting mid-race: the snapshot's Started must not pretend lights-out is now."""
    state, listener, calls = _race_listener(monkeypatch)
    listener._handle_feed("SessionInfo", _RACE_INFO, is_snapshot=True)
    listener._handle_feed("SessionStatus", {"Status": "Started"}, is_snapshot=True)
    assert calls == []
    assert state.lights_out_at is None


def test_started_in_replay_is_lights_out_but_not_live(monkeypatch):
    # The router decides whether it plays (one start per race, again after a red flag);
    # Sync's lights-out time is for live races only.
    state, listener, calls = _race_listener(monkeypatch)
    state.set_replay_state(True, "playing")
    listener._handle_feed("SessionInfo", _RACE_INFO)
    listener._handle_feed("SessionStatus", {"Status": "Started"})
    assert calls == ["race_start"]
    assert state.track_status == "track_clear"
    assert state.lights_out_at is None


def test_started_in_replay_snapshot_is_not_lights_out(monkeypatch):
    state, listener, calls = _race_listener(monkeypatch)
    state.set_replay_state(True, "loading")
    listener._handle_feed("SessionInfo", _RACE_INFO, is_snapshot=True)
    listener._handle_feed("SessionStatus", {"Status": "Started"}, is_snapshot=True)
    assert calls == []


def test_repeated_live_started_keeps_first_lights_out_time(monkeypatch):
    state, listener, calls = _race_listener(monkeypatch)
    listener._handle_feed("SessionInfo", _RACE_INFO, is_snapshot=True)
    listener._handle_feed("SessionStatus", {"Status": "Started"})
    monkeypatch.setattr("raceflag.f1_listener.time.monotonic", lambda: 9000.0)
    listener._handle_feed("SessionStatus", {"Status": "Started"})
    assert calls == ["race_start", "race_start"]
    assert state.lights_out_at == 5000.0


def test_started_in_qualifying_keeps_break_reset(monkeypatch):
    state, listener, calls = _race_listener(monkeypatch)
    listener._handle_feed("SessionInfo", {"Meeting": {"Name": "X"}, "Type": "Qualifying", "Name": "Qualifying"},
                          is_snapshot=True)
    listener._handle_feed("SessionStatus", {"Status": "Ends"})
    listener._handle_feed("SessionStatus", {"Status": "Started"})
    assert calls == ["break", "unknown"]
    assert state.lights_out_at is None


@pytest.mark.parametrize("end_status", ["Finished", "Finalised", "Ends", "Inactive"])
def test_session_end_clears_lights_out(monkeypatch, end_status):
    state, listener, calls = _race_listener(monkeypatch)
    listener._handle_feed("SessionInfo", _RACE_INFO, is_snapshot=True)
    listener._handle_feed("SessionStatus", {"Status": "Started"})
    assert state.lights_out_at == 5000.0
    listener._handle_feed("SessionStatus", {"Status": end_status})
    assert state.lights_out_at is None


# ── Pit exit open (feature 005) ──────────────────────────────────────────────

def _pit_listener(track_status, session_type="Qualifying"):
    from raceflag.state import SessionInfo
    state = AppState()
    state.set_session(SessionInfo(session_type=session_type))
    state.set_track_status(track_status)
    changes = []
    return F1Listener(state=state, on_track_status_change=changes.append), state, changes


def _rc(message):
    return {"Messages": {"1": {"Message": message, "Flag": "GREEN"}}}


@pytest.mark.parametrize("idle", ["unknown", "break", "finished"])
def test_pit_exit_open_turns_an_idle_card_green(idle):
    listener, state, changes = _pit_listener(idle)
    listener._handle_feed("RaceControlMessages", _rc("GREEN LIGHT - PIT EXIT OPEN"))
    assert state.track_status == "track_clear"
    assert changes == ["pit_exit_open"]


@pytest.mark.parametrize("shown", ["track_clear", "yellow_flag", "red_flag", "checkered"])
def test_pit_exit_open_changes_nothing_when_the_card_is_not_idle(shown):
    listener, state, changes = _pit_listener(shown)
    listener._handle_feed("RaceControlMessages", _rc("GREEN LIGHT - PIT EXIT OPEN"))
    assert state.track_status == shown
    assert changes == []


def test_pit_exit_closed_changes_nothing():
    listener, state, changes = _pit_listener("unknown")
    listener._handle_feed("RaceControlMessages", _rc("PIT EXIT CLOSED"))
    assert state.track_status == "unknown"
    assert changes == []


def test_pit_exit_open_in_a_snapshot_sets_status_without_a_flag_change():
    listener, state, changes = _pit_listener("unknown")
    listener._handle_feed("RaceControlMessages", _rc("GREEN LIGHT - PIT EXIT OPEN"), is_snapshot=True)
    assert state.track_status == "track_clear"
    assert changes == []


# ── Tyre column from a snapshot, where Stints is a list (feature 005) ────────

def _tyre_listener(stints):
    state = AppState()
    listener = F1Listener(state=state, on_track_status_change=None)
    listener._handle_feed("TimingData", {"Lines": {"1": {"Position": "1"}}}, is_snapshot=True)
    listener._handle_feed("TimingAppData", {"Lines": {"1": {"Stints": stints}}}, is_snapshot=True)
    return listener, state


def test_snapshot_stint_list_shows_the_latest_tyre():
    _, state = _tyre_listener([{"Compound": "MEDIUM"}, {"Compound": "HARD"}])
    assert state.driver_positions[0].tyre == "H"


def test_partial_update_after_a_snapshot_keeps_the_compound():
    listener, state = _tyre_listener([{"Compound": "SOFT", "TotalLaps": 3}])
    listener._handle_feed("TimingAppData", {"Lines": {"1": {"Stints": {"0": {"TotalLaps": 4}}}}})
    assert state.driver_positions[0].tyre == "S"


def test_pit_stop_after_a_snapshot_shows_the_new_tyre():
    listener, state = _tyre_listener([{"Compound": "SOFT"}])
    listener._handle_feed("TimingAppData", {"Lines": {"1": {"Stints": {"1": {"Compound": "HARD"}}}}})
    assert state.driver_positions[0].tyre == "H"


def test_empty_stint_list_clears_the_tyre():
    listener, state = _tyre_listener([{"Compound": "SOFT"}])
    listener._handle_feed("TimingAppData", {"Lines": {"1": {"Stints": []}}}, is_snapshot=True)
    assert state.driver_positions[0].tyre == ""


# ── The session clock counts from when F1 read it (feature 005) ─────────────

def _clock_stamp(data, replay=False):
    from datetime import datetime, timezone
    from raceflag.f1_listener import F1Listener
    from raceflag.state import AppState

    state = AppState()
    listener = F1Listener(state=state, on_track_status_change=lambda *_: None)
    if replay:
        listener.process_replay_event("ExtrapolatedClock", data, True)
    else:
        listener._handle_feed("ExtrapolatedClock", data, True)
    taken = datetime.fromisoformat(state.session.time_remaining_at.replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - taken).total_seconds()


def _ago(seconds, digits=7):
    from datetime import datetime, timedelta, timezone
    t = datetime.now(timezone.utc) - timedelta(seconds=seconds)
    fraction = (f"{t.microsecond:06d}" + "0")[:digits]
    return t.strftime("%Y-%m-%dT%H:%M:%S") + (f".{fraction}" if digits else "") + "Z"


@pytest.mark.parametrize("digits", [0, 3, 7])
def test_running_clock_joined_late_counts_from_f1s_time(digits):
    age = _clock_stamp({"Utc": _ago(1200, digits), "Remaining": "01:00:00", "Extrapolating": True})
    assert age == pytest.approx(1200, abs=2)


@pytest.mark.parametrize("data", [
    {"Remaining": "01:00:00", "Extrapolating": True},                              # no time given
    {"Utc": "nonsense", "Remaining": "01:00:00", "Extrapolating": True},
    {"Utc": _ago(-600), "Remaining": "01:00:00", "Extrapolating": True},           # in the future
    {"Utc": _ago(30 * 3600), "Remaining": "01:00:00", "Extrapolating": True},      # box clock wrong
    {"Utc": _ago(1200), "Remaining": "01:00:00", "Extrapolating": False},          # stopped clock
])
def test_clock_without_a_usable_time_counts_from_arrival(data):
    assert _clock_stamp(data) == pytest.approx(0, abs=2)


def test_replayed_clock_ignores_the_races_own_time():
    data = {"Utc": _ago(1200), "Remaining": "01:00:00", "Extrapolating": True}
    assert _clock_stamp(data, replay=True) == pytest.approx(0, abs=2)


# ── Gap column outside races ────────────────────────────────────────────────

_TWO_DRIVERS = {
    "1": {"Tla": "VER", "TeamName": "Red Bull Racing"},
    "44": {"Tla": "HAM", "TeamName": "Ferrari"},
}


def _timing_listener():
    state = AppState()
    listener = F1Listener(state=state)
    listener._driver_list = dict(_TWO_DRIVERS)
    return state, listener


def _gaps(state):
    return {p.code: p.gap for p in state.driver_positions}


def test_practice_gap_is_to_the_car_ahead():
    state, listener = _timing_listener()
    listener._handle_feed("TimingData", {"Lines": {
        "1": {"Position": "1", "TimeDiffToFastest": "", "TimeDiffToPositionAhead": ""},
        "44": {"Position": "2", "TimeDiffToFastest": "+0.400", "TimeDiffToPositionAhead": "+0.150"},
    }})
    assert _gaps(state) == {"VER": "", "HAM": "+0.150"}


def test_qualifying_gap_comes_from_the_current_part():
    state, listener = _timing_listener()
    # A snapshot sends Stats as a list; later updates patch it by part number.
    listener._handle_feed("TimingData", {"SessionPart": 1, "Lines": {
        "1": {"Position": "1", "Stats": [{"TimeDiffToFastest": "", "TimeDifftoPositionAhead": ""}]},
        "44": {"Position": "2", "Stats": [{"TimeDiffToFastest": "+0.300", "TimeDifftoPositionAhead": "+0.300"}]},
    }})
    assert _gaps(state)["HAM"] == "+0.300"

    listener._handle_feed("TimingData", {"Lines": {
        "44": {"Stats": {"0": {"TimeDifftoPositionAhead": "+0.200"}}},
    }})
    assert _gaps(state)["HAM"] == "+0.200"

    listener._handle_feed("TimingData", {"SessionPart": 2, "Lines": {}})
    listener._handle_feed("TimingData", {"Lines": {
        "44": {"Stats": {"1": {"TimeDiffToFastest": "+0.111"}}},
    }})
    assert _gaps(state)["HAM"] == "+0.111"


def test_qualifying_part_without_a_time_shows_no_gap():
    state, listener = _timing_listener()
    listener._handle_feed("TimingData", {"SessionPart": 2, "Lines": {
        "44": {"Position": "16", "Stats": [{"TimeDifftoPositionAhead": "+0.050"}, {}]},
    }})
    assert _gaps(state)["HAM"] == ""


def test_reset_forgets_the_qualifying_part():
    state, listener = _timing_listener()
    listener._handle_feed("TimingData", {"SessionPart": 3, "Lines": {}})
    listener.reset_timing_state()
    assert listener._session_part == 0


def test_pit_exit_open_plays_the_green_flash_without_counting_as_the_start():
    from unittest.mock import MagicMock
    from raceflag.flag_router import FlagRouter
    from raceflag.state import SessionInfo
    state = AppState()
    state.set_session(SessionInfo(session_type="Race", is_active=True))
    state.set_replay_state(mode=True, status="playing")
    led = MagicMock()
    router = FlagRouter(state=state, led=led, config=None)

    router.on_flag_change("pit_exit_open")

    assert state.display_track_status == "track_clear"
    led.trigger_timed.assert_called_once_with("green_flag", 30.0)
    # The start itself must still play.
    assert router.resolve("track_clear") == ("track_clear", "race_start")


def test_green_flag_effect_renders_as_the_flashing_green():
    from unittest.mock import MagicMock
    from raceflag.led_controller import LEDController
    led = LEDController.__new__(LEDController)
    led._timed_effect = "green_flag"
    led._step_race_start_animation = MagicMock()
    led._step_track_clear_animation = MagicMock()

    led._render_flag_or_idle()

    led._step_race_start_animation.assert_called_once_with()
    led._step_track_clear_animation.assert_not_called()
