# Replay Jump Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans.

**Spec:** `docs/superpowers/specs/2026-12-08-replay-jump-design.md`

**Architecture:** The box already holds the whole session. A jump rebuilds state by re-applying
the events up to the target as a snapshot, then plays on from there.

## Global Constraints

- No new settings, dependencies, `config.json` keys or update-path changes.

## Review Focus

- A red flag in Q2 must not count as Q3.
- Jumping while paused must not play anything until Resume.
- Jumping mid-race must not make the next green play the race start.
- The clock stays frozen until Play/Resume, then runs.
- A rebuild of ~30,000 events on a Pi Zero must not recompute positions per event.

## Tasks

- [x] 1. `ReplayManager`: `jump_info`, `find_lap`, `find_time_left`, `rewind_to`, play from there.
- [x] 2. `F1Listener.rebuild`, `FlagRouter.jump_to`.
- [x] 3. `POST /api/replay/jump`, `replay_jump` in state.
- [x] 4. The Jump to box; node check; screenshot.
- [x] 5. Changelog, specs, full tests, commits.
