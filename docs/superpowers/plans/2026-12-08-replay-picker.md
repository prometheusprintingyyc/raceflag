# Replay Picker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Pick a season, Grand Prix and session to replay, including practice and qualifying.

**Architecture:** The box returns every finished session of one season; the page groups it.
Loading and playback are unchanged.

**Tech Stack:** FastAPI, vanilla JS/CSS, pytest (node for the page check).

**Spec:** `docs/superpowers/specs/2026-12-08-replay-picker-design.md`

## Global Constraints

- Seasons offered: 2026, 2025. No other season is requested by the page.
- No new settings, `config.json` keys, dependencies or update-path changes.

## Review Focus

- A weekend still in progress: only sessions that have ended are listed (track-local times).
- F1 login missing: the picker says so and Load stays disabled.
- Switching season quickly: a late reply for the old season never replaces the new one.
- The newest season has nothing: the picker opens on the one before.
- F1's list has no round numbers: names show without "R0".

### Task 1: All finished sessions

**Files:** `raceflag/replay_manager.py`, `raceflag/web_server.py`, `tests/test_replay_manager.py`,
`tests/test_web_server.py`

**Interfaces:** Produces `GET /api/replay/sessions[?year=2025]` → newest first, each
`{"name", "path", "date", "circuit", "meeting", "session", "round"}` (`round` 0 if unknown).
`name` is `"<year> <meeting>"` for a race, else `"<year> <meeting> (<session>)"`.

- [ ] Failing tests: all session types; testing, unfinished and path-less sessions left out
      (end = `EndDate` or `StartDate`, minus `GmtOffset`); order; fields; route passes `year`.
- [ ] Implement, run, commit with Task 2.

### Task 2: The picker

**Files:** `raceflag/frontend/index.html`, `app.js`, `style.css`

**Interfaces:** Consumes Task 1. Keeps `#replay-dropdown` (now the Session menu) and
`#btn-replay-load`; adds `#replay-season`, `#replay-gp`.

- [ ] Failing node check of the list loading covering the Review Focus lines, and that
      `app.js` has no duplicate function names.
- [ ] Implement; run the check; screenshot the real page with made-up sessions.

### Task 3: Docs and specs

**Files:** `CHANGELOG.md`; raceflag_specs `features/006-replay-mode.md`, `contracts/api.md`,
`PARITY.md`

- [ ] Beta callouts, ESP32 to do; full `pytest`; one commit per repo.
