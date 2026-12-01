#!/usr/bin/env bash
#
# setup.sh - Complete setup for RyuuRyuusei Discord bot
#
# What it does
# ------------
#   1. Detects the bot directory from $PWD.
#   2. Detects the invoking user.
#   3. Configures Python environment (repo .venv > uv > python3 -m venv).
#   4. Runs firstRun.py (initial setup: DB, data, .env copy).
#   5. Installs/upgrades the systemd service (substitutes <USER>/<GROUP>/<PATH>).
#      If a root-level service already exists in /etc/systemd/system/, keeps
#      root configuration (User/Group, multi-user.target). Otherwise installs
#      as a user systemd service (~/.config/systemd/user/, default.target).
#   6. Installs the network watchdog harness (network_watchdog.py, network-fix.service/timer).
#   7. Enables/starts the bot + watchdog timer.
#
# Usage:
#   ./setup.sh        # user instance (no root)
#   sudo ./setup.sh   # root/system instance
#
set -euo pipefail

# Ensure line-buffered output so log messages appear promptly in journals/files
if [[ "${RYU_NO_STDBUF:-}" != "1" ]] && command -v stdbuf >/dev/null 2>&1; then
    export RYU_NO_STDBUF=1
    exec stdbuf -oL -eL bash "$0" "$@"
fi

###############################################################################
# Helpers
###############################################################################
log()  { printf '[setup] %s\n' "$*"; }
err()  { printf '[setup] ERROR: %s\n' "$*" >&2; }

###############################################################################
# 1. Detect paths, user, and systemd mode
###############################################################################
BOT_DIR="$(pwd)"
if [[ $EUID -eq 0 && -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]]; then
    BOT_USER="$SUDO_USER"
else
    BOT_USER="$(id -un)"
fi
BOT_GROUP="$(id -gn "$BOT_USER" 2>/dev/null || id -gn)"
BOT_HOME="$(getent passwd "$BOT_USER" 2>/dev/null | cut -d: -f6 || true)"
BOT_HOME="${BOT_HOME:-$HOME}"

# Locate uv once, using the invoking user's home. sudo resets PATH
# (secure_path), so `command -v uv` as root would miss a user-installed uv;
# checking $BOT_HOME/.local/bin/uv covers the common uv installer location.
UV_BIN=""
if [[ -n "${BOT_HOME:-}" && -x "$BOT_HOME/.local/bin/uv" ]]; then
    UV_BIN="$BOT_HOME/.local/bin/uv"
elif command -v uv >/dev/null 2>&1; then
    UV_BIN="$(command -v uv)"
fi

generate_candidates() {
    local cands=()

    # {R,r}yuu{R,r}yuusei
    local a b
    for a in R r; do
        for b in R r; do
            cands+=("${a}yuu${b}yuusei.service")
        done
    done

    # {R,r}yuuzaki{-,_}{R,r}yuusei  (incl. no separator)
    local sep
    for a in R r; do
        for sep in - _ ''; do
            for b in R r; do
                cands+=("${a}yuuzaki${sep}${b}yuusei.service")
            done
        done
    done

    # {R,r}un{-,_}{B,b}ot  (incl. no separator)
    local bot
    for a in R r; do
        for sep in - _ ''; do
            for bot in B b; do
                cands+=("${a}un${sep}${bot}ot.service")
            done
        done
    done

    printf '%s\n' "${cands[@]}"
}

# Detect if running as root (sudo) OR if a root-level service already exists
# in /etc/systemd/system/. Otherwise fall back to user instance.
IS_ROOT_MODE=false
if [[ $EUID -eq 0 ]]; then
    IS_ROOT_MODE=true
else
    while IFS= read -r cand; do
        [[ -z "$cand" ]] && continue
        if [[ -f "/etc/systemd/system/$cand" ]]; then
            IS_ROOT_MODE=true
            break
        fi
    done < <(generate_candidates)
fi

if $IS_ROOT_MODE && [[ $EUID -ne 0 ]]; then
    err "Root-level service detected in /etc/systemd/system/; please re-run with sudo: sudo $0"
    exit 1
fi

run_as_bot_user() {
    if [[ $EUID -eq 0 && "$BOT_USER" != "root" ]]; then
        sudo -u "$BOT_USER" -H "$@"
    else
        "$@"
    fi
}

if $IS_ROOT_MODE; then
    UNIT_DIR="/etc/systemd/system"
    SYSTEMD_CTL="systemctl"
    WANTED_BY="multi-user.target"
    log "Using system systemd instance: $UNIT_DIR"
else
    UNIT_DIR="$BOT_HOME/.config/systemd/user"
    SYSTEMD_CTL="systemctl --user"
    WANTED_BY="default.target"
    log "Using user systemd instance: $UNIT_DIR"
fi

log "Bot directory : $BOT_DIR"
log "Bot user      : $BOT_USER"
log "Bot group     : $BOT_GROUP"
log "Systemd unit dir : $UNIT_DIR"

if [[ ! -f "$BOT_DIR/main.py" ]]; then
    err "main.py not found in $BOT_DIR. Are you in the bot repository?"
    exit 1
fi

###############################################################################
# 2. Configure Python environment
###############################################################################
VENV_DIR="$BOT_DIR/.venv"

log "Configuring Python environment..."
if [[ -d "$VENV_DIR" && -x "$VENV_DIR/bin/python" ]]; then
    # Existing repo venv: reuse it. Decide how to install dependencies based
    # on what's actually available in the venv (don't assume uv vs pip).
    if [[ -x "$VENV_DIR/bin/pip" ]]; then
        log "Existing repo venv found at $VENV_DIR with pip; installing via pip."
        (cd "$BOT_DIR" && run_as_bot_user "$VENV_DIR/bin/pip" install --upgrade pip >/dev/null 2>&1 || true)
        if [[ -f "$BOT_DIR/requirements.txt" ]]; then
            (cd "$BOT_DIR" && run_as_bot_user "$VENV_DIR/bin/pip" install -r requirements.txt)
        fi
    elif [[ -n "$UV_BIN" ]]; then
        # uv-managed venvs typically don't include pip; fall back to uv sync.
        log "Existing repo venv found at $VENV_DIR (no pip); syncing via uv."
        (cd "$BOT_DIR" && run_as_bot_user "$UV_BIN" sync --all-groups --upgrade)
    else
        err "Existing venv found but neither pip nor uv is available to install dependencies."
        exit 1
    fi
elif [[ -n "$UV_BIN" ]]; then
    # uv available: uv sync creates the venv automatically if missing,
    # then installs dependencies.
    log "No venv found; uv available, running uv sync (creates venv if missing)."
    (cd "$BOT_DIR" && run_as_bot_user "$UV_BIN" sync --all-groups --upgrade)
elif command -v python3 >/dev/null 2>&1; then
    # python3 only: create venv with python3 -m venv and install via pip.
    log "python3 available; creating venv with python3 -m venv."
    (cd "$BOT_DIR" && run_as_bot_user python3 -m venv .venv)
    (cd "$BOT_DIR" && run_as_bot_user .venv/bin/pip install --upgrade pip >/dev/null 2>&1 || true)
    if [[ -f "$BOT_DIR/requirements.txt" ]]; then
        (cd "$BOT_DIR" && run_as_bot_user .venv/bin/pip install -r requirements.txt)
    fi
else
    err "Neither uv nor python3 is available; cannot configure Python environment."
    exit 1
fi

# Mark dependencies as freshly updated so run_bot's first start doesn't re-sync
run_as_bot_user bash -c "date +%s > '$BOT_DIR/.deps_last_updated'"

# Pick the Python command for running scripts
if [[ -x "$BOT_DIR/.venv/bin/python" ]]; then
    PY_CMD=("$BOT_DIR/.venv/bin/python")
elif [[ -n "$UV_BIN" ]]; then
    PY_CMD=("$UV_BIN" run python)
else
    PY_CMD=(python3)
fi
log "Using Python backend: ${PY_CMD[*]}"

###############################################################################
# 3. Run firstRun.py (initial setup)
###############################################################################
log "Running firstRun.py for initial setup..."
(cd "$BOT_DIR" && run_as_bot_user "${PY_CMD[@]}" firstRun.py)

###############################################################################
# 4. Resolve systemd service name
###############################################################################
DEFAULT_SERVICE="ryuuryuusei.service"
SERVICE_NAME="$DEFAULT_SERVICE"
FOUND_SERVICE=""

log "Resolving systemd service name..."
while IFS= read -r cand; do
    [[ -z "$cand" ]] && continue
    if [[ -f "$UNIT_DIR/$cand" ]]; then
        FOUND_SERVICE="$cand"
        SERVICE_NAME="$cand"
        log "Found existing service: $cand"
        break
    fi
done < <(generate_candidates)

if [[ -z "$FOUND_SERVICE" ]]; then
    log "No existing service matched; defaulting to $DEFAULT_SERVICE"
fi

mkdir -p "$UNIT_DIR"
SERVICE_FILE="$UNIT_DIR/$SERVICE_NAME"

###############################################################################
# 5. Install systemd service (template substitution)
###############################################################################
TEMPLATE="$BOT_DIR/etc/systemd/run_bot.service"

log "Installing systemd service: $SERVICE_FILE"
sed -e "s|<USER>|$BOT_USER|g" \
    -e "s|<GROUP>|$BOT_GROUP|g" \
    -e "s|<HOME>|$BOT_HOME|g" \
    -e "s|<PATH>|$BOT_DIR|g" \
    -e "s|^ExecStart=.*|ExecStart=$BOT_DIR/run_bot|" \
    -e "s|WantedBy=multi-user.target|WantedBy=$WANTED_BY|" \
    -e "s|WantedBy=default.target|WantedBy=$WANTED_BY|" \
    "$TEMPLATE" > "$SERVICE_FILE"

if ! $IS_ROOT_MODE; then
    # User instance: remove User/Group lines (runs as invoking user).
    sed -i \
        -e '/^User=/d' \
        -e '/^Group=/d' \
        "$SERVICE_FILE"
fi

###############################################################################
# 6. Install network watchdog harness
###############################################################################
log "Installing network watchdog harness..."
if [[ -x "$BOT_DIR/.venv/bin/python" ]]; then
    WATCHDOG_PY="$BOT_DIR/.venv/bin/python"
else
    WATCHDOG_PY="$(command -v python3)"
fi

sed -e "s|<PATH>|$BOT_DIR|g" \
    -e "s|<PYTHON>|$WATCHDOG_PY|g" \
    -e "s|<SERVICE_NAME>|$SERVICE_NAME|g" \
    -e "s|WantedBy=default.target|WantedBy=$WANTED_BY|" \
    "$BOT_DIR/etc/systemd/network-fix.service" > "$UNIT_DIR/network-fix.service"

sed -e "s|<PATH>|$BOT_DIR|g" \
    "$BOT_DIR/etc/systemd/network-fix.timer" > "$UNIT_DIR/network-fix.timer"

###############################################################################
# 7. Make run_bot executable
###############################################################################
chmod +x "$BOT_DIR/run_bot"

###############################################################################
# 8. Enable linger for user instance (so services start at boot)
###############################################################################
if ! $IS_ROOT_MODE; then
    log "Enabling linger for user $BOT_USER (so user services start at boot)..."
    if command -v loginctl >/dev/null 2>&1; then
        loginctl enable-linger "$BOT_USER" 2>/dev/null || \
            log "Warning: could not enable linger via loginctl (may need root)."
    else
        log "Warning: loginctl not found; user services may not start at boot."
    fi
fi

###############################################################################
# 9. systemctl reload, enable, start
###############################################################################
log "Reloading systemd daemon..."
$SYSTEMD_CTL daemon-reload

log "Enabling network-fix.timer..."
$SYSTEMD_CTL enable --now network-fix.timer

log "Enabling $SERVICE_NAME..."
$SYSTEMD_CTL enable "$SERVICE_NAME"

# Only start/restart if BOT_TOKEN is configured in .env; on a fresh install
# .env was just copied from .env.example with an empty BOT_TOKEN.
if [[ -f "$BOT_DIR/.env" ]] && grep -Eq '^[[:space:]]*BOT_TOKEN=[^[:space:]#]+' "$BOT_DIR/.env"; then
    log "(Re)starting $SERVICE_NAME..."
    $SYSTEMD_CTL restart "$SERVICE_NAME"
else
    log "BOT_TOKEN is not set in $BOT_DIR/.env yet — skipping service start."
    log "Fill in $BOT_DIR/.env, then run: $SYSTEMD_CTL start $SERVICE_NAME"
fi

###############################################################################
# Done
###############################################################################
log "Setup complete."
log "------------------------------------------------------------"
log "Service        : $SERVICE_NAME"
log "Service file   : $SERVICE_FILE"
log "Systemd ctl    : $SYSTEMD_CTL"
log "Watchdog timer : network-fix.timer"
log "Watchdog script: $BOT_DIR/etc/network_watchdog.py"
log "Bot logs       : journalctl $([ "$IS_ROOT_MODE" = true ] && echo "-u" || echo "--user -u") $SERVICE_NAME -f"
log "Watchdog logs  : journalctl $([ "$IS_ROOT_MODE" = true ] && echo "-t" || echo "--user -t") ryuu-network-watchdog -f"
log "------------------------------------------------------------"
