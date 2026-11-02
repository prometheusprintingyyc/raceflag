# Updating your RaceFlag from a Mac

Use this when the Update button on RaceFlag's own page doesn't work for your unit. It installs the newest RaceFlag release over your network. Your settings are kept.

## Before you start

- RaceFlag must be plugged in, turned on and connected to the same network as your Mac.
- You need the username and password Prometheus Printing gave you for your RaceFlag.
- Nothing needs installing: the script uses tools that come with macOS.

## How to update

Get `Update RaceFlag.command` from the link Prometheus Printing gives you. If you get a zip, double-click it to extract it first.

1. Double-click `Update RaceFlag.command`. It opens in Terminal.
   macOS may say it "cannot be opened" or "could not verify" the file, because it is not from the App Store. Click Done (or Cancel), then open System Settings > Privacy & Security, scroll down and click "Open Anyway" next to the message about `Update RaceFlag.command`, and confirm. On older macOS versions you can instead Control-click the file, choose Open, then Open again.
   If double-clicking still doesn't work, see "Running it from Terminal" below.
2. Type the username when asked, then press Return.
3. Check the line that says which version will be installed, type `Y` and press Return.
4. When asked, type the password and press Return. Nothing shows on screen while you type; that is normal.5. Wait. Do not unplug RaceFlag or close the window. The unit restarts by itself and it can take a few minutes.

When it says "RaceFlag updated to ...", you are done and can close the window.

## What the messages mean

- "Can't reach RaceFlag at ..." - the unit is off, or on a different network. Check it, or see "Finding RaceFlag" below.
- "RaceFlag is already on ...; this will install it again" - you already have this version. Continuing just installs it again; your settings are kept.
- "This RaceFlag has a different security key than last time" - normal if the unit was replaced or re-flashed. Answer `Y` to forget the old key and run the update again.
- "The username or password was not accepted" - nothing was changed. Try again and check the details.
- "RaceFlag answered too slowly..." - the unit may not reach the internet. Try again in a minute.
- "The connection to RaceFlag was lost during the update..." - the unit finishes on its own. Wait two minutes, then run the update again.
- "Couldn't connect to RaceFlag over SSH..." - check it's on and on this network, or use its IP address.
- "Could not download the update script..." - the unit couldn't reach the internet, or that release doesn't exist. Nothing was changed.
- "RaceFlag hasn't come back yet" - wait a minute or two, then open RaceFlag's page. If the page doesn't load after 10 minutes, unplug RaceFlag, wait 10 seconds and plug it back in.

Any other message comes from the unit and says what went wrong; nothing on RaceFlag changes unless a message says the update was installed.

## Running it from Terminal

Open Terminal (Applications > Utilities > Terminal), type `bash ` (with a space after it), drag `Update RaceFlag.command` from Finder into the Terminal window, and press Return. This works even if macOS won't open the file by double-clicking.

## Finding RaceFlag

The script looks for `raceflag.local`. If your network doesn't find it, or you have more than one RaceFlag, run the script from Terminal with the unit's IP address (shown in your router's list of devices): type `bash `, drag the file in, then add `--address 192.168.1.50` and press Return.

Other options: `--tag v1.2.3` to install a specific release instead of the latest, `--user name` to skip the username question, `--yes` to skip the confirmation, `--dry-run` to show what would happen without changing anything.

Only the unit's security key is kept on your Mac, in `~/Library/Application Support/RaceFlag/known_hosts`. The password is never saved.
