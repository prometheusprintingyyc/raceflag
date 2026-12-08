import asyncio
from unittest.mock import AsyncMock

import pytest

from raceflag.main import _refresh_standings_loop
from raceflag.state import AppState, DriverStanding, ConstructorStanding, NextRace

FOUR_HOURS = 4 * 3600


class _Stop(Exception):
    pass


async def _one_cycle(monkeypatch, next_race, drivers=None, constructors=None, state=None):
    """Run one pass of the refresh loop; return (state, seconds it then waits)."""
    state = state or AppState()
    client = AsyncMock()
    client.fetch_driver_standings.return_value = [DriverStanding()] if drivers is None else drivers
    client.fetch_constructor_standings.return_value = (
        [ConstructorStanding()] if constructors is None else constructors)
    client.fetch_next_race.return_value = next_race
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)
        raise _Stop

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    with pytest.raises(_Stop):
        await _refresh_standings_loop(client, state)
    return state, waits[0]


@pytest.mark.asyncio
async def test_failed_calendar_keeps_the_last_race_and_retries_soon(monkeypatch):
    state = AppState()
    state.set_next_race(NextRace(name="Bahrain Grand Prix"))
    state, wait = await _one_cycle(monkeypatch, None, state=state)
    assert state.next_race.name == "Bahrain Grand Prix"
    assert wait == 60


@pytest.mark.asyncio
async def test_off_season_calendar_replaces_the_race_and_waits_four_hours(monkeypatch):
    state = AppState()
    state.set_next_race(NextRace(name="Abu Dhabi Grand Prix"))
    state, wait = await _one_cycle(monkeypatch, NextRace(awaiting_season=2027), state=state)
    assert state.next_race == NextRace(awaiting_season=2027)
    assert wait == FOUR_HOURS


@pytest.mark.asyncio
async def test_next_race_shows_before_the_new_season_has_standings(monkeypatch):
    state, wait = await _one_cycle(
        monkeypatch, NextRace(name="Round 1"), drivers=[], constructors=[])
    assert state.next_race.name == "Round 1"
    assert wait == 60
