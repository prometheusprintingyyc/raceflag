# v0.2.39 (beta) — checks on the test unit

Update from 0.2.38 with the page's **Update** button, reboot, and confirm the page shows 0.2.39.

## Wi-Fi power saving

- [ ] **Reboot.** The unit rejoins your network by itself. Over SSH, `iw wlan0 get power_save`
      says `Power save: off` (don't set it by hand first).
- [ ] **Router off for 10+ minutes, then on.** The setup network `RaceFlag-Setup` appears while the
      router is off. Within about 10 minutes of the router returning, the unit rejoins without you
      doing anything, and `iw wlan0 get power_save` says `off` again.
- [ ] **Setup from scratch.** Hold the reset button for 10 seconds, join `RaceFlag-Setup`, enter your
      Wi-Fi. The unit connects and power saving is `off`. Reboot once more: it still connects.

If a check fails, note the time and what the lights did. `journalctl -u raceflag -b` has the log
(it may be lost on reboot, so read it first).

## Other changes in this build

- [ ] Qualifying replay: the **Gap** column fills in, and changes between Q1, Q2 and Q3.
- [ ] Practice replay: the Gap column fills in.
- [ ] Pit lane opening flashes **green**, not green/red.
- [ ] Unplug the unit with the page open: **Settings → Live timing feed** says "Can't reach
      RaceFlag", with no banner on the main page.
