from __future__ import annotations
from datetime import date, datetime

import httpx

from raceflag.state import (
    DriverStanding, ConstructorStanding, NextRace, TEAM_COLORS, COUNTRY_FLAGS,
)

BASE_URL = "https://api.jolpi.ca/ergast"

# Calendar fields for the weekend's sessions other than the Grand Prix
_SESSION_NAMES = {
    "FirstPractice": "Practice 1",
    "SecondPractice": "Practice 2",
    "ThirdPractice": "Practice 3",
    "SprintQualifying": "Sprint Qualifying",
    "Sprint": "Sprint",
    "Qualifying": "Qualifying",
}


def _weekend_sessions(race: dict) -> list[dict]:
    sessions = [
        {"name": name, "date": race[key]["date"], "time": race[key].get("time", "")}
        for key, name in _SESSION_NAMES.items()
        if race.get(key, {}).get("date")
    ]
    return sorted(sessions, key=lambda s: (s["date"], s["time"]))


def date_today() -> str:
    return date.today().isoformat()


class JolpicaClient:
    async def _get(self, url: str, **kwargs) -> dict:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, **kwargs)
            resp.raise_for_status()
            return resp.json()

    async def fetch_driver_standings(self) -> list[DriverStanding]:
        try:
            data = await self._get(f"{BASE_URL}/f1/current/driverStandings.json")
        except Exception:
            return []
        try:
            rows = data["MRData"]["StandingsTable"]["StandingsLists"][0]["DriverStandings"]
        except (KeyError, IndexError):
            return []
        result = []
        for row in rows:
            team = row["Constructors"][0]["name"] if row.get("Constructors") else ""
            result.append(DriverStanding(
                position=int(row["position"]),
                full_name=f"{row['Driver']['givenName']} {row['Driver']['familyName']}",
                team=team,
                team_color=TEAM_COLORS.get(team, "#888888"),
                points=int(float(row["points"])),
            ))
        return result

    async def fetch_constructor_standings(self) -> list[ConstructorStanding]:
        try:
            data = await self._get(f"{BASE_URL}/f1/current/constructorStandings.json")
        except Exception:
            return []
        try:
            rows = data["MRData"]["StandingsTable"]["StandingsLists"][0]["ConstructorStandings"]
        except (KeyError, IndexError):
            return []
        result = []
        for row in rows:
            name = row["Constructor"]["name"]
            result.append(ConstructorStanding(
                position=int(row["position"]),
                name=name,
                team_color=TEAM_COLORS.get(name, "#888888"),
                points=int(float(row["points"])),
            ))
        return result

    async def _calendar(self, season: str) -> tuple[int, list]:
        """(season year, races) for "current" or a year. Raises if it can't be read."""
        data = await self._get(f"{BASE_URL}/f1/{season}.json")
        table = data["MRData"]["RaceTable"]
        return int(table.get("season") or date_today()[:4]), table["Races"]

    async def fetch_next_race(self) -> NextRace | None:
        """The next race; an empty one naming the awaited season if no calendar has a race
        to come; None if the calendar couldn't be read."""
        today = date_today()
        try:
            season, races = await self._calendar("current")
            upcoming = [r for r in races if r["date"] >= today]
            if races and not upcoming:
                # Season over: "current" may not have moved on to the next one yet.
                season += 1
                _, races = await self._calendar(str(season))
                upcoming = [r for r in races if r["date"] >= today]
            if not upcoming:
                return NextRace(awaiting_season=season)
            race = upcoming[0]
            country = race["Circuit"]["Location"]["country"]
            dt = datetime.strptime(race["date"], "%Y-%m-%d")
            race_time = race.get("time", "")
            return NextRace(
                name=race["raceName"],
                circuit=race["Circuit"]["circuitName"],
                venue=race["Circuit"]["Location"]["locality"],
                country_flag=COUNTRY_FLAGS.get(country, ""),
                round_number=int(race["round"]),
                race_date=dt.strftime("%A %d %B %Y"),
                race_datetime_utc=f"{race['date']}T{race_time}" if race_time else "",
                sessions=_weekend_sessions(race),
            )
        except Exception:
            return None
