import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock
from raceflag.wifi_manager import WiFiManager, MAX_HOTSPOT_ATTEMPTS
from raceflag.config import Config


@pytest.fixture
def config():
    return Config(wifi_ssid="MyNet", wifi_password="secret")


@pytest.fixture
def manager(config):
    return WiFiManager(config=config)


def test_is_connected_returns_false_initially(manager):
    assert manager.is_connected() is False


def test_get_ssid_returns_empty_initially(manager):
    assert manager.get_ssid() == ""


@pytest.mark.asyncio
async def test_check_connectivity_returns_true_when_ping_succeeds(manager, mocker):
    mock_proc = MagicMock()
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0
    mocker.patch("raceflag.wifi_manager.asyncio.create_subprocess_exec", return_value=mock_proc)
    result = await manager._check_connectivity()
    assert result is True


@pytest.mark.asyncio
async def test_check_connectivity_returns_false_when_ping_fails(manager, mocker):
    mock_proc = MagicMock()
    mock_proc.wait = AsyncMock(return_value=1)
    mock_proc.returncode = 1
    mocker.patch("raceflag.wifi_manager.asyncio.create_subprocess_exec", return_value=mock_proc)
    result = await manager._check_connectivity()
    assert result is False


@pytest.mark.asyncio
async def test_enable_hotspot_runs_hostapd(manager, mocker):
    mock_proc = MagicMock()
    mock_proc.wait = AsyncMock(return_value=0)
    mock_run = mocker.patch("raceflag.wifi_manager.asyncio.create_subprocess_exec", return_value=mock_proc)
    mocker.patch("raceflag.wifi_manager.Path.write_text")
    await manager.enable_hotspot()
    calls = [str(c) for c in mock_run.call_args_list]
    assert any("hostapd" in c for c in calls)


@pytest.mark.asyncio
async def test_connect_updates_config(manager, config, tmp_path, mocker):
    config_path = tmp_path / "config.json"
    manager._config_path = config_path
    mock_proc = MagicMock()
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.communicate = AsyncMock(return_value=(None, None))
    mock_proc.returncode = 0
    mocker.patch("raceflag.wifi_manager.asyncio.create_subprocess_exec", return_value=mock_proc)
    await manager.connect("NewNet", "newpass")
    assert manager._config.wifi_ssid == "NewNet"
    assert manager._config.wifi_password == "newpass"


@pytest.mark.asyncio
async def test_connect_to_configured_returns_true_on_success(manager, mocker):
    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.communicate = AsyncMock(return_value=(None, None))
    mock_proc.kill = MagicMock()
    mock_proc.wait = AsyncMock(return_value=None)
    mocker.patch("raceflag.wifi_manager.asyncio.create_subprocess_exec", return_value=mock_proc)
    result = await manager._connect_to_configured()
    assert result is True


@pytest.mark.asyncio
async def test_connect_to_configured_returns_false_on_nonzero_exit(manager, mocker):
    mock_proc = MagicMock()
    mock_proc.returncode = 1
    mock_proc.communicate = AsyncMock(return_value=(None, None))
    mock_proc.kill = MagicMock()
    mock_proc.wait = AsyncMock(return_value=None)
    mocker.patch("raceflag.wifi_manager.asyncio.create_subprocess_exec", return_value=mock_proc)
    result = await manager._connect_to_configured()
    assert result is False


@pytest.mark.asyncio
async def test_connect_to_configured_returns_false_on_timeout(manager, mocker):
    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.communicate = AsyncMock(return_value=(None, None))
    mock_proc.kill = MagicMock()
    mock_proc.wait = AsyncMock(return_value=None)
    mocker.patch("raceflag.wifi_manager.asyncio.create_subprocess_exec", return_value=mock_proc)
    mocker.patch("raceflag.wifi_manager.asyncio.wait_for", side_effect=asyncio.TimeoutError)
    result = await manager._connect_to_configured()
    assert result is False
    mock_proc.kill.assert_called_once()
    mock_proc.wait.assert_called()


@pytest.mark.asyncio
async def test_connect_reenables_hotspot_on_failure(manager, mocker):
    mocker.patch.object(manager, "disable_hotspot", new=AsyncMock())
    mocker.patch.object(manager, "enable_hotspot", new=AsyncMock())
    mocker.patch.object(manager, "_connect_to_configured", new=AsyncMock(return_value=False))
    await manager.connect("BadNet", "wrongpass")
    manager.enable_hotspot.assert_called_once()


@pytest.mark.asyncio
async def test_connect_does_not_reenable_hotspot_on_success(manager, mocker):
    mocker.patch.object(manager, "disable_hotspot", new=AsyncMock())
    mocker.patch.object(manager, "enable_hotspot", new=AsyncMock())
    mocker.patch.object(manager, "_connect_to_configured", new=AsyncMock(return_value=True))
    await manager.connect("GoodNet", "rightpass")
    manager.enable_hotspot.assert_not_called()


@pytest.mark.asyncio
async def test_monitor_loop_sets_ever_connected_on_first_ping_success(manager, mocker):
    call_count = 0
    async def mock_check():
        nonlocal call_count
        call_count += 1
        if call_count >= 2:
            manager._running = False
        return True
    mocker.patch.object(manager, "_check_connectivity", side_effect=mock_check)
    mocker.patch("raceflag.wifi_manager.asyncio.sleep", new=AsyncMock())
    manager._running = True
    manager._hotspot_active = False
    await manager._monitor_loop()
    assert manager._ever_connected is True


@pytest.mark.asyncio
async def test_monitor_loop_enables_hotspot_after_2_failures_when_never_connected(manager, mocker):
    fail_calls = 0
    async def mock_check():
        nonlocal fail_calls
        fail_calls += 1
        if fail_calls > 2:
            manager._running = False
        return False
    mocker.patch.object(manager, "_check_connectivity", side_effect=mock_check)
    mocker.patch.object(manager, "enable_hotspot", new=AsyncMock())
    mocker.patch("raceflag.wifi_manager.asyncio.sleep", new=AsyncMock())
    manager._running = True
    manager._hotspot_active = False
    manager._ever_connected = False
    await manager._monitor_loop()
    manager.enable_hotspot.assert_called_once()


@pytest.mark.asyncio
async def test_monitor_loop_enables_hotspot_after_10_failures_when_previously_connected(manager, mocker):
    fail_calls = 0
    async def mock_check():
        nonlocal fail_calls
        fail_calls += 1
        if fail_calls > 10:
            manager._running = False
        return False
    mocker.patch.object(manager, "_check_connectivity", side_effect=mock_check)
    mocker.patch.object(manager, "enable_hotspot", new=AsyncMock())
    mocker.patch("raceflag.wifi_manager.asyncio.sleep", new=AsyncMock())
    manager._running = True
    manager._hotspot_active = False
    manager._ever_connected = True
    await manager._monitor_loop()
    manager.enable_hotspot.assert_called_once()


@pytest.mark.asyncio
async def test_monitor_loop_reenables_hotspot_immediately_on_failed_auto_reconnect(manager, mocker):
    call_count = 0
    async def mock_connect():
        nonlocal call_count
        call_count += 1
        manager._running = False
        return False
    mocker.patch.object(manager, "_connect_to_configured", side_effect=mock_connect)
    mocker.patch.object(manager, "disable_hotspot", new=AsyncMock())
    mocker.patch.object(manager, "enable_hotspot", new=AsyncMock())
    mocker.patch("raceflag.wifi_manager.asyncio.sleep", new=AsyncMock())
    manager._running = True
    manager._hotspot_active = True
    await manager._monitor_loop()
    manager.enable_hotspot.assert_called_once()
    assert manager._hotspot_attempt_count == 1


def _hotspot_loop(manager, mocker, cycles, connects, address=False, stations=b""):
    """Run the hotspot side of the monitor for `cycles` 2-minute rounds. A scan from the
    hotspot would find nothing, as on a Pi; `stations` is what `iw station dump` prints.
    Returns the order of calls and the round each rejoin was tried in."""
    events, tried = [], []
    state = {"cycle": 0}

    async def fake_sleep(seconds):
        events.append(f"sleep {seconds:g}")
        if seconds >= 60:  # the pause between rounds
            state["cycle"] += 1
            manager._hotspot_active = True
            if state["cycle"] >= cycles:
                manager._running = False

    async def connect():
        events.append("connect")
        tried.append(state["cycle"])
        return connects

    async def run(*cmd, **_):
        events.append(" ".join(cmd))
        proc = MagicMock()
        out = stations if cmd[0] == "iw" else b""
        proc.communicate = AsyncMock(return_value=(out, b""))
        return proc

    mocker.patch("raceflag.wifi_manager.asyncio.sleep", side_effect=fake_sleep)
    mocker.patch("raceflag.wifi_manager.asyncio.create_subprocess_exec", side_effect=run)
    # no address on entering a round; `address` is what is there after a rejoin attempt
    mocker.patch.object(manager, "_has_network_address",
                        side_effect=lambda: bool(address and events and events[-1] == "connect"))
    mocker.patch.object(manager, "_connect_to_configured", side_effect=connect)
    mocker.patch.object(manager, "disable_hotspot", new=AsyncMock())
    mocker.patch.object(manager, "enable_hotspot", new=AsyncMock())
    manager._running = True
    manager._hotspot_active = True
    return events, tried


@pytest.mark.asyncio
async def test_failed_rejoins_never_forget_the_saved_network(manager, mocker, tmp_path):
    manager._config_path = tmp_path / "config.json"
    _, tried = _hotspot_loop(manager, mocker, cycles=30, connects=False)
    await manager._monitor_loop()
    assert (manager._config.wifi_ssid, manager._config.wifi_password) == ("MyNet", "secret")
    # three tries 2 minutes apart, then every 10 minutes so setup stays usable
    assert tried == [1, 2, 3, 8, 13, 18, 23, 28]


@pytest.mark.asyncio
async def test_rejoin_waits_for_a_fresh_network_list(manager, mocker):
    events, _ = _hotspot_loop(manager, mocker, cycles=1, connects=True)
    await manager._monitor_loop()
    # setup stays up for a full round first, then NM gets time to see the networks
    start = events.index("sleep 3")
    assert events[0] == "sleep 120"
    assert events[start:start + 4] == ["sleep 3", "nmcli device wifi rescan", "sleep 5", "connect"]
    assert manager._ever_connected is True
    manager.enable_hotspot.assert_not_called()


@pytest.mark.asyncio
async def test_rejoin_counts_if_the_network_came_back_by_itself(manager, mocker):
    _hotspot_loop(manager, mocker, cycles=1, connects=False, address=True)
    await manager._monitor_loop()
    manager.enable_hotspot.assert_not_called()
    assert manager._connected is True


@pytest.mark.asyncio
async def test_monitor_loop_resets_attempt_count_on_successful_reconnect(manager, mocker):
    async def mock_connect():
        manager._running = False
        return True
    mocker.patch.object(manager, "_connect_to_configured", side_effect=mock_connect)
    mocker.patch.object(manager, "disable_hotspot", new=AsyncMock())
    mocker.patch.object(manager, "enable_hotspot", new=AsyncMock())
    mocker.patch("raceflag.wifi_manager.asyncio.sleep", new=AsyncMock())
    manager._running = True
    manager._hotspot_active = True
    manager._hotspot_attempt_count = 2
    await manager._monitor_loop()
    assert manager._hotspot_attempt_count == 0


@pytest.mark.asyncio
async def test_start_enables_hotspot_when_initial_connect_fails(manager, mocker):
    mocker.patch.object(manager, "_connect_to_configured", new=AsyncMock(return_value=False))
    mocker.patch.object(manager, "enable_hotspot", new=AsyncMock())
    mocker.patch.object(manager, "_monitor_loop", new=AsyncMock())
    await manager.start()
    manager.enable_hotspot.assert_called_once()


@pytest.mark.asyncio
async def test_no_rejoin_try_while_someone_is_on_the_setup_network(manager, mocker):
    _, tried = _hotspot_loop(manager, mocker, cycles=6, connects=True,
                             stations=b"Station aa:bb:cc:dd:ee:ff (on wlan0)\n")
    await manager._monitor_loop()
    assert tried == []
    manager.disable_hotspot.assert_not_called()


@pytest.mark.asyncio
async def test_no_rejoin_try_without_a_saved_network(manager, mocker):
    manager._config.wifi_ssid = ""
    _, tried = _hotspot_loop(manager, mocker, cycles=4, connects=True)
    await manager._monitor_loop()
    assert tried == []
    manager.disable_hotspot.assert_not_called()


@pytest.mark.asyncio
async def test_failed_try_refreshes_the_setup_page_network_list(manager, mocker):
    _hotspot_loop(manager, mocker, cycles=2, connects=False)
    mocker.patch.object(manager, "scan", new=AsyncMock(return_value=["MyNet", "Other"]))
    await manager._monitor_loop()
    assert manager._scan_cache == ["MyNet", "Other"]


# ── Wi-Fi power saving (feature 007) ────────────────────────────────────────

def _one_monitor_pass(manager, mocker, connected):
    mocker.patch.object(manager, "_check_connectivity", AsyncMock(return_value=connected))

    async def stop_after_first_sleep(_seconds):
        manager._running = False

    mocker.patch("raceflag.wifi_manager.asyncio.sleep", side_effect=stop_after_first_sleep)
    manager._running = True


@pytest.mark.asyncio
async def test_power_saving_is_turned_off_while_connected(manager, mocker):
    proc = MagicMock()
    proc.wait = AsyncMock(return_value=0)
    run = mocker.patch("raceflag.wifi_manager.asyncio.create_subprocess_exec", return_value=proc)
    _one_monitor_pass(manager, mocker, connected=True)
    await manager._monitor_loop()
    assert run.call_args.args == ("iw", "wlan0", "set", "power_save", "off")


@pytest.mark.asyncio
async def test_power_saving_is_left_alone_without_a_connection(manager, mocker):
    off = mocker.patch.object(manager, "_power_save_off", AsyncMock())
    _one_monitor_pass(manager, mocker, connected=False)
    await manager._monitor_loop()
    off.assert_not_called()


@pytest.mark.asyncio
async def test_power_saving_is_left_alone_in_setup_mode(manager, mocker):
    off = mocker.patch.object(manager, "_power_save_off", AsyncMock())
    mocker.patch.object(manager, "_has_network_address", AsyncMock(return_value=False))
    mocker.patch.object(manager, "_retry_saved_network", AsyncMock())
    manager._hotspot_active = True

    async def stop_after_first_sleep(_seconds):
        manager._running = False

    mocker.patch("raceflag.wifi_manager.asyncio.sleep", side_effect=stop_after_first_sleep)
    manager._running = True
    await manager._monitor_loop()
    off.assert_not_called()


@pytest.mark.asyncio
async def test_a_missing_iw_is_ignored(manager, mocker):
    mocker.patch("raceflag.wifi_manager.asyncio.create_subprocess_exec", side_effect=FileNotFoundError)
    await manager._power_save_off()


@pytest.mark.asyncio
async def test_a_hung_iw_is_killed(manager, mocker):
    mocker.patch("raceflag.wifi_manager.POWER_SAVE_TIMEOUT", 0.01)
    proc = MagicMock()
    killed = asyncio.Event()
    proc.kill = MagicMock(side_effect=killed.set)

    async def wait():
        await killed.wait()

    proc.wait = wait
    mocker.patch("raceflag.wifi_manager.asyncio.create_subprocess_exec", return_value=proc)
    await asyncio.wait_for(manager._power_save_off(), timeout=2)
    proc.kill.assert_called_once_with()
