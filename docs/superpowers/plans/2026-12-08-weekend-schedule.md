# Weekend Schedule on the Next Race Card Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Show the next race weekend's sessions, in the viewer's local time, on the Next Race card.

**Architecture:** The box adds `sessions` to `next_race` from the calendar it already downloads.
The page does all time conversion and grouping.

**Tech Stack:** Python dataclasses, vanilla JS/CSS, pytest (node for the page check).

**Spec:** `docs/superpowers/specs/2026-12-08-weekend-schedule-design.md`

## Global Constraints

- No new Jolpica requests, settings, `config.json` keys, dependencies or update-path changes.
- Session names: Practice 1, Practice 2, Practice 3, Sprint Qualifying, Sprint, Qualifying.
- Copy: `Time TBC`, `NEXT`, `Times shown in your local time`; countdown `1D 13H 0M`.

## Review Focus

- A session late at night UTC lands under the viewer's local day, not the calendar's.
- A session with no time keeps its calendar date (not shifted a day west of UTC).
- A race with no time still shows its date, and no "Invalid Date".
- No sessions (ESP32, between seasons): no list, no footnote, no leftover from the last render.
- A narrow phone: the date and countdown line wraps instead of overflowing.

### Task 1: Sessions in `next_race`

**Files:** `raceflag/state.py`, `raceflag/api_client.py`, `tests/test_api_client.py`

**Interfaces:** Produces `NextRace.sessions: list[dict]`, each `{"name", "date", "time"}`, in
`(date, time)` order; `time` is `""` when the calendar has none.

- [ ] Failing tests: a sprint weekend gives the four sessions in start order without the Grand
      Prix; a session with no time has `time == ""`; no session fields gives `[]`.
- [ ] Implement, run `pytest tests/test_api_client.py`, commit with Task 2.

### Task 2: The card

**Files:** `raceflag/frontend/index.html`, `app.js`, `style.css`

**Interfaces:** Consumes `next_race.sessions`. Produces `renderNextRace(nr, now = new Date())`.

- [ ] Failing node check (outside the repo) of `renderNextRace` covering the Review Focus lines.
- [ ] Implement; run the check; screenshot the real page served by the real app with made-up
      upcoming dates.

### Task 3: Docs and specs

**Files:** `CHANGELOG.md`; raceflag_specs `features/013-standings-next-race.md`,
`contracts/api.md`, `PARITY.md`

- [ ] Beta callouts, ESP32 to do; full `pytest`; one commit per repo.
