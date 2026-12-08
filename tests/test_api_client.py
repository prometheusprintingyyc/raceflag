import pytest
import httpx
from pytest_mock import MockerFixture
from raceflag.api_client import JolpicaClient
from raceflag.state import AppState, COUNTRY_FLAGS


DRIVER_STANDINGS_RESPONSE = {
    "MRData": {
        "StandingsTable": {
            "StandingsLists": [{
                "DriverStandings": [
                    {
                        "position": "1",
                        "points": "195",
                        "Driver": {"givenName": "Max", "familyName": "Verstappen"},
                        "Constructors": [{"name": "Red Bull Racing"}],
                    },
                    {
                        "position": "2",
                        "points": "171",
                        "Driver": {"givenName": "Lando", "familyName": "Norris"},
                        "Constructors": [{"name": "McLaren"}],
                    },
                ]
            }]
        }
    }
}

CONSTRUCTOR_STANDINGS_RESPONSE = {
    "MRData": {
        "StandingsTable": {
            "StandingsLists": [{
                "ConstructorStandings": [
                    {
                        "position": "1",
                        "points": "303",
                        "Constructor": {"name": "McLaren"},
                    },
                ]
            }]
        }
    }
}

RACE_SCHEDULE_RESPONSE = {
    "MRData": {
        "RaceTable": {
            "Races": [
                {
                    "round": "8",
                    "raceName": "Monaco Grand Prix",
                    "Circuit": {
                        "circuitName": "Circuit de Monaco",
                        "Location": {"locality": "Monte Carlo", "country": "Monaco"},
                    },
                    "date": "2025-05-25",
                },
                {
                    "round": "9",
                    "raceName": "Canadian Grand Prix",
                    "Circuit": {
                        "circuitName": "Circuit Gilles Villeneuve",
                        "Location": {"locality": "Montreal", "country": "Canada"},
                    },
                    "date": "2025-06-15",
                },
            ]
        }
    }
}


@pytest.fixture
def mock_client(mocker: MockerFixture):
    client = JolpicaClient()

    async def fake_get(url, **kwargs):
        if "driverStandings" in url:
            return DRIVER_STANDINGS_RESPONSE
        if "constructorStandings" in url:
            return CONSTRUCTOR_STANDINGS_RESPONSE
        if "current.json" in url:
            return RACE_SCHEDULE_RESPONSE
        return {}

    mocker.patch.object(client, "_get", side_effect=fake_get)
    return client


@pytest.mark.asyncio
async def test_fetch_driver_standings_returns_list(mock_client):
    standings = await mock_client.fetch_driver_standings()
    assert len(standings) == 2
    assert standings[0].full_name == "Max Verstappen"
    assert standings[0].position == 1
    assert standings[0].points == 195
    assert standings[1].full_name == "Lando Norris"


@pytest.mark.asyncio
async def test_fetch_constructor_standings_returns_list(mock_client):
    standings = await mock_client.fetch_constructor_standings()
    assert len(standings) == 1
    assert standings[0].name == "McLaren"
    assert standings[0].points == 303


@pytest.mark.asyncio
async def test_fetch_next_race_returns_future_race(mock_client, mocker):
    mocker.patch("raceflag.api_client.date_today", return_value="2025-06-01")
    race = await mock_client.fetch_next_race()
    assert race.name == "Canadian Grand Prix"
    assert race.round_number == 9
    assert race.race_date == "Sunday 15 June 2025"
    assert race.country_flag == COUNTRY_FLAGS.get("Canada", "")


@pytest.mark.asyncio
async def test_fetch_driver_standings_returns_empty_on_network_error(mocker: MockerFixture):
    client = JolpicaClient()
    mocker.patch.object(client, "_get", side_effect=Exception("network error"))
    result = await client.fetch_driver_standings()
    assert result == []


# ── Off-season: look ahead to next year, and tell "no race" from "no answer" ──

def _calendar(season, *dates):
    return {"MRData": {"RaceTable": {"season": str(season), "Races": [
        {
            "round": str(i + 1),
            "raceName": f"{season} race {i + 1}",
            "Circuit": {"circuitName": "Track", "Location": {"locality": "Town", "country": "Italy"}},
            "date": d,
        }
        for i, d in enumerate(dates)
    ]}}}


def _calendar_client(mocker, calendars: dict):
    """calendars maps the URL's season part ("current", "2027") to a reply or an Exception."""
    client = JolpicaClient()

    async def fake_get(url, **kwargs):
        reply = calendars[url.rsplit("/", 1)[1].removesuffix(".json")]
        if isinstance(reply, Exception):
            raise reply
        return reply

    mocker.patch.object(client, "_get", side_effect=fake_get)
    mocker.patch("raceflag.api_client.date_today", return_value="2026-12-08")
    return client


@pytest.mark.asyncio
async def test_next_race_comes_from_next_year_when_this_season_is_over(mocker):
    client = _calendar_client(mocker, {
        "current": _calendar(2026, "2026-12-06"),
        "2027": _calendar(2027, "2027-03-07", "2027-03-14"),
    })
    race = await client.fetch_next_race()
    assert race.name == "2027 race 1"
    assert race.awaiting_season == 0


@pytest.mark.asyncio
async def test_next_race_reports_the_season_being_waited_for(mocker):
    client = _calendar_client(mocker, {
        "current": _calendar(2026, "2026-12-06"),
        "2027": _calendar(2027),
    })
    race = await client.fetch_next_race()
    assert race.name == ""
    assert race.awaiting_season == 2027


@pytest.mark.asyncio
async def test_empty_current_calendar_waits_for_that_season_not_the_one_after(mocker):
    client = _calendar_client(mocker, {"current": _calendar(2027)})
    race = await client.fetch_next_race()
    assert race.awaiting_season == 2027


@pytest.mark.asyncio
@pytest.mark.parametrize("calendars", [
    {"current": Exception("down")},
    {"current": _calendar(2026, "2026-12-06"), "2027": Exception("down")},
    {"current": {}},
])
async def test_next_race_is_none_when_the_calendar_could_not_be_read(mocker, calendars):
    client = _calendar_client(mocker, calendars)
    assert await client.fetch_next_race() is None


# ── Weekend sessions on the next race (feature 013) ──────────────────────────

async def _next_race_with(mocker, extra: dict):
    calendar = _calendar(2027, "2027-03-14")
    calendar["MRData"]["RaceTable"]["Races"][0].update(extra)
    client = _calendar_client(mocker, {"current": calendar})
    return await client.fetch_next_race()


@pytest.mark.asyncio
async def test_next_race_lists_the_weekend_sessions_in_start_order(mocker):
    race = await _next_race_with(mocker, {
        "time": "07:00:00Z",
        "FirstPractice": {"date": "2027-03-12", "time": "03:30:00Z"},
        "Qualifying": {"date": "2027-03-13", "time": "07:00:00Z"},
        "Sprint": {"date": "2027-03-13", "time": "03:00:00Z"},
        "SprintQualifying": {"date": "2027-03-12", "time": "07:30:00Z"},
    })
    assert [s["name"] for s in race.sessions] == [
        "Practice 1", "Sprint Qualifying", "Sprint", "Qualifying"]
    assert race.sessions[0] == {"name": "Practice 1", "date": "2027-03-12", "time": "03:30:00Z"}


@pytest.mark.asyncio
async def test_session_without_a_time_keeps_its_date(mocker):
    race = await _next_race_with(mocker, {
        "SecondPractice": {"date": "2027-03-12"},
        "ThirdPractice": {"date": "2027-03-13"},
    })
    assert race.sessions == [
        {"name": "Practice 2", "date": "2027-03-12", "time": ""},
        {"name": "Practice 3", "date": "2027-03-13", "time": ""},
    ]


@pytest.mark.asyncio
async def test_calendar_without_sessions_gives_an_empty_list(mocker):
    race = await _next_race_with(mocker, {})
    assert race.sessions == []
