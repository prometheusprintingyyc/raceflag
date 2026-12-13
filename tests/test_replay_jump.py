"""Jump to a lap or a session clock time (feature 006)."""
import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from raceflag.f1_listener import F1Listener
from raceflag.replay_manager import ReplayManager
from raceflag.state import AppState


def _stream(*rows):
    return "".join(f"{ts}{json.dumps(data)}\n" for ts, data in rows)


async def _loaded(streams, on_feed=None):
    async def get(url, **_):
        topic = url.rsplit("/", 1)[1].removesuffix(".jsonStream")
        resp = MagicMock()
        resp.status_code = 200 if topic in streams else 404
        resp.text = streams.get(topic, "")
        return resp

    client = AsyncMock()
    client.get = AsyncMock(side_effect=get)
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=client)
    ctx.__aexit__ = AsyncMock(return_value=False)
    rm = ReplayManager(on_feed=on_feed)
    with patch("raceflag.replay_manager.httpx.AsyncClient", return_value=ctx):
        await rm.load_session("2026/x/")
    return rm


def _clock(remaining, running):
    return {"Remaining": remaining, "Extrapolating": running}


# Lights-out (first Started) is at 00:10:00, so jump targets are relative to that.
RACE = {
    "SessionInfo": _stream(("00:00:01.000", {"Type": "Race", "Name": "Race"})),
    "SessionStatus": _stream(("00:10:00.000", {"Status": "Started"})),
    "LapCount": _stream(("00:00:02.000", {"CurrentLap": 1, "TotalLaps": 3}),
                        ("00:11:30.000", {"CurrentLap": 2}),
                        ("00:13:00.000", {"CurrentLap": 3})),
}

# Q1 18 min; Q2 has a red flag with 10:00 left; Q3.
QUALI = {
    "SessionInfo": _stream(("00:00:01.000", {"Type": "Qualifying", "Name": "Qualifying"})),
    "SessionStatus": _stream(
        ("00:10:00.000", {"Status": "Started"}),
        ("00:28:00.000", {"Status": "Finished"}),
        ("00:28:05.000", {"Status": "Inactive"}),
        ("00:35:00.000", {"Status": "Started"}),
        ("00:40:00.000", {"Status": "Aborted"}),
        ("00:40:05.000", {"Status": "Inactive"}),
        ("00:50:00.000", {"Status": "Started"}),
        ("01:00:00.000", {"Status": "Inactive"}),
        ("01:08:00.000", {"Status": "Started"})),
    "ExtrapolatedClock": _stream(
        ("00:00:02.000", _clock("00:18:00", False)),
        ("00:10:00.000", _clock("00:18:00", True)),
        ("00:28:00.000", _clock("00:00:00", False)),
        ("00:30:00.000", _clock("00:15:00", False)),
        ("00:35:00.000", _clock("00:15:00", True)),
        ("00:40:00.000", _clock("00:10:00", False)),
        ("00:50:00.000", _clock("00:10:00", True)),
        ("01:00:00.000", _clock("00:00:00", False)),
        ("01:02:00.000", _clock("00:12:00", False)),
        ("01:08:00.000", _clock("00:12:00", True))),
}


def _at(hhmmss):
    h, m, s = (int(x) for x in hhmmss.split(":"))
    return h * 3600 + m * 60 + s - 600  # relative to lights-out at 00:10:00


@pytest.mark.asyncio
async def test_jump_info_matches_the_session_type():
    assert (await _loaded(RACE)).jump_info == {"by": "lap", "parts": []}
    assert (await _loaded(QUALI)).jump_info == {"by": "time", "parts": ["Q1", "Q2", "Q3"]}
    sprint_quali = dict(QUALI, SessionInfo=_stream(
        ("00:00:01.000", {"Type": "Qualifying", "Name": "Sprint Qualifying"})))
    assert (await _loaded(sprint_quali)).jump_info["parts"] == ["SQ1", "SQ2", "SQ3"]
    practice = dict(QUALI, SessionInfo=_stream(
        ("00:00:01.000", {"Type": "Practice", "Name": "Practice 1"})))
    assert (await _loaded(practice)).jump_info == {"by": "time", "parts": []}


@pytest.mark.asyncio
async def test_find_lap():
    rm = await _loaded(RACE)
    assert rm.find_lap(1) == 0.0
    assert rm.find_lap(2) == _at("00:11:30")
    assert rm.find_lap(3) == _at("00:13:00")
    assert rm.find_lap(4) is None
    assert rm.find_lap(0) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("part, left, expected", [
    (1, "18:00", "00:10:00"),  # the start, not the clock waiting before it
    (1, "04:30", "00:23:30"),
    (2, "12:00", "00:38:00"),
    (2, "10:00", "00:40:00"),  # where it first reads 10:00, not the restart
    (2, "04:30", "00:55:30"),  # after the red flag it is still Q2
    (3, "04:30", "01:15:30"),
])
async def test_find_time_left_in_each_part(part, left, expected):
    rm = await _loaded(QUALI)
    m, s = (int(x) for x in left.split(":"))
    assert rm.find_time_left(m * 60 + s, part) == pytest.approx(_at(expected))


@pytest.mark.asyncio
async def test_find_time_left_the_session_never_showed():
    rm = await _loaded(QUALI)
    assert rm.find_time_left(17 * 60, 2) is None  # Q2 is 15 minutes
    assert rm.find_time_left(60, 4) is None


@pytest.mark.asyncio
async def test_clock_at_a_moment():
    rm = await _loaded(QUALI)
    assert rm.clock_at(_at("00:23:30")) == ("00:04:30", True)
    assert rm.clock_at(_at("00:45:00")) == ("00:10:00", False)


@pytest.mark.asyncio
async def test_rewind_returns_what_had_happened_and_play_goes_on_from_there():
    played = []
    rm = await _loaded(RACE, on_feed=lambda t, d, snap: played.append((t, d, snap)))
    played.clear()
    before = rm.rewind_to(rm.find_lap(2))
    assert [d.get("CurrentLap") for t, d in before if t == "LapCount"] == [1, 2]
    rm._play_wall_origin = 0.0
    with patch("raceflag.replay_manager.time.monotonic", return_value=10_000.0):
        await rm._playback_loop()
    assert [d for t, d, snap in played] == [{"CurrentLap": 3}]


@pytest.mark.asyncio
async def test_rewind_to_the_start_keeps_only_what_came_before_it():
    rm = await _loaded(RACE)
    rm.rewind_to(rm.find_lap(3))
    before = rm.rewind_to(0.0)
    assert "SessionStatus" not in [t for t, _ in before]


@pytest.mark.asyncio
async def test_jump_while_paused_plays_nothing_until_resume():
    played = []
    rm = await _loaded(RACE, on_feed=lambda t, d, snap: played.append(t))
    await rm.play()
    rm.pause()
    played.clear()
    old_task = rm._task
    rm.rewind_to(rm.find_lap(3))
    assert rm._task is not old_task and rm._paused
    await asyncio.sleep(0.12)
    assert played == []
    rm.stop()


# ── Rebuilding the page's data at the target ─────────────────────────────────

def test_rebuild_replaces_state_and_computes_positions_once():
    state = AppState()
    listener = F1Listener(state=state, on_track_status_change=MagicMock())
    listener.process_replay_event("RaceControlMessages",
                                  {"Messages": {"1": {"Message": "OLD"}}}, True)
    calls = []
    original = listener._rebuild_positions
    listener._rebuild_positions = lambda: (calls.append(listener._bulk), original())
    listener.rebuild([
        ("SessionInfo", {"Type": "Race"}),
        ("TrackStatus", {"Status": "1"}),
        ("SessionStatus", {"Status": "Inactive"}),
        ("SessionStatus", {"Status": "Started"}),
        ("TimingData", {"Lines": {"1": {"Position": "2"}}}),
        ("TimingData", {"Lines": {"1": {"Position": "1"}}}),
    ])
    assert [p.position for p in state.driver_positions] == [1]
    assert calls.count(False) == 1  # only the one at the end does any work
    assert state.race_control_messages == []
    assert state.track_status == "track_clear"  # not "unknown" after the race's Started
    listener._on_track_status_change.assert_not_called()


# ── The real pieces together, wired as in main.py ────────────────────────────

def test_jumping_forwards_and_back_through_a_race(tmp_path):
    from fastapi.testclient import TestClient

    from raceflag.config import Config
    from raceflag.flag_router import FlagRouter
    from raceflag.web_server import create_app

    streams = dict(
        RACE,
        TrackStatus=_stream(("00:09:00.000", {"Status": "1"}),
                            ("00:12:00.000", {"Status": "4"}),
                            ("00:13:30.000", {"Status": "1"})),
        TimingData=_stream(("00:09:00.000", {"Lines": {"1": {"Position": "1"}}}),
                           ("00:12:30.000", {"Lines": {"1": {"Position": "3"}}})),
        RaceControlMessages=_stream(("00:12:00.000", {"Messages": {"1": {"Message": "SAFETY CAR DEPLOYED"}}})),
        ExtrapolatedClock=_stream(("00:10:00.000", _clock("02:00:00", True))),
    )
    state, config, led = AppState(), Config(), MagicMock()
    router = FlagRouter(state=state, led=led, config=config)
    listener = F1Listener(state=state, on_track_status_change=router.on_flag_change)
    replay = ReplayManager(on_feed=listener.process_replay_event)
    app = create_app(state=state, config=config, led=led, config_path=tmp_path / "c.json",
                     replay_manager=replay, on_replay_event=router.on_flag_change,
                     listener=listener, flag_router=router)

    async def get(url, **_):
        topic = url.rsplit("/", 1)[1].removesuffix(".jsonStream")
        return MagicMock(status_code=200 if topic in streams else 404, text=streams.get(topic, ""))

    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=MagicMock(get=get))
    ctx.__aexit__ = AsyncMock(return_value=False)

    def seen():
        s = client.get("/api/state").json()
        return (s["replay_status"], s["track_status"],
                [p["position"] for p in s["driver_positions"]],
                len(s["race_control_messages"]), s["session"]["time_remaining"])

    with TestClient(app) as client:
        with patch("raceflag.replay_manager.httpx.AsyncClient", return_value=ctx):
            client.post("/api/replay/load", json={"session_path": "p/", "session_name": "R"})
        assert client.post("/api/replay/jump", json={"lap": 3}).status_code == 200
        assert seen() == ("ready", "safety_car", [3], 1, "01:57:00")
        led.force_trigger.assert_called_with("safety_car")
        assert state.display_track_status == "safety_car"
        assert client.post("/api/replay/jump", json={"lap": 2}).status_code == 200
        assert seen() == ("ready", "track_clear", [1], 0, "01:58:30")
        client.post("/api/replay/play")
        assert state.replay_status == "playing" and state.session.extrapolating
        client.post("/api/replay/pause")
        client.post("/api/replay/jump", json={"lap": 3})
        assert seen() == ("paused", "safety_car", [3], 1, "01:57:00")
        assert state.session.extrapolating is False
        client.post("/api/replay/resume")
        assert state.session.extrapolating is True
        client.post("/api/replay/stop")
        assert state.replay_jump is None and replay.jump_info is None


# ── Pausing fills the box with where you are ────────────────────────────────

@pytest.mark.asyncio
async def test_part_at_the_current_position():
    rm = await _loaded(QUALI)
    assert [rm.part_at(_at(t)) for t in ("00:20:00", "00:45:00", "00:55:00", "01:10:00")] == [1, 2, 2, 3]


def test_pause_leaves_a_stopped_clock_alone():
    state = AppState()
    state.set_clock("00:10:00", False)
    state.session.time_remaining_at = "2020-01-01T00:00:00.000Z"
    state.freeze_countdown()
    assert state.session.time_remaining == "00:10:00"


def test_pause_says_which_part_it_is_in(tmp_path):
    from fastapi.testclient import TestClient

    from raceflag.config import Config
    from raceflag.web_server import create_app

    state = AppState()
    rm = MagicMock()
    rm._session_name = "Q"
    rm.current_time = 2000.0
    rm.part_at = MagicMock(return_value=2)
    app = create_app(state=state, config=Config(), led=MagicMock(),
                     config_path=tmp_path / "c.json", replay_manager=rm)
    state.set_replay_state(True, "playing")
    state.set_replay_jump({"by": "time", "parts": ["Q1", "Q2", "Q3"]})
    with TestClient(app) as client:
        client.post("/api/replay/pause")
        assert client.get("/api/state").json()["replay_jump"]["part"] == 2
    rm.part_at.assert_called_once_with(2000.0)


# ── Buttons must answer even when playback has fallen behind ────────────────

@pytest.mark.asyncio
async def test_playback_that_is_behind_still_lets_stop_in():
    fed = []
    rm = ReplayManager(on_feed=lambda topic, data, snapshot: fed.append(topic))
    rm._events = [(0.0, "TimingData", {})] * 500  # all overdue at once
    await rm.play()
    await asyncio.sleep(0)   # playback starts
    await asyncio.sleep(0)   # and a button press gets its turn
    assert len(fed) < 500
    rm.stop()
    done = len(fed)
    await asyncio.sleep(0.02)
    assert len(fed) == done


@pytest.mark.asyncio
async def test_pause_takes_effect_while_catching_up():
    fed = []
    rm = ReplayManager(on_feed=lambda topic, data, snapshot: fed.append(topic))
    rm._events = [(0.0, "TimingData", {})] * 500
    await rm.play()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    rm.pause()
    done = len(fed)
    await asyncio.sleep(0.05)
    assert len(fed) == done < 500
    rm.stop()


# ── A replay ends 2 minutes after the session does ──────────────────────────

def _status(*rows):
    return [(t, "SessionStatus", {"Status": s}) for t, s in rows]


@pytest.mark.parametrize("events, expected", [
    (_status((0, "Started"), (3600, "Finished"), (3900, "Finalised"), (4000, "Ends")), 3720),
    # qualifying: only the last part counts
    (_status((0, "Started"), (1080, "Finished"), (1085, "Inactive"), (1500, "Started"),
             (2400, "Finished"), (2405, "Inactive"), (2900, "Started"), (3620, "Finished")), 3740),
    # still running, or stopped by a red flag: play what there is
    (_status((0, "Started"), (600, "Aborted"), (605, "Inactive")), None),
    (_status((0, "Started"), (600, "Finished"), (900, "Started")), None),
    (_status((0, "Started"), (600, "Aborted"), (900, "Ends")), 1020),
])
def test_when_a_replay_ends(events, expected):
    rm = ReplayManager()
    rm._events = events
    assert rm.end_time() == expected


@pytest.mark.asyncio
async def test_playback_stops_2_minutes_after_the_finish():
    fed = []
    rm = ReplayManager(on_feed=lambda topic, data, snapshot: fed.append(data.get("n")))
    rm._events = _status((0, "Started"), (10, "Finished")) + [
        (100, "TimingData", {"n": "cool-down lap"}), (500, "TimingData", {"n": "much later"})]
    clock = [1000.0]

    async def sleep(seconds):
        clock[0] += seconds or 0

    with patch("raceflag.replay_manager.time.monotonic", lambda: clock[0]), \
            patch("raceflag.replay_manager.asyncio.sleep", sleep):
        await rm.play()
        await rm._task
    assert "cool-down lap" in fed and "much later" not in fed
    assert clock[0] - 1000.0 == pytest.approx(130, abs=0.1)  # finish at 10 s, plus 2 minutes


# ── Jumping in a session loaded after another replay ran to its end ─────────

def test_jump_before_play_keeps_the_session_after_an_earlier_replay_finished(tmp_path):
    import time

    from fastapi.testclient import TestClient

    from raceflag.config import Config
    from raceflag.web_server import create_app

    streams = dict(SessionInfo=RACE["SessionInfo"], LapCount=RACE["LapCount"],
                   SessionStatus=_stream(("00:10:00.000", {"Status": "Started"})))
    streams["LapCount"] = _stream(("00:00:02.000", {"CurrentLap": 1}),
                                  ("00:10:00.050", {"CurrentLap": 2}))  # over in 50 ms

    async def get(url, **_):
        topic = url.rsplit("/", 1)[1].removesuffix(".jsonStream")
        return MagicMock(status_code=200 if topic in streams else 404, text=streams.get(topic, ""))

    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=MagicMock(get=get))
    ctx.__aexit__ = AsyncMock(return_value=False)
    state, replay = AppState(), ReplayManager()
    app = create_app(state=state, config=Config(), led=MagicMock(),
                     config_path=tmp_path / "c.json", replay_manager=replay)

    with TestClient(app) as client, \
            patch("raceflag.replay_manager.httpx.AsyncClient", return_value=ctx):
        client.post("/api/replay/load", json={"session_path": "p/", "session_name": "FP1"})
        client.post("/api/replay/play")
        for _ in range(100):
            if state.replay_status == "idle":
                break
            time.sleep(0.02)
        assert state.replay_status == "idle"
        client.post("/api/replay/load", json={"session_path": "p/", "session_name": "FP2"})
        assert client.post("/api/replay/jump", json={"lap": 2}).status_code == 200
        time.sleep(0.1)
        assert state.replay_status == "ready"
