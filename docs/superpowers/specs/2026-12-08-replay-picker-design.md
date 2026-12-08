# Replay picker: season, Grand Prix, session

**Mockup:** https://claude.ai/artifact/3hMK9Ln9fqzEzusoFsn3nk ("Combined")

## Intent

Replay practice and qualifying as well as sprints and races, without one long list.

## Approaches

- **A, two drop-downs and a session list with a Load button each:** one tap to load, taller.
- **B, three stacked drop-downs and Load:** compact, sessions hidden until opened.
- **Chosen by the owner:** A's Season and Grand Prix row, then one Session drop-down and a large
  Load button.

## Behaviour

- **Season:** 2025 and 2026 for now. 2027 is not added until the owner asks.
- **Grand Prix:** the chosen season's weekends that have at least one finished session, newest
  first. Pre-season testing is left out. Round numbers show only if F1's list has them.
- **Session:** the chosen weekend's finished sessions, newest first: Race, Qualifying, Sprint,
  Sprint Qualifying, Practice 1-3, whichever it had.
- **Opens on** the newest season with a finished session, its newest weekend, and that
  weekend's newest session. So from January 2027 it opens on 2026 instead of an empty list.
- **Load** and everything after it (progress, the race name chip, Play, Pause, Stop, sync
  offset) work as today. The chip names the session, e.g. "2026 Chinese Grand Prix (Qualifying)".
- **F1 login:** "F1 login needed" as today. A season F1 has no list for must not be reported as
  a login problem.

## Playback of practice and qualifying

Plays as it happened, in real time, from the session's first green, including the breaks between
Q1, Q2 and Q3. No race-start animation; green shows as All Clear. This has never been run, so a
real qualifying and a real practice are tried on the test unit before the picker is finished,
and anything wrong is fixed as part of this work.

## Interface

`GET /api/replay/sessions?year=YYYY` returns all of that season's finished sessions. Each entry
keeps `name`, `path`, `date`, `circuit` and adds `meeting` and `session`. The page does the
grouping. The ESP32 uses the same page, so its column is set to to-do.

## Not included

Seasons before 2025, choosing a point to start from, and the replay button on the weekend
schedule (kept for later in this replay work unless the owner wants it now).
