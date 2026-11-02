#!/bin/bash
# Updates a RaceFlag unit over SSH from a Mac, for units whose own update button can't work
# (SD card protection on). Double-click this file in Finder to run it in Terminal.
# Works with macOS's own bash 3.2, ssh and curl. Keep this file ASCII.
# Options: --address HOST --port N --tag vX.Y.Z --repo owner/name --user NAME --yes --dry-run
#          --wait-minutes N

ADDRESS='raceflag.local'
PORT=8080
TAG=''
REPO='prometheusprintingyyc/raceflag'
USER_NAME=''
YES=0
DRY_RUN=0
WAIT_MINUTES=15

remote_command() {
    # $1 tag, $2 repo
    printf '%s' "curl -fsSL --connect-timeout 20 --max-time 120 https://raw.githubusercontent.com/$2/$1/tools/raceflag-remote-update.sh | sudo bash -s -- $1 $2"
}

known_hosts_option() {
    # The -o value for ssh. ssh splits it at whitespace, so the path is double-quoted with
    # backslashes and double quotes escaped; % is doubled because ssh expands %-tokens in it.
    local p="$1"
    p="${p//%/%%}"
    p="${p//\\/\\\\}"
    p="${p//\"/\\\"}"
    printf '%s' "UserKnownHostsFile=\"$p\""
}

build_ssh_args() {
    # $1 user, $2 address, $3 known_hosts path (may be empty), $4 command. Fills SSH_ARGS.
    SSH_ARGS=(-o StrictHostKeyChecking=accept-new)
    if [ -n "$3" ]; then SSH_ARGS+=(-o "$(known_hosts_option "$3")"); fi
    SSH_ARGS+=(-o ConnectTimeout=15 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 "$1@$2" "$4")
}

read_remote_result() {
    # $1 file with the ssh output. Prints the error sentence and returns 1, or returns 0.
    if grep -qx 'DONE' "$1"; then return 0; fi
    local err
    err=$(grep -m1 '^ERROR ' "$1")
    if [ -n "$err" ]; then
        err="${err#ERROR }"
        printf '%s\n' "$err" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//'
        return 1
    fi
    if grep -q '^STEP ' "$1"; then
        echo 'The connection to RaceFlag was lost during the update. Wait two minutes, then run this again.'
        return 1
    fi
    if grep -Eq '^ssh: connect to host .*: (Connection refused|Connection timed out|Operation timed out|No route to host|Network is unreachable)|^ssh: Could not resolve hostname' "$1"; then
        echo "Couldn't connect to RaceFlag over SSH. Check it's on and on this network. Nothing was changed."
        return 1
    fi
    echo "Could not download the update script. Check the unit's internet connection and the release number."
    return 1
}

host_key_changed() {
    grep -q 'REMOTE HOST IDENTIFICATION HAS CHANGED' "$1"
}

unit_version() {
    # $1 address, $2 port, $3 timeout (default 25). Sets UNIT_VERSION, or leaves it empty and
    # sets UNIT_REASON to 'timeout' (it was slow) or 'unreachable' (refused, unresolvable, odd answer).
    UNIT_VERSION=''
    UNIT_REASON=''
    local body rc
    body=$(curl -fsS --max-time "${3:-25}" "http://$1:$2/api/update/check" 2>/dev/null)
    rc=$?
    if [ "$rc" -eq 28 ]; then UNIT_REASON='timeout'; return 1; fi
    if [ "$rc" -ne 0 ]; then UNIT_REASON='unreachable'; return 1; fi
    UNIT_VERSION=$(printf '%s' "$body" | tr -d '\r\n' | sed -n 's/.*"current"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
    if [ -z "$UNIT_VERSION" ]; then UNIT_REASON='unreachable'; return 1; fi
    return 0
}

wait_for_restart() {
    # $1 address, $2 port, $3 version, $4 seconds to wait, $5 poll seconds (default 5).
    # Succeeds once the unit has gone away and come back reporting the version.
    local deadline=$(( $(date +%s) + $4 ))
    local seen_gone=0
    while true; do
        if unit_version "$1" "$2" 15; then
            if [ "$seen_gone" -eq 1 ] && [ "$UNIT_VERSION" = "$3" ]; then return 0; fi
        else
            seen_gone=1
        fi
        if [ "$(date +%s)" -ge "$deadline" ]; then return 1; fi
        sleep "${5:-5}"
    done
}

step_text() {
    case "$1" in
        check)    echo 'Checking the unit...' ;;
        download) echo 'Downloading the update...' ;;
        verify)   echo 'Checking the download...' ;;
        packages) echo 'Getting the packages it needs...' ;;
        install)  echo 'Installing...' ;;
        version)  echo 'Saving the version number...' ;;
        restart)  echo 'Restarting RaceFlag...' ;;
    esac
}

format_ssh_command_line() {
    local out='ssh' a
    for a in "$@"; do
        case "$a" in
            *[[:space:]\|]*) out="$out '$a'" ;;
            *) out="$out $a" ;;
        esac
    done
    printf '%s\n' "$out"
}

run_remote_update() {
    # $1 file to collect the output in. Shows the step lines as they arrive.
    : > "$1"
    local line text
    ssh "${SSH_ARGS[@]}" 2>&1 | while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        printf '%s\n' "$line" >> "$1"
        case "$line" in
            'STEP '*)
                text=$(step_text "${line#STEP }")
                if [ -n "$text" ]; then echo "$text"; fi
                ;;
        esac
    done
}

ask_yes() {
    # $1 question. Succeeds on Y or y.
    local answer
    read -r -p "$1 " answer
    answer="${answer%$'\r'}"
    [ "$answer" = 'Y' ] || [ "$answer" = 'y' ]
}

if [ "$RACEFLAG_UPDATER_NO_MAIN" = '1' ]; then return 0 2>/dev/null || exit 0; fi

main() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --address) ADDRESS="$2"; shift ;;
            --port) PORT="$2"; shift ;;
            --tag) TAG="$2"; shift ;;
            --repo) REPO="$2"; shift ;;
            --user) USER_NAME="$2"; shift ;;
            --yes) YES=1 ;;
            --dry-run) DRY_RUN=1 ;;
            --wait-minutes) WAIT_MINUTES="$2"; shift ;;
            *) echo "Unknown option: $1"; return 1 ;;
        esac
        shift
    done

    if ! command -v ssh >/dev/null 2>&1; then
        echo "This Mac's SSH client (ssh) is missing."
        return 1
    fi

    if [ -z "$TAG" ]; then
        TAG=$(curl -fsS --max-time 15 -H 'User-Agent: raceflag-updater' \
                "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null \
              | tr -d '\r\n' | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
        if [ -z "$TAG" ]; then
            echo "Couldn't find the latest RaceFlag release. Check this Mac's internet connection, or give the release with --tag vX.Y.Z."
            return 1
        fi
    fi
    if ! printf '%s' "$TAG" | grep -Eqx 'v[0-9]+\.[0-9]+\.[0-9]+'; then
        echo "That isn't a RaceFlag release number (expected vX.Y.Z)."
        return 1
    fi
    local version="${TAG#v}"

    echo "Looking for RaceFlag at $ADDRESS..."
    if ! unit_version "$ADDRESS" "$PORT"; then
        if [ "$UNIT_REASON" = 'timeout' ]; then
            echo 'RaceFlag answered too slowly - it may not reach the internet. Try again in a minute.'
        else
            echo "Can't reach RaceFlag at $ADDRESS. Check it's on and on this network, or run again with its IP address."
        fi
        return 1
    fi
    local current="$UNIT_VERSION"

    if [ -z "$USER_NAME" ]; then
        read -r -p 'Username (from Prometheus Printing): ' USER_NAME
        USER_NAME=$(printf '%s' "$USER_NAME" | tr -d '\r' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
        if [ -z "$USER_NAME" ]; then
            echo 'No username given. Nothing was changed.'
            return 1
        fi
    fi

    if [ "$current" = "$version" ]; then
        echo "RaceFlag is already on $TAG; this will install it again."
    fi
    local question="Install $TAG on RaceFlag v$current at $ADDRESS? Its settings are kept. (Y/N)"
    if [ "$YES" -eq 1 ]; then
        echo "$question Y"
    elif ! ask_yes "$question"; then
        echo 'Nothing was changed.'
        return 1
    fi

    local data_dir="$HOME/Library/Application Support/RaceFlag"
    local known_hosts="$data_dir/known_hosts"
    build_ssh_args "$USER_NAME" "$ADDRESS" "$known_hosts" "$(remote_command "$TAG" "$REPO")"

    if [ "$DRY_RUN" -eq 1 ]; then
        format_ssh_command_line "${SSH_ARGS[@]}"
        echo 'Dry run: nothing was changed.'
        return 0
    fi

    mkdir -p "$data_dir"
    OUTPUT_FILE=$(mktemp "${TMPDIR:-/tmp}/raceflag-update.XXXXXX")
    trap 'rm -f "$OUTPUT_FILE"' EXIT

    echo 'Connecting. When asked, type the password from Prometheus Printing (it does not show as you type).'
    run_remote_update "$OUTPUT_FILE"

    if host_key_changed "$OUTPUT_FILE"; then
        echo ''
        echo 'This RaceFlag has a different security key than last time. That is normal if it was re-flashed or replaced.'
        if ! ask_yes 'Forget the old key so you can connect? (Y/N)'; then
            echo 'Nothing was changed.'
            return 1
        fi
        ssh-keygen -R "$ADDRESS" -f "$known_hosts" >/dev/null 2>&1
        if ! ask_yes 'Run the update again now? (Y/N)'; then
            echo 'Nothing was changed.'
            return 1
        fi
        run_remote_update "$OUTPUT_FILE"
    fi

    local error
    if ! error=$(read_remote_result "$OUTPUT_FILE"); then
        sed -n 's/^LOG /  /p' "$OUTPUT_FILE"
        if [ "${error#Could not download the update script}" != "$error" ] && grep -q 'Permission denied' "$OUTPUT_FILE"; then
            echo 'The username or password was not accepted. Nothing was changed.'
        else
            echo "$error"
        fi
        return 1
    fi

    echo "Installed. RaceFlag is restarting - this can take a few minutes. Don't unplug it."
    if wait_for_restart "$ADDRESS" "$PORT" "$version" $(( WAIT_MINUTES * 60 )); then
        echo "RaceFlag updated to $TAG. You can close this window."
    else
        echo "RaceFlag hasn't come back yet. Wait a minute, then open its page."
    fi
    return 0
}

main "$@"
exit $?
