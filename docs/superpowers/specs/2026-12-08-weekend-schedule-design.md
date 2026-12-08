# Weekend schedule on the Next Race card

**Mockup:** https://claude.ai/artifact/8iRbdXqPUJc2VLbKvNM4gL ("B revised")

## Intent

Owners see when every session of the next race weekend starts, in their own local time.

## Approaches

- **A, one line per session:** shortest card, but the day and date repeat on every line.
- **B, grouped by day:** easier to scan, taller. **Chosen by the owner**, with the Grand Prix
  moved out of the list and its date and time put with the race info at the top.

## Card, top to bottom

1. Flag, race name, circuit and round (as today).
2. One line: the Grand Prix's day, date and time, local, then a dash, then the countdown
   (`Sunday Mar 15 · 1:00 AM – 1D 13H 0M`). Wraps on a very narrow screen. Replaces today's date
   line. The countdown's letters are capitals (D, H, M).
3. The other sessions, under a heading for each local day, with their start time.
4. "Times shown in your local time".

## Behaviour

- Times are converted by the viewing browser, in its own time zone and 12/24-hour style. The
  box's saved time zone is not used.
- Days are the viewer's local days, so a session can fall on a different day than at the track.
- Sessions that have started are dimmed; the first one still to start is marked **NEXT** and
  highlighted. Jolpica gives no end times, so the mark moves on at a session's start.
- A session with a date but no time shows "Time TBC" under the calendar's date, and is never
  marked. If the race has no time, the top line shows the date alone, as today.
- No sessions (older data, or the ESP32 until it sends them): the card shows without a list.
- Between seasons the card is unchanged ("Season complete – ... coming soon"), with no list.

## Data

`next_race` in `GET /api/state` gains `sessions`: a list in start order of
`{"name", "date", "time"}`, where `date` is `YYYY-MM-DD` and `time` is `HH:MM:SSZ` or `""`.
It holds whichever of these the calendar has: `FirstPractice` (Practice 1), `SecondPractice`
(Practice 2), `ThirdPractice` (Practice 3), `SprintQualifying` (Sprint Qualifying), `Sprint`
(Sprint), `Qualifying` (Qualifying). The Grand Prix is not in the list.

No new requests to Jolpica, no new settings, no `config.json` change, no change to the update path.

## Also in the same work

Feature 013 and `contracts/api.md` in raceflag_specs, PARITY (Pi beta, ESP32 to do), and the
changelog. Built on `beta`.

## Not included

Session end times, reminders, and any change to how the next race is chosen or to the LEDs.
