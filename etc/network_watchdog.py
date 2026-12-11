#!/usr/bin/env python3
"""
network_watchdog.py - Harness to automatically detect and fix network/DNS
issues affecting the RyuuRyuusei Discord bot via systemd D-Bus API.

Modes:
  check   One-shot: detect issues, remediate DNS if needed, restart bot only
          when network is restored or the bot shows recent network errors.
  fix     Force remediate DNS and restart the bot service.
  daemon  Loop forever, running `check` every CHECK_INTERVAL_SEC seconds.

Environment overrides:
  BOT_SERVICE          systemd service name (default: ryuuryuusei.service)
  DNS_HOST             hostname to probe (default: gateway.discord.gg)
  DNS_PORT             port to probe (default: 443)
  STATE_DIR            directory for rate-limit stamp files
  RESTART_COOLDOWN_SEC min seconds between bot restarts (default: 300)
  CHECK_INTERVAL_SEC   daemon check interval (default: 120)
  JOURNAL_LOOKBACK_MIN scan journal this far back for errors (default: 10)
  LOG_TAG              syslog tag for messages
"""

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

try:
    import dbus
    from dbus.exceptions import DBusException

    HAS_DBUS = True
except ImportError:  # pragma: no cover - dbus-python is optional
    dbus = None  # type: ignore[assignment]

    class DBusException(Exception):  # type: ignore[no-redef]
        """Fallback exception when dbus-python is not installed."""

    HAS_DBUS = False

BOT_SERVICE = os.environ.get("BOT_SERVICE", "ryuuryuusei.service")
DNS_HOST = os.environ.get("DNS_HOST", "gateway.discord.gg")
DNS_PORT = int(os.environ.get("DNS_PORT", "443"))
STATE_DIR = Path(
    os.environ.get("STATE_DIR", f"/tmp/ryuuRyuusei_watchdog_{os.geteuid()}")
)
RESTART_COOLDOWN_SEC = int(os.environ.get("RESTART_COOLDOWN_SEC", "300"))
CHECK_INTERVAL_SEC = int(os.environ.get("CHECK_INTERVAL_SEC", "120"))
JOURNAL_LOOKBACK_MIN = int(os.environ.get("JOURNAL_LOOKBACK_MIN", "10"))
LOG_TAG = os.environ.get("LOG_TAG", "ryuu-network-watchdog")

STATE_DIR.mkdir(parents=True, exist_ok=True)


def log(msg: str, level: str = "info") -> None:
    line = f"[network-watchdog] {msg}"
    if level == "err":
        print(line, file=sys.stderr)
    else:
        print(line)
    sys.stdout.flush()


def err(msg: str) -> None:
    log(msg, "err")


class SystemdDbus:
    """Thin wrapper around systemd's org.freedesktop.systemd1 D-Bus API.

    Uses dbus-python when available, otherwise falls back to `systemctl`
    subprocess calls so the watchdog still works on hosts where dbus-python
    could not be built (e.g. missing glib-2.0 dev headers).
    """

    def __init__(self, use_session: bool = False) -> None:
        self.use_session = use_session
        self.bus = None
        self.manager = None
        if HAS_DBUS:
            self.bus = dbus.SessionBus() if use_session else dbus.SystemBus()
            self.manager = dbus.Interface(
                self.bus.get_object(
                    "org.freedesktop.systemd1", "/org/freedesktop/systemd1"
                ),
                "org.freedesktop.systemd1.Manager",
            )

    def _systemctl(self, *args: str) -> subprocess.CompletedProcess:
        """Run a systemctl command against the session or system bus."""
        cmd = ["systemctl"]
        if self.use_session:
            cmd.append("--user")
        cmd.extend(args)
        return subprocess.run(
            cmd, check=False, capture_output=True, text=True, timeout=15
        )

    def _unit_properties(self, unit_name: str):
        """Return the D-Bus Properties interface for a unit."""
        path = self.manager.GetUnit(unit_name)
        obj = self.bus.get_object("org.freedesktop.systemd1", path)
        return dbus.Interface(obj, "org.freedesktop.DBus.Properties")

    def active_state(self, unit_name: str) -> str:
        if self.manager is not None:
            try:
                props = self._unit_properties(unit_name)
                return str(props.Get("org.freedesktop.systemd1.Unit", "ActiveState"))
            except DBusException:
                return "unknown"
        # Fallback without dbus-python.
        result = self._systemctl("is-active", unit_name)
        return result.stdout.strip() or "unknown"

    def is_active(self, unit_name: str) -> bool:
        return self.active_state(unit_name) in ("active", "activating", "reloading")

    def restart(self, unit_name: str) -> bool:
        if self.manager is not None:
            try:
                self.manager.RestartUnit(unit_name, "replace")
                return True
            except Exception as exc:  # noqa: BLE001
                err(f"Failed to restart {unit_name}: {exc}")
                return False
        result = self._systemctl("restart", unit_name)
        if result.returncode != 0:
            err(f"Failed to restart {unit_name}: {result.stderr.strip()}")
            return False
        return True


def dns_resolves(host: str) -> bool:
    try:
        socket.getaddrinfo(host, None)
        return True
    except socket.gaierror:
        return False


def tcp_connects(host: str, port: int, timeout: float = 5.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except TimeoutError, OSError:
        return False


def network_is_up(host: str, port: int) -> bool:
    return dns_resolves(host) and tcp_connects(host, port)


def remediate_dns(sys_systemd: SystemdDbus) -> None:
    """Restart systemd-resolved (as root) or flush DNS caches to clear stale state."""
    if os.geteuid() == 0:
        log(f"DNS resolution for {DNS_HOST} failed; restarting systemd-resolved...")
        if sys_systemd.restart("systemd-resolved.service"):
            log("Restarted systemd-resolved")
            time.sleep(5)
            return
        log("Could not restart systemd-resolved; flushing DNS cache instead...")
    else:
        log(
            f"DNS resolution for {DNS_HOST} failed; flushing DNS cache via resolvectl..."
        )

    try:
        subprocess.run(
            ["resolvectl", "flush-caches"],
            check=False,
            capture_output=True,
            timeout=10,
        )
        log("DNS cache flushed.")
    except Exception:  # noqa: BLE001
        err("Could not flush DNS cache.")
    time.sleep(5)


def journal_has_recent_network_errors() -> bool:
    """Check the bot's journal for recent network/DNS/heartbeat errors."""
    # Non-root users need --user flag to read their own journal.
    journal_args = ["journalctl"]
    if os.geteuid() != 0:
        journal_args.append("--user")
    journal_args.extend(
        [
            "-u",
            BOT_SERVICE,
            "--since",
            f"{JOURNAL_LOOKBACK_MIN} minutes ago",
            "-n",
            "300",
            "--no-pager",
        ]
    )
    try:
        result = subprocess.run(
            journal_args,
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        output = (result.stdout + result.stderr).lower()
        for pattern in (
            "gaierror",
            "temporary failure in name resolution",
            "clientconnectdnserror",
            "heartbeat has not been acknowledged",
            "zombied connection",
            "cannot connect to host",
        ):
            if pattern in output:
                return True
        return False
    except Exception:  # noqa: BLE001
        return False


def run_check(bot_systemd: SystemdDbus, sys_systemd: SystemdDbus) -> bool:
    """One-shot check. Returns True if network is up."""
    log(f"Running network check for {DNS_HOST}:{DNS_PORT}")

    network_ok = False

    if dns_resolves(DNS_HOST):
        log(f"DNS resolution for {DNS_HOST} is OK")
    else:
        err(f"DNS resolution for {DNS_HOST} FAILED")

    if tcp_connects(DNS_HOST, DNS_PORT):
        log(f"TCP connectivity to {DNS_HOST}:{DNS_PORT} is OK")
        network_ok = True
    else:
        err(f"TCP connectivity to {DNS_HOST}:{DNS_PORT} FAILED")

    if not network_ok:
        remediate_dns(sys_systemd)
        time.sleep(3)
        if network_is_up(DNS_HOST, DNS_PORT):
            log("Network remediation succeeded")
            network_ok = True
        else:
            err("Network remediation did not restore connectivity")

    needs_restart = False
    if not network_ok:
        err("Network remains down; not restarting bot yet")
    elif journal_has_recent_network_errors() or not bot_systemd.is_active(BOT_SERVICE):
        needs_restart = True

    if needs_restart:
        if can_restart():
            restart_bot(bot_systemd)
        else:
            log(
                f"Bot needs restart but cooldown is active "
                f"({RESTART_COOLDOWN_SEC}s); skipping"
            )

    return network_ok


def run_fix(bot_systemd: SystemdDbus, sys_systemd: SystemdDbus) -> None:
    """Force remediate DNS and restart the bot service."""
    log("Running forced network fix")
    remediate_dns(sys_systemd)
    time.sleep(3)
    if network_is_up(DNS_HOST, DNS_PORT):
        log("Network is up after fix")
    else:
        err("Network still down after fix; restarting bot anyway")
    restart_bot(bot_systemd)


def can_restart() -> bool:
    stamp_file = STATE_DIR / "last_restart"
    if not stamp_file.exists():
        return True
    try:
        last = int(stamp_file.read_text().strip())
    except ValueError, OSError:
        return True
    return (time.time() - last) >= RESTART_COOLDOWN_SEC


def mark_restart() -> None:
    (STATE_DIR / "last_restart").write_text(str(int(time.time())))


def restart_bot(systemd: SystemdDbus) -> None:
    log(f"Restarting {BOT_SERVICE}...")
    if systemd.restart(BOT_SERVICE):
        mark_restart()
        log(f"{BOT_SERVICE} restarted successfully")
    else:
        err(f"Failed to restart {BOT_SERVICE}")


def run_daemon(bot_systemd: SystemdDbus, sys_systemd: SystemdDbus) -> None:
    log(f"Starting network watchdog daemon (interval={CHECK_INTERVAL_SEC}s)")
    running = True

    def handle_signal(signum, frame):
        nonlocal running
        log("Received signal, shutting down...")
        running = False

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    while running:
        try:
            run_check(bot_systemd, sys_systemd)
        except Exception as exc:  # noqa: BLE001
            err(f"Check failed: {exc}")
        time.sleep(CHECK_INTERVAL_SEC)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    is_root = os.geteuid() == 0
    sys_systemd = SystemdDbus(use_session=False)
    bot_systemd = sys_systemd if is_root else SystemdDbus(use_session=True)

    if mode == "check":
        run_check(bot_systemd, sys_systemd)
    elif mode == "fix":
        run_fix(bot_systemd, sys_systemd)
    elif mode == "daemon":
        run_daemon(bot_systemd, sys_systemd)
    else:
        print(f"Usage: {sys.argv[0]} {{check|fix|daemon}}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
