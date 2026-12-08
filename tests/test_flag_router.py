import asyncio
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from raceflag.flag_router import FlagRouter, TIMED_EFFECTS
from raceflag.led_controller import LEDController, MockStrip
from raceflag.state import AppState, SessionInfo


def _router(session_type="Race", delay=0.0, replay=False, active=True):
    state = AppState()
    state.set_session(SessionInfo(session_type=session_type, is_active=active))
    if replay:
        state.set_replay_state(True, "playing")
    led = MagicMock()
    config = SimpleNamespace(delay_seconds=delay)
    return FlagRouter(state=state, led=led, config=config), state, led


def test_live_race_start_shows_track_clear_and_plays_race_start():
    router, state, led = _router()
    router.on_flag_change("race_start")
    assert state.display_track_status == "track_clear"
    led.trigger_timed.assert_called_once_with("race_start", TIMED_EFFECTS["race_start"])


def test_live_first_allclear_is_not_promoted():
    router, _, _ = _router()
    assert router.resolve("track_clear") == ("track_clear", "track_clear")


def test_replay_first_allclear_is_promoted_once():
    router, _, _ = _router(replay=True)
    assert router.resolve("track_clear") == ("track_clear", "race_start")
    assert router.resolve("track_clear") == ("track_clear", "track_clear")


def test_replay_promotion_resets_after_session_end():
    router, _, _ = _router(replay=True)
    router.resolve("track_clear")
    router.resolve("finished")
    assert router.resolve("track_clear") == ("track_clear", "race_start")


def test_live_race_start_blocks_later_replay_style_promotion():
    router, _, _ = _router()
    assert router.resolve("race_start") == ("track_clear", "race_start")
    assert router.resolve("track_clear") == ("track_clear", "track_clear")


# ── One start per race, again after a red flag (feature 004, ESP32 rule) ─────

def test_repeated_lights_out_shows_all_clear_and_plays_nothing():
    router, state, led = _router()
    router.on_flag_change("race_start")
    led.reset_mock()
    state.set_display_track_status("yellow_flag")
    router.on_flag_change("race_start")
    assert state.display_track_status == "track_clear"
    led.trigger_timed.assert_not_called()
    led.trigger.assert_not_called()
    led.force_trigger.assert_not_called()


def test_repeated_lights_out_resolves_to_no_effect():
    router, _, _ = _router()
    router.resolve("race_start")
    assert router.resolve("race_start") == ("track_clear", None)


def test_lights_out_after_red_flag_plays_start_again():
    router, _, led = _router()
    router.on_flag_change("race_start")
    router.on_flag_change("red_flag")
    led.reset_mock()
    router.on_flag_change("race_start")
    led.trigger_timed.assert_called_once_with("race_start", TIMED_EFFECTS["race_start"])


def test_red_flag_allows_only_one_restart():
    router, _, _ = _router()
    router.resolve("race_start")
    router.resolve("red_flag")
    assert router.resolve("race_start") == ("track_clear", "race_start")
    assert router.resolve("race_start") == ("track_clear", None)


def test_red_flag_before_the_start_does_not_allow_a_second_start():
    router, _, _ = _router()
    router.resolve("red_flag")
    router.resolve("race_start")
    assert router.resolve("race_start") == ("track_clear", None)


def test_session_end_allows_the_next_start():
    router, _, _ = _router()
    router.resolve("race_start")
    router.resolve("finished")
    assert router.resolve("race_start") == ("track_clear", "race_start")


def test_replay_play_with_promoted_allclear_then_started_plays_once():
    # At Play the re-fired pre-race AllClear is promoted, then F1's Started arrives.
    router, _, led = _router(replay=True)
    router.on_flag_change("track_clear")
    router.on_flag_change("race_start")
    assert [c.args[0] for c in led.trigger_timed.call_args_list] == ["race_start"]


def test_replay_restart_after_red_flag_plays_start():
    router, _, led = _router(replay=True)
    router.on_flag_change("track_clear")      # promoted start
    router.on_flag_change("red_flag")
    led.reset_mock()
    router.on_flag_change("race_start")       # Started at the restart
    led.trigger_timed.assert_called_once_with("race_start", TIMED_EFFECTS["race_start"])


def test_live_start_plays_in_a_new_session_even_if_the_end_was_missed():
    # The session end can arrive only in a snapshot (never reaches the router); the
    # listener still clears the lights-out time, so the next race is a new start.
    router, state, _ = _router()
    state.set_lights_out_at(1000.0)
    assert router.resolve("race_start") == ("track_clear", "race_start")
    state.set_lights_out_at(None)      # session ended (snapshot)
    state.set_lights_out_at(2000.0)    # next race's lights-out
    assert router.resolve("race_start") == ("track_clear", "race_start")


def test_next_live_race_starts_after_an_end_seen_only_in_a_snapshot():
    from raceflag.f1_listener import F1Listener
    router, state, led = _router(active=False)
    listener = F1Listener(state=state, on_track_status_change=router.on_flag_change)
    race = {"Meeting": {"Name": "X"}, "Type": "Race", "Name": "Race"}
    listener._handle_feed("SessionInfo", race, is_snapshot=True)
    listener._handle_feed("SessionStatus", {"Status": "Started"})           # race 1
    listener._handle_feed("SessionStatus", {"Status": "Finalised"}, is_snapshot=True)
    listener._handle_feed("SessionStatus", {"Status": "Inactive"}, is_snapshot=True)
    led.reset_mock()
    listener._handle_feed("SessionStatus", {"Status": "Started"})           # race 2
    assert [c.args[0] for c in led.trigger_timed.call_args_list] == ["race_start"]


def test_live_repeat_in_the_same_session_plays_nothing():
    router, state, _ = _router()
    state.set_lights_out_at(1000.0)
    router.resolve("race_start")
    assert router.resolve("race_start") == ("track_clear", None)


def test_live_start_plays_after_a_replay_played_its_start():
    router, state, _ = _router(replay=True)
    router.resolve("track_clear")      # replay's promoted start
    state.set_replay_state(False, "idle")
    state.set_lights_out_at(1000.0)
    assert router.resolve("race_start") == ("track_clear", "race_start")


def test_new_race_lets_a_replay_promote_its_start_after_a_live_race():
    router, state, _ = _router()
    state.set_lights_out_at(1000.0)
    router.resolve("race_start")       # live start; the session end never arrived
    state.set_replay_state(True, "loading")
    router.new_race()
    assert router.resolve("track_clear") == ("track_clear", "race_start")


async def test_delayed_repeated_lights_out_updates_page_only():
    router, state, led = _router(delay=0.05)
    router.on_flag_change("race_start")
    await asyncio.sleep(0.08)
    led.reset_mock()
    state.set_display_track_status("yellow_flag")
    router.on_flag_change("race_start")
    assert state.display_track_status == "yellow_flag"  # waits for the delay
    await asyncio.sleep(0.08)
    assert state.display_track_status == "track_clear"
    led.trigger_timed.assert_not_called()


async def test_delayed_race_start_waits_for_delay():
    router, state, led = _router(delay=0.05)
    router.on_flag_change("race_start")
    led.trigger_timed.assert_not_called()
    await asyncio.sleep(0.12)
    assert state.display_track_status == "track_clear"
    led.trigger_timed.assert_called_once()
    assert led.trigger_timed.call_args.args[0] == "race_start"


async def test_sync_cancels_pending_race_start_and_plays_once():
    router, state, led = _router(delay=0.05)
    state.set_lights_out_at(1000.0)
    router.on_flag_change("race_start")
    router.sync(12.3)
    led.set_delay.assert_called_once_with(12.3)
    assert state.display_track_status == "track_clear"
    led.trigger_timed.assert_called_once_with(
        "race_start", TIMED_EFFECTS["race_start"], flush_before=None)
    await asyncio.sleep(0.12)
    led.trigger_timed.assert_called_once()  # the cancelled original never fires


def test_sync_without_pending_race_start_plays_once():
    router, state, led = _router(delay=0.0)
    state.set_lights_out_at(1000.0)
    router.on_flag_change("race_start")  # delay 0: played immediately, nothing pending
    led.trigger_timed.reset_mock()
    router.sync(0.0)
    led.trigger_timed.assert_called_once_with(
        "race_start", TIMED_EFFECTS["race_start"], flush_before=None)


def test_sync_without_lights_out_flushes_whole_queue():
    router, _, led = _router()
    router.sync(5.0)
    led.trigger_timed.assert_called_once_with(
        "race_start", TIMED_EFFECTS["race_start"], flush_before=None)


def _real_router(tmp_path, delay):
    """FlagRouter on a real LEDController (thread not started) in a live race."""
    state = AppState()
    state.set_session(SessionInfo(session_type="Race", is_active=True))
    led = LEDController(strip=MockStrip(10), effects_path=tmp_path / "missing.json",
                        delay_seconds=delay)
    router = FlagRouter(state=state, led=led, config=SimpleNamespace(delay_seconds=delay))
    return router, state, led


def _queued(led):
    items = []
    while not led._queue.empty():
        items.append(led._queue.get_nowait())
    return items


def _record_display(state):
    seen = []
    original = state.set_display_track_status

    def spy(status):
        seen.append(status)
        original(status)

    state.set_display_track_status = spy
    return seen


def _other_tasks():
    return [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]


async def test_sync_keeps_flags_that_arrived_after_lights_out(tmp_path):
    # A lap-1 yellow received after lights-out is re-added to the LED queue from the
    # router's log; a pre-lights-out item is flushed.
    router, state, led = _real_router(tmp_path, delay=30.0)
    state.set_lights_out_at(time.monotonic())
    router.on_flag_change("race_start")
    led._queue.put(("safety_car", time.monotonic() - 50.0))  # stale, predates the start
    router.on_flag_change("yellow_flag")

    router.sync(5.0)

    assert [flag for flag, _ in _queued(led)] == ["yellow_flag"]
    for task in _other_tasks():
        task.cancel()


async def test_sync_retimes_flag_that_already_fired_on_old_delay_zero(tmp_path):
    # First use: delay 0. A lap-1 yellow has already fired and left the LED queue
    # before Sync; it must come back on the new delay, LEDs and displayed status.
    router, state, led = _real_router(tmp_path, delay=0.0)
    state.set_lights_out_at(time.monotonic())
    router.on_flag_change("race_start")
    before = time.monotonic()
    router.on_flag_change("yellow_flag")
    after = time.monotonic()
    led._drain_queue()  # delay 0: the yellow fires and leaves the queue
    assert led._queue.empty()

    router.sync(0.05)

    queued = _queued(led)
    assert [flag for flag, _ in queued] == ["yellow_flag"]
    assert before <= queued[0][1] <= after  # original arrival time, not the Sync press
    await asyncio.sleep(0.1)
    assert state.display_track_status == "yellow_flag"


async def test_sync_retimes_display_from_old_long_delay(tmp_path):
    # Old delay 5 s: the yellow and the AllClear are waiting on 5 s display tasks.
    # Sync re-times both onto 0.05 s and cancels the old tasks.
    router, state, led = _real_router(tmp_path, delay=5.0)
    state.set_lights_out_at(time.monotonic())
    router.on_flag_change("race_start")
    router.on_flag_change("yellow_flag")
    router.on_flag_change("track_clear")
    seen = _record_display(state)

    router.sync(0.05)

    assert [flag for flag, _ in _queued(led)] == ["yellow_flag"]
    await asyncio.sleep(0.2)
    assert seen == ["track_clear", "yellow_flag", "track_clear"]
    assert state.display_track_status == "track_clear"
    assert _other_tasks() == []  # the old 5 s tasks were cancelled


async def test_idle_status_clears_the_sync_log(tmp_path):
    router, state, led = _real_router(tmp_path, delay=0.0)
    state.set_lights_out_at(time.monotonic())
    router.on_flag_change("race_start")
    router.on_flag_change("yellow_flag")
    router.on_flag_change("finished")
    seen = _record_display(state)

    router.sync(0.05)

    assert _queued(led) == []
    assert led._timed_effect == "race_start"
    await asyncio.sleep(0.1)
    assert seen == ["track_clear"]  # only the race start; nothing re-timed
    assert _other_tasks() == []


async def test_replay_changes_are_never_logged_for_sync():
    router, state, led = _router(replay=True)
    router.on_flag_change("race_start")
    router.on_flag_change("yellow_flag")
    router.sync(0.05)
    led.trigger_at.assert_not_called()
    assert _other_tasks() == []
    assert state.display_track_status == "track_clear"


async def test_sync_cancels_every_pending_race_start():
    router, _, led = _router(delay=0.05)
    router.on_flag_change("race_start")
    router.on_flag_change("race_start")  # second lights-out while the first is pending
    router.sync(10.0)
    await asyncio.sleep(0.12)
    led.trigger_timed.assert_called_once()  # only Sync's race start plays


async def test_second_sync_recalculates():
    router, _, led = _router(delay=0.05)
    router.on_flag_change("race_start")
    router.sync(10.0)
    router.sync(11.5)
    assert [c.args[0] for c in led.set_delay.call_args_list] == [10.0, 11.5]
    assert led.trigger_timed.call_count == 2
    await asyncio.sleep(0.12)
    assert led.trigger_timed.call_count == 2


def test_continuous_flag_goes_to_led_queue_live():
    router, _, led = _router()
    router.on_flag_change("yellow_flag")
    led.trigger.assert_called_once_with("yellow_flag")


def test_idle_status_sets_idle():
    router, state, led = _router()
    router.on_flag_change("finished")
    assert state.display_track_status == "finished"
    led.set_idle.assert_called_once_with(True)


# ── Lowering the delay while changes wait (feature 003) ──────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("older", ["track_clear", "yellow_flag", "finished"])
async def test_waiting_change_older_than_one_already_shown_is_skipped(older):
    router, state, led = _router(delay=0.05)
    router.on_flag_change(older)
    await asyncio.sleep(0.02)
    router._config.delay_seconds = 0.0
    router.on_flag_change("red_flag")
    led.reset_mock()
    await asyncio.sleep(0.1)
    assert state.display_track_status == "red_flag"
    led.trigger_timed.assert_not_called()
    led.set_idle.assert_not_called()


@pytest.mark.asyncio
async def test_older_change_is_skipped_when_the_newer_one_also_waited():
    router, state, led = _router(delay=0.2)
    router.on_flag_change("track_clear")
    await asyncio.sleep(0.02)
    router._config.delay_seconds = 0.02
    router.on_flag_change("yellow_flag")
    await asyncio.sleep(0.3)
    assert state.display_track_status == "yellow_flag"
    led.trigger_timed.assert_not_called()


@pytest.mark.asyncio
async def test_sync_replays_changes_that_were_already_shown():
    router, state, _ = _router(delay=0.01)
    router.on_flag_change("race_start")
    await asyncio.sleep(0.02)
    router.on_flag_change("yellow_flag")
    await asyncio.sleep(0.04)
    assert state.display_track_status == "yellow_flag"
    router.sync(0.1)
    assert state.display_track_status == "track_clear"
    await asyncio.sleep(0.15)
    assert state.display_track_status == "yellow_flag"


# ── Replay jump (feature 006) ────────────────────────────────────────────────

def test_jump_to_a_flag_shows_it_without_timed_effects():
    router, state, led = _router(replay=True)
    router.jump_to("safety_car", started=True)
    assert state.display_track_status == "safety_car"
    led.force_idle.assert_called_once_with()
    led.force_trigger.assert_called_once_with("safety_car")
    led.trigger_timed.assert_not_called()


def test_after_a_mid_race_jump_the_next_green_is_not_a_race_start():
    router, _, led = _router(replay=True)
    router.jump_to("track_clear", started=True)
    led.force_trigger.assert_not_called()
    assert router.resolve("track_clear") == ("track_clear", "track_clear")


def test_after_jumping_back_to_the_start_it_plays_again():
    router, _, _ = _router(replay=True)
    router.resolve("track_clear")
    router.jump_to("unknown", started=False)
    assert router.resolve("track_clear") == ("track_clear", "race_start")


def test_jump_into_a_red_flag_lets_the_restart_play():
    router, _, _ = _router(replay=True)
    router.jump_to("red_flag", started=True)
    assert router.resolve("race_start") == ("track_clear", "race_start")
