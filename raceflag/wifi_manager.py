from __future__ import annotations
import asyncio
import logging
from pathlib import Path

from raceflag.config import Config, save as save_config

logger = logging.getLogger(__name__)

HOTSPOT_SSID = "RaceFlag-Setup"
HOTSPOT_IP = "192.168.4.1"

HOSTAPD_CONF = "/etc/hostapd/hostapd.conf"
DNSMASQ_CONF = "/etc/dnsmasq.d/raceflag.conf"

HOSTAPD_CONF_CONTENT = f"""interface=wlan0
driver=nl80211
ssid={HOTSPOT_SSID}
hw_mode=g
channel=7
wmm_enabled=0
macaddr_acl=0
auth_algs=1
ignore_broadcast_ssid=0
"""

DNSMASQ_CONF_CONTENT = f"""interface=wlan0
dhcp-range=192.168.4.2,192.168.4.20,255.255.255.0,24h
address=/#/{HOTSPOT_IP}
"""

CONNECT_TIMEOUT = 30
CONNECT_FAIL_THRESHOLD = 2
RECONNECT_FAIL_THRESHOLD = 10
MAX_HOTSPOT_ATTEMPTS = 3  # quick rejoin tries before slowing down
SLOW_RETRY_ROUNDS = 5     # then one try per this many 2-minute rounds
POWER_SAVE_TIMEOUT = 5


class WiFiManager:
    def __init__(self, config: Config, config_path: Path | None = None, on_hotspot_change=None):
        self._config = config
        self._config_path = config_path
        self._on_hotspot_change = on_hotspot_change
        self._connected = False
        self._current_ssid = ""
        self._hotspot_active = False
        self._running = False
        self._task: asyncio.Task | None = None
        self._ever_connected = False
        self._hotspot_attempt_count = 0
        self._rounds_since_attempt = 0
        self._scan_cache: list[str] = []

    def is_connected(self) -> bool:
        return self._connected

    def get_ssid(self) -> str:
        return self._current_ssid

    def is_hotspot_active(self) -> bool:
        return self._hotspot_active

    async def _sync_nm_wifi_to_config(self) -> bool:
        """Read the active wlan0 WiFi profile from NM and save SSID+password to config.json.

        Returns True if credentials were found and saved. This makes config self-healing:
        after one restart the normal configured-SSID path takes over without needing
        any detection logic.
        """
        try:
            # Step 1: get the active connection profile name for wlan0
            proc = await asyncio.create_subprocess_exec(
                "nmcli", "-g", "GENERAL.CONNECTION", "device", "show", "wlan0",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            profile = stdout.decode().strip()
            if not profile or profile == "--":
                return False

            # Step 2: get the actual SSID from that profile
            proc = await asyncio.create_subprocess_exec(
                "nmcli", "-g", "802-11-wireless.ssid", "connection", "show", profile,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            ssid = stdout.decode().strip()
            if not ssid:
                return False

            # Step 3: get the password (may be empty for open networks)
            proc = await asyncio.create_subprocess_exec(
                "nmcli", "-g", "802-11-wireless-security.psk", "connection", "show", profile,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            password = stdout.decode().strip()

            self._config.wifi_ssid = ssid
            self._config.wifi_password = password
            self._current_ssid = ssid
            if self._config_path:
                save_config(self._config, self._config_path)
            logger.info("Synced WiFi credentials from NM profile %r: ssid=%r", profile, ssid)
            return True
        except Exception as e:
            logger.warning("Failed to sync NM credentials to config: %s", e)
            return False

    async def _has_network_address(self) -> bool:
        """Return True if any interface has a routable non-hotspot IP."""
        try:
            proc = await asyncio.create_subprocess_exec(
                "ip", "-4", "addr",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            for line in stdout.decode().splitlines():
                line = line.strip()
                if not line.startswith("inet "):
                    continue
                ip = line.split()[1].split("/")[0]
                if (not ip.startswith("127.")
                        and not ip.startswith("169.254.")
                        and ip != HOTSPOT_IP):
                    return True
        except Exception:
            pass
        return False

    async def start(self) -> None:
        logger.info("WiFiManager starting (configured_ssid=%r)", self._config.wifi_ssid or "")
        self._running = True

        # Ensure NM is managing wlan0 — a previous unclean shutdown may have left
        # it unmanaged if the hotspot was active when power was lost.
        try:
            proc = await asyncio.create_subprocess_exec(
                "nmcli", "-g", "GENERAL.NM-MANAGED", "device", "show", "wlan0",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            if stdout.decode().strip().lower() != "yes":
                logger.info("wlan0 was unmanaged — restoring NM control and waiting 5s for reconnect")
                proc = await asyncio.create_subprocess_exec(
                    "nmcli", "device", "set", "wlan0", "managed", "yes",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await proc.communicate()
                await asyncio.sleep(5)
        except Exception:
            pass

        # Always ask NM what wlan0 is currently connected to before making any
        # hotspot decision — this handles both "config is empty but NM has creds"
        # AND "config has SSID but device is already connected" (nmcli connect
        # returns an error when the interface is already on that network).
        if await self._sync_nm_wifi_to_config():
            self._connected = True
            self._ever_connected = True
            logger.info("Already connected via NM to %r — skipping hotspot", self._config.wifi_ssid)
        elif await self._has_network_address():
            # Device has a routable IP but NM profile query didn't return a clean result
            # (e.g. nmcli returned "--", or NM isn't managing wlan0 directly).
            # We're connected — sync credentials if possible and skip the hotspot.
            self._connected = True
            self._ever_connected = True
            logger.info("Routable IP present but NM profile unreadable — skipping hotspot")
            await self._sync_nm_wifi_to_config()
        elif self._config.wifi_ssid:
            # NM not currently connected but we have credentials — try to connect.
            success = await self._connect_to_configured()
            if not success:
                live = await self.scan()
                if live:
                    self._scan_cache = live
                    logger.info("Cached %d networks before hotspot fallback", len(live))
                await self.enable_hotspot()
        else:
            live = await self.scan()
            if live:
                self._scan_cache = live
                logger.info("Cached %d networks before hotspot start", len(live))
            await self.enable_hotspot()

        self._task = asyncio.create_task(self._monitor_loop())

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
        if self._hotspot_active:
            await self.disable_hotspot()

    async def _monitor_loop(self) -> None:
        fail_count = 0
        while self._running:
            if self._hotspot_active:
                await asyncio.sleep(120)  # setup stays up at least this long between tries
                if not self._hotspot_active:
                    continue  # a new setup took over meanwhile
                if await self._has_network_address():
                    # A routable IP is present — NM reconnected independently of RaceFlag
                    # (happens when config has stale credentials but NM already has the
                    # right profile, or when the device is on Ethernet).
                    logger.info("Network address appeared while in hotspot — disabling hotspot")
                    await self.disable_hotspot()
                    self._connected = True
                    self._ever_connected = True
                    await self._sync_nm_wifi_to_config()
                elif self._config.wifi_ssid:
                    await self._retry_saved_network()
            else:
                ok = await self._check_connectivity()
                if ok:
                    fail_count = 0
                    self._connected = True
                    self._ever_connected = True
                    await self._power_save_off()
                else:
                    fail_count += 1
                    self._connected = False
                    threshold = RECONNECT_FAIL_THRESHOLD if self._ever_connected else CONNECT_FAIL_THRESHOLD
                    if fail_count >= threshold:
                        logger.warning("WiFi unreachable — starting hotspot")
                        live = await self.scan()
                        if live:
                            self._scan_cache = live
                            logger.info("Cached %d networks before hotspot fallback", len(live))
                        await self.enable_hotspot()
                        fail_count = 0
                await asyncio.sleep(30)

    async def _check_connectivity(self) -> bool:
        """Return True if a routable non-hotspot IP is present on any interface.

        Uses IP address detection instead of ICMP ping so corporate firewalls
        that block outbound ping don't cause false connectivity failures.
        """
        return await self._has_network_address()

    async def _power_save_off(self) -> None:
        """Wi-Fi power saving stalls the page and the live feed for seconds at a time.
        Repeated while connected because a reconnect can turn it back on. Nothing is
        saved to the system, and a failure leaves the unit as it was."""
        try:
            proc = await asyncio.create_subprocess_exec(
                "iw", "wlan0", "set", "power_save", "off",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(proc.wait(), timeout=POWER_SAVE_TIMEOUT)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        except Exception as e:
            logger.debug("Could not turn Wi-Fi power saving off: %s", e)

    async def _retry_saved_network(self) -> None:
        """Leave setup mode briefly and try the saved network. The Pi can't scan while it
        is broadcasting, so it can't look first; it has to try."""
        self._rounds_since_attempt += 1
        # After a few failures try less often. The saved network is never forgotten.
        if (self._hotspot_attempt_count >= MAX_HOTSPOT_ATTEMPTS
                and self._rounds_since_attempt < SLOW_RETRY_ROUNDS):
            return
        if await self._setup_in_use():
            return  # don't cut off someone who is setting the unit up
        self._rounds_since_attempt = 0
        await self.disable_hotspot()
        if await self._rejoin():
            self._hotspot_attempt_count = 0
            self._connected = True
            self._ever_connected = True
            return
        self._hotspot_attempt_count += 1
        # The list cached for the setup page may predate the router coming back.
        live = await self.scan()
        if live:
            self._scan_cache = live
        await self.enable_hotspot()

    async def _setup_in_use(self) -> bool:
        """Is any phone or computer connected to the setup hotspot?"""
        try:
            proc = await asyncio.create_subprocess_exec(
                "iw", "dev", "wlan0", "station", "dump",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            return b"Station " in stdout
        except Exception:
            return False

    async def _rejoin(self) -> bool:
        """Connect to the saved network just after the hotspot has let go of wlan0."""
        # NM needs a moment and a fresh scan first: without them nmcli fails at once
        # with "network not found".
        await asyncio.sleep(3)
        try:
            proc = await asyncio.create_subprocess_exec(
                "nmcli", "device", "wifi", "rescan",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.communicate()
            await asyncio.sleep(5)
        except Exception:
            pass
        # NM may have reconnected on its own meanwhile, in which case nmcli reports an error.
        return await self._connect_to_configured() or await self._has_network_address()

    async def _connect_to_configured(self) -> bool:
        ssid = self._config.wifi_ssid
        password = self._config.wifi_password
        if not ssid:
            return False
        try:
            proc = await asyncio.create_subprocess_exec(
                "nmcli", "device", "wifi", "connect", ssid, "password", password,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                await asyncio.wait_for(proc.communicate(), timeout=CONNECT_TIMEOUT)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                logger.warning("WiFi connect timed out after %ds", CONNECT_TIMEOUT)
                return False
            self._connected = proc.returncode == 0
            self._current_ssid = ssid if self._connected else ""
            return self._connected
        except Exception as e:
            logger.error("WiFi connect failed: %s", e)
            return False

    async def enable_hotspot(self) -> None:
        self._hotspot_active = True
        self._connected = False
        self._current_ssid = ""
        if self._on_hotspot_change:
            self._on_hotspot_change(True)
        try:
            Path(HOSTAPD_CONF).write_text(HOSTAPD_CONF_CONTENT)
            Path(DNSMASQ_CONF).write_text(DNSMASQ_CONF_CONTENT)
            for cmd in [
                # Stop NM managing wlan0 so it doesn't kill hostapd after it starts
                ["nmcli", "device", "set", "wlan0", "managed", "no"],
                # Flush any lingering IPs (e.g. prior WiFi connection) so the monitor
                # loop's _has_network_address() check doesn't see a stale routable IP
                # and falsely conclude the Pi reconnected, which would disable the hotspot
                ["ip", "addr", "flush", "dev", "wlan0"],
                ["ip", "addr", "add", f"{HOTSPOT_IP}/24", "dev", "wlan0"],
                ["systemctl", "restart", "hostapd"],
                ["systemctl", "restart", "dnsmasq"],
            ]:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await proc.wait()
        except Exception as e:
            logger.error("Failed to enable hotspot: %s", e)

    async def disable_hotspot(self) -> None:
        self._hotspot_active = False
        if self._on_hotspot_change:
            self._on_hotspot_change(False)
        try:
            for cmd in [
                ["systemctl", "stop", "hostapd"],
                ["systemctl", "stop", "dnsmasq"],
                ["ip", "addr", "del", f"{HOTSPOT_IP}/24", "dev", "wlan0"],
                # Hand wlan0 back to NM so it can connect to WiFi
                ["nmcli", "device", "set", "wlan0", "managed", "yes"],
            ]:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await proc.wait()
        except Exception as e:
            logger.error("Failed to disable hotspot: %s", e)

    async def scan(self) -> list[str]:
        try:
            proc = await asyncio.create_subprocess_exec(
                "nmcli", "-t", "-f", "SSID", "device", "wifi", "list",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            results = [s.strip() for s in stdout.decode().splitlines() if s.strip()]
            if results:
                return results
        except Exception:
            pass
        # NM returns empty when wlan0 is managed no (hotspot active) — fall back
        # to the snapshot taken before the interface was handed to hostapd.
        if self._hotspot_active and self._scan_cache:
            logger.debug("Returning cached scan results (%d networks)", len(self._scan_cache))
            return self._scan_cache
        return []

    async def reset(self) -> None:
        """Clear saved WiFi credentials, delete the NM connection profile, and enable the setup hotspot."""
        # Read the active NM profile name before changing anything — NM's profile
        # name is not always the same as the SSID so we query it directly.
        active_profile = ""
        try:
            proc = await asyncio.create_subprocess_exec(
                "nmcli", "-g", "GENERAL.CONNECTION", "device", "show", "wlan0",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            profile = stdout.decode().strip()
            if profile and profile != "--":
                active_profile = profile
        except Exception:
            pass

        # Clear RaceFlag's copy of the credentials
        self._config.wifi_ssid = ""
        self._config.wifi_password = ""
        self._hotspot_attempt_count = 0
        if self._config_path:
            save_config(self._config, self._config_path)

        # Disable autoconnect on the active NM profile rather than deleting it.
        # Deleting before enable_hotspot() flushes NM's scan cache (scan returns
        # empty on the setup page). Deleting after causes NM to reassert managed yes
        # in response to the deletion, killing hostapd. Disabling autoconnect avoids
        # both problems: NM won't reconnect automatically, the scan cache stays intact,
        # and NM has no reason to interfere with the interface.
        if active_profile:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "nmcli", "connection", "modify", active_profile,
                    "connection.autoconnect", "no",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await proc.communicate()
                logger.info("Disabled autoconnect on NM profile %r", active_profile)
            except Exception as e:
                logger.warning("Could not disable autoconnect on NM profile %r: %s", active_profile, e)

        # Snapshot available networks while NM still manages wlan0. managed no
        # clears NM's scan cache so nmcli device wifi list returns empty after
        # the hotspot starts. We keep our own copy and serve it as a fallback
        # in scan() when the live query returns nothing.
        live = await self.scan()
        if live:
            self._scan_cache = live
            logger.info("Cached %d networks before hotspot takeover", len(live))
        else:
            # Cache stale — trigger a rescan and try once more
            try:
                proc = await asyncio.create_subprocess_exec(
                    "nmcli", "device", "wifi", "rescan",
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await proc.communicate()
                await asyncio.sleep(3)
            except Exception:
                pass
            live = await self.scan()
            if live:
                self._scan_cache = live
                logger.info("Cached %d networks after rescan", len(live))

        logger.info("WiFi credentials cleared by hardware reset button")
        await self.enable_hotspot()

    async def connect(self, ssid: str, password: str) -> None:
        self._config.wifi_ssid = ssid
        self._config.wifi_password = password
        if self._config_path:
            save_config(self._config, self._config_path)
        self._hotspot_attempt_count = 0
        await self.disable_hotspot()
        if not await self._rejoin():
            await self.enable_hotspot()
