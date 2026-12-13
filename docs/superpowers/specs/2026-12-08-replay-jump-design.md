# Replay: jump to a lap or a session clock time

**Mockup (approved):** https://claude.ai/artifact/3hMK9Ln9fqzEzusoFsn3nk (second row)

## Intent

The owner scrubs a recording to where they want to watch from, types what is on screen into
RaceFlag, presses Go, then starts both together.

## Approaches

- **Event buttons (safety car, red flag, ...):** easy to hit but give the story away.
- **Session clock for every session:** races don't show time remaining on TV.
- **Chosen by the owner:** lap number for races and sprints; time left for practice and
  qualifying, with Q1/Q2/Q3 (SQ1-3) because one qualifying session holds all three.

## Behaviour

- A **Jump to** box under Play/Resume, shown while the replay is loaded or paused, not playing.
- Go never starts playback. Positions, weather, messages, lap, clock and flag show as they were
  at that moment, the clock frozen; the LEDs show a flag in force (red, yellow, safety car, VSC),
  otherwise idle, with no 30 s effects. Jumping works backwards and forwards.
- **Lap N:** the moment the leader starts that lap. Lap 1 is the start itself.
- **Time left:** the first moment the running clock reads that time; failing that, the first
  moment a stopped clock shows it. Digits fill in the colon: 430 is 4:30.
- **Parts:** a new part is a `Started` after the session stopped (`Finished`, `Ends` or
  `Inactive`) with no `Aborted` since the previous `Started` (a red flag stays in its part).
- A lap or time the session never had says so and changes nothing.
- The sync offset is kept. Stop or a new load returns to the start.
- Pausing fills the box with the lap or time left at that moment (and the qualifying part), in
  place of what was typed before.

## Interface

`/api/state` gains `replay_jump`: `null`, or `{"by": "lap"|"time", "parts": ["Q1","Q2","Q3"]}`
(`parts` empty except qualifying). `POST /api/replay/jump` with `{"lap": 23}` or
`{"time_left": 270, "part": 2}`: 200, 404 (never had it), 409 (nothing loaded, or playing),
422 (wrong kind or missing value).

## Not tried yet

No real archive session has been run through this: the part rule and how closely the lap counter
and clock match a broadcast need the test unit.
