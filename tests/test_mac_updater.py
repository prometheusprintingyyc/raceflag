"""Tests for tools/Update RaceFlag.command (macOS bash 3.2 script), run through bash with a fake
ssh (on Windows that's Git Bash, never WSL's System32 bash)."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "Update RaceFlag.command"
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(
    BASH is None or shutil.which("curl") is None
    or (sys.platform == "win32" and "system32" in BASH.lower()),
    reason="needs bash and curl (Git Bash on Windows)")

DONE_LINES = ["STEP check", "STEP download", "STEP verify", "STEP packages", "STEP install",
              "STEP version", "STEP restart", "DONE", "Connection to x closed by remote host."]


def sh(command, extra_env=None, timeout=60):
    env = dict(os.environ, RACEFLAG_UPDATER_NO_MAIN="1", SCRIPT_PATH=SCRIPT.as_posix())
    env.update(extra_env or {})
    return subprocess.run([BASH, "-c", f'. "$SCRIPT_PATH"; {command}'],
                          capture_output=True, text=True, env=env, timeout=timeout)


def result_of(lines, tmp_path):
    out = tmp_path / "out.txt"
    out.write_text("".join(l + "\n" for l in lines), newline="\n")
    r = sh(f'read_remote_result "{out.as_posix()}"; echo "rc=$?"')
    return r.stdout.strip()


class _Handler(BaseHTTPRequestHandler):
    version_reported = "0.2.34"
    delay = 0

    def do_GET(self):
        if self.path == "/api/update/check":
            if self.delay:
                time.sleep(self.delay)
            body = json.dumps({"current": self.version_reported, "latest": "v0.2.35",
                               "update_available": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a):
        pass


def start_server(version="0.2.34", port=0, delay=0):
    handler = type("H", (_Handler,), {"version_reported": version, "delay": delay})
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def stop(srv):
    srv.shutdown()
    srv.server_close()


def free_port():
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    srv.server_close()
    return port


def test_script_is_ascii_lf_and_parses():
    data = SCRIPT.read_bytes()
    data.decode("ascii")
    assert b"\r" not in data
    assert data.startswith(b"#!/bin/bash\n")
    r = subprocess.run([BASH, "-n", SCRIPT.as_posix()], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_script_is_executable_in_git():
    r = subprocess.run(["git", "ls-files", "-s", "tools/Update RaceFlag.command"],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.stdout.startswith("100755"), r.stdout


def test_remote_command_matches_the_windows_tool():
    r = sh("remote_command v9.9.9 a/b")
    assert r.stdout == ("curl -fsSL --connect-timeout 20 --max-time 120 "
                        "https://raw.githubusercontent.com/a/b/v9.9.9/tools/"
                        "raceflag-remote-update.sh | sudo bash -s -- v9.9.9 a/b")


def test_ssh_arguments():
    r = sh("build_ssh_args bob raceflag.local '/Users/b/Library/Application Support/RaceFlag/known_hosts' 'echo hi';"
           " printf '%s\\n' \"${SSH_ARGS[@]}\"")
    args = r.stdout.splitlines()
    assert "StrictHostKeyChecking=accept-new" in args
    assert 'UserKnownHostsFile="/Users/b/Library/Application Support/RaceFlag/known_hosts"' in args
    assert "bob@raceflag.local" in args
    assert "ServerAliveInterval=15" in args and "ServerAliveCountMax=4" in args
    assert args[-1] == "echo hi"


@pytest.mark.skipif(not shutil.which("ssh"), reason="needs ssh")
@pytest.mark.parametrize("path", [
    "/Users/jo smith/Library/Application Support/RaceFlag/known_hosts",
    "/Users/o'brien/a  b/known_hosts",
    '/Users/x/we"ird\\dir/100%/known_hosts',
])
def test_known_hosts_option_is_one_file_to_ssh(path):
    r = sh('o=$(known_hosts_option "$KH"); ssh -G -o "$o" x', extra_env={"KH": path})
    entries = [l for l in r.stdout.splitlines() if l.lower().startswith("userknownhostsfile ")]
    assert len(entries) == 1, r.stdout + r.stderr
    assert entries[0].split(" ", 1)[1] == path


def test_done_marker_counts_as_success(tmp_path):
    assert result_of(DONE_LINES, tmp_path) == "rc=0"


def test_error_line_is_reported(tmp_path):
    got = result_of(["STEP check", "ERROR  Not enough free space.  "], tmp_path)
    assert got == "Not enough free space.\nrc=1"


def test_lost_connection_after_steps_is_explained(tmp_path):
    got = result_of(["STEP check", "STEP download", "client_loop: send disconnect: Broken pipe"], tmp_path)
    assert got.startswith("The connection to RaceFlag was lost during the update.")


@pytest.mark.parametrize("text", [
    "ssh: connect to host raceflag.local port 22: Connection refused",
    "ssh: connect to host 10.0.0.9 port 22: Operation timed out",
    "ssh: Could not resolve hostname raceflag.local: nodename nor servname provided, or not known",
])
def test_ssh_connection_failure_is_explained(tmp_path, text):
    assert result_of([text], tmp_path).startswith("Couldn't connect to RaceFlag over SSH.")


def test_unit_curl_failure_is_a_download_problem(tmp_path):
    got = result_of(["curl: (6) Could not resolve host: raw.githubusercontent.com"], tmp_path)
    assert got.startswith("Could not download the update script.")


def test_host_key_change_is_detected(tmp_path):
    out = tmp_path / "out.txt"
    out.write_text("@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @\n", newline="\n")
    assert sh(f'host_key_changed "{out.as_posix()}"').returncode == 0
    out.write_text("DONE\n", newline="\n")
    assert sh(f'host_key_changed "{out.as_posix()}"').returncode == 1


def test_unit_version_and_unreachable():
    srv = start_server("0.2.34")
    try:
        port = srv.server_address[1]
        r = sh(f'unit_version 127.0.0.1 {port}; echo "$?|$UNIT_VERSION|$UNIT_REASON"')
        assert r.stdout.strip() == "0|0.2.34|"
    finally:
        stop(srv)
    r = sh(f'unit_version 127.0.0.1 {free_port()} 5; echo "$?|$UNIT_VERSION|$UNIT_REASON"')
    assert r.stdout.strip() == "1||unreachable"


def test_slow_unit_is_a_timeout():
    srv = start_server("0.2.34", delay=4)
    try:
        r = sh(f'unit_version 127.0.0.1 {srv.server_address[1]} 1; echo "$?|$UNIT_REASON"')
        assert r.stdout.strip() == "1|timeout"
    finally:
        stop(srv)


def test_wait_for_restart_needs_the_unit_to_go_away():
    srv = start_server("0.2.35")
    try:
        r = sh(f"wait_for_restart 127.0.0.1 {srv.server_address[1]} 0.2.35 3 1")
        assert r.returncode == 1
    finally:
        stop(srv)

    port = free_port()
    holder = {}

    def later():
        time.sleep(2.5)
        holder["srv"] = start_server("0.2.35", port)

    t = threading.Thread(target=later)
    t.start()
    try:
        r = sh(f"wait_for_restart 127.0.0.1 {port} 0.2.35 20 1", timeout=90)
        assert r.returncode == 0
    finally:
        t.join()
        if "srv" in holder:
            stop(holder["srv"])


# --- the whole script, with a fake ssh ---

FAKE_SSH = r'''#!/bin/bash
printf '%s\n' "$@" >> "$SSH_LOG"
cat "$SSH_OUTPUT"
'''


def run_main(tmp_path, args, ssh_output, stdin="", timeout=120):
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    (fake / "ssh").write_text(FAKE_SSH, newline="\n")
    (fake / "ssh-keygen").write_text('#!/bin/bash\necho "$@" >> "$KEYGEN_LOG"\n', newline="\n")
    out = tmp_path / "ssh_output.txt"
    out.write_text("".join(l + "\r\n" for l in ssh_output), newline="")
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = dict(os.environ, HOME=str(home), SSH_LOG=(tmp_path / "ssh.log").as_posix(),
               KEYGEN_LOG=(tmp_path / "keygen.log").as_posix(), SSH_OUTPUT=out.as_posix(),
               FAKE_BIN=fake.as_posix(), SCRIPT_PATH=SCRIPT.as_posix())
    env.pop("RACEFLAG_UPDATER_NO_MAIN", None)
    quoted = " ".join("'" + a + "'" for a in args)
    return subprocess.run([BASH, "-c", 'bin=$(cygpath -u "$FAKE_BIN" 2>/dev/null || echo "$FAKE_BIN"); '
                           f'PATH="$bin:$PATH" bash "$SCRIPT_PATH" {quoted}'],
                          input=stdin, capture_output=True, text=True, env=env, timeout=timeout)


def test_dry_run_changes_nothing(tmp_path):
    srv = start_server("9.9.9")
    try:
        r = run_main(tmp_path, ["--address", "127.0.0.1", "--port", str(srv.server_address[1]),
                                "--tag", "v9.9.9", "--user", "u", "--yes", "--dry-run"], [])
    finally:
        stop(srv)
    out = r.stdout
    assert r.returncode == 0, out + r.stderr
    assert "Looking for RaceFlag at 127.0.0.1..." in out
    assert "RaceFlag is already on v9.9.9; this will install it again." in out
    assert "Install v9.9.9 on RaceFlag v9.9.9 at 127.0.0.1? Its settings are kept. (Y/N) Y" in out
    assert "u@127.0.0.1" in out and "raceflag-remote-update.sh" in out
    assert "Dry run: nothing was changed." in out
    assert not (tmp_path / "ssh.log").exists()
    assert not (tmp_path / "home" / "Library").exists()


def test_capital_v_tag_is_refused(tmp_path):
    r = run_main(tmp_path, ["--tag", "V1.2.3"], [])
    assert r.returncode == 1
    assert "That isn't a RaceFlag release number (expected vX.Y.Z)." in r.stdout


def test_unreachable_unit_is_explained(tmp_path):
    r = run_main(tmp_path, ["--address", "127.0.0.1", "--port", str(free_port()), "--tag", "v1.2.3"], [])
    assert r.returncode == 1
    assert "Can't reach RaceFlag at 127.0.0.1." in r.stdout


def test_answering_no_changes_nothing(tmp_path):
    srv = start_server("0.2.34")
    try:
        r = run_main(tmp_path, ["--address", "127.0.0.1", "--port", str(srv.server_address[1]),
                                "--tag", "v0.2.35"], [], stdin="pat\nn\n")
    finally:
        stop(srv)
    assert r.returncode == 1
    assert "Nothing was changed." in r.stdout
    assert not (tmp_path / "ssh.log").exists()


def test_full_update_waits_for_the_new_version(tmp_path):
    port = free_port()
    holder = {"srv": start_server("0.2.34", port)}

    def restart():
        log = tmp_path / "ssh.log"
        deadline = time.time() + 60
        while not log.exists() and time.time() < deadline:
            time.sleep(0.2)
        stop(holder["srv"])
        time.sleep(7)
        holder["srv"] = start_server("0.2.35", port)

    t = threading.Thread(target=restart)
    t.start()
    try:
        r = run_main(tmp_path, ["--address", "127.0.0.1", "--port", str(port), "--tag", "v0.2.35",
                                "--wait-minutes", "1"], DONE_LINES, stdin="pat\ny\n")
    finally:
        t.join()
        stop(holder["srv"])
    out = r.stdout
    assert r.returncode == 0, out + r.stderr
    # read -p prompts only show on a terminal, so the questions aren't in the output here.
    assert "Downloading the update..." in out and "Restarting RaceFlag..." in out
    assert "RaceFlag updated to v0.2.35. You can close this window." in out
    ssh_args = (tmp_path / "ssh.log").read_text().splitlines()
    assert "pat@127.0.0.1" in ssh_args
    assert any("Application Support/RaceFlag/known_hosts" in a for a in ssh_args)
    assert ssh_args[-1].endswith("| sudo bash -s -- v0.2.35 prometheusprintingyyc/raceflag")
    assert (tmp_path / "home" / "Library" / "Application Support" / "RaceFlag").is_dir()


def test_wrong_password_is_explained(tmp_path):
    srv = start_server("0.2.34")
    try:
        r = run_main(tmp_path, ["--address", "127.0.0.1", "--port", str(srv.server_address[1]),
                                "--tag", "v0.2.35", "--user", "pat", "--yes"],
                     ["pat@127.0.0.1: Permission denied (publickey,password)."])
    finally:
        stop(srv)
    assert r.returncode == 1
    assert "The username or password was not accepted. Nothing was changed." in r.stdout


def test_unit_error_shows_its_log(tmp_path):
    srv = start_server("0.2.34")
    try:
        r = run_main(tmp_path, ["--address", "127.0.0.1", "--port", str(srv.server_address[1]),
                                "--tag", "v0.2.35", "--user", "pat", "--yes"],
                     ["STEP check", "STEP install", "LOG pip failed", "ERROR The install failed; nothing was changed."])
    finally:
        stop(srv)
    assert r.returncode == 1
    assert "  pip failed" in r.stdout
    assert "The install failed; nothing was changed." in r.stdout


def test_changed_host_key_is_forgotten_and_retried(tmp_path):
    srv = start_server("0.2.34")
    try:
        r = run_main(tmp_path, ["--address", "127.0.0.1", "--port", str(srv.server_address[1]),
                                "--tag", "v0.2.35", "--user", "pat", "--yes"],
                     ["@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @",
                      "Host key verification failed."],
                     stdin="y\nn\n")
    finally:
        stop(srv)
    assert "This RaceFlag has a different security key than last time." in r.stdout
    assert r.returncode == 1 and "Nothing was changed." in r.stdout
    keygen = (tmp_path / "keygen.log").read_text()
    assert keygen.startswith("-R 127.0.0.1 -f ")
    assert "Application Support/RaceFlag/known_hosts" in keygen
