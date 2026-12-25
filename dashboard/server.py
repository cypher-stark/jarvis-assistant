"""
dashboard/server.py — JARVIS Local HTTP Dashboard

Plain HTTP on port 8000 by default; optional HTTPS on port 8001 with a
self-signed certificate when "dashboard_https": true is set in
config/api_keys.json. Commands are additionally encrypted with AES-256-GCM
under a key derived from the pairing code with PBKDF2. Loopback desktop and
3D Orb access get a passcode-free local session; remote clients pair with an
8-character code from Remote Control.

Install deps:  pip install fastapi "uvicorn[standard]" cryptography
"""

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import shlex
import socket
import string
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from core.owner_auth import dashboard_allowed, audit

_DEPS_OK = False
try:
    from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
    from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
    import uvicorn
    _DEPS_OK = True
except ImportError:
    pass

# python-multipart is required for file uploads — optional dependency
_UPLOAD_OK = False
try:
    from fastapi import UploadFile, File as FastAPIFile
    _UPLOAD_OK = True
except Exception:
    pass

BASE_DIR    = Path(__file__).resolve().parent.parent
STATIC_DIR  = Path(__file__).parent / "static"
# The port people TYPE, and the port the app actually runs on.
#
# They are not the same, and that is the fix for the most confusing failure
# this dashboard had. A bare `192.168.1.108:8000` typed into a phone browser is
# tried over HTTP; against a TLS listener that means the connection is accepted,
# found to carry no handshake, and closed — which Chrome reports as "refused to
# connect". The server is running perfectly and the user is told it is off.
#
# So the port people reach for answers in the protocol they reach for it with,
# and sends them one hop to the secure one. The QR code carries the secure URL
# directly, so it never takes the hop.
PORT        = 8000      # HTTP, redirects to SECURE_PORT
SECURE_PORT = 8001      # HTTPS, the dashboard itself
MAX_UPLOAD_MB = 500


def _make_uploads_dir() -> Path:
    """Return (and create) the cross-platform uploads folder."""
    for candidate in [
        Path.home() / "Downloads" / "JARVIS Uploads",
        Path.home() / "Documents" / "JARVIS Uploads",
        BASE_DIR / "uploads",
    ]:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            return candidate
        except Exception:
            pass
    return BASE_DIR / "uploads"


UPLOADS_DIR = _make_uploads_dir()

def _get_gemini_key() -> str | None:
    try:
        from memory.config_manager import get_gemini_key
        return get_gemini_key()
    except Exception:
        return None

_KEY_CHARS = [c for c in (string.ascii_uppercase + string.digits)
              if c not in ('O', 'I', 'L', '0', '1')]

# ── AES-256-CBC ───────────────────────────────────────────────────────────────
_AES_SALT = b'JARVIS-DASHBOARD-v1'


# Rounds for the pairing key -> AES key derivation.
#
# WHY THIS IS NOT ONE ROUND OF SHA-256, WHICH IS WHAT IT WAS
#     The pairing key is short because a person has to read it off a screen and
#     type it into a phone. Eight characters from a 31-letter alphabet is about
#     forty bits — fine against someone guessing at the login endpoint, which
#     is rate limited below, and NOT fine against someone who captured one
#     encrypted command and can guess offline as fast as their GPU allows.
#
#     At one round of SHA-256 that offline search is seconds. PBKDF2 at 200k
#     rounds makes each guess about five orders of magnitude more expensive
#     while costing this server ~80 ms once per session, at pairing time, where
#     nobody is waiting on a millisecond.
_KDF_ROUNDS = 200_000


def _derive_key(session_key: str) -> bytes:
    """Pairing key → 32-byte AES-256 key, deliberately slowly. See _KDF_ROUNDS."""
    return hashlib.pbkdf2_hmac(
        "sha256", session_key.encode("utf-8"), _AES_SALT, _KDF_ROUNDS, dklen=32
    )


def _decrypt(aes_key: bytes, enc_b64: str) -> str:
    """Decrypt base64(nonce[12] ‖ ciphertext‖tag) with AES-256-GCM.

    GCM RATHER THAN THE CBC THIS REPLACES
        CBC has no authentication. It hides a message and does nothing to stop
        one being CHANGED: an attacker on the same network can flip bits in the
        ciphertext and the server decrypts whatever falls out, with no way to
        tell. For a channel whose whole purpose is carrying commands to an
        assistant that opens applications and sends messages, "the text was
        secret" is the smaller half of what matters — "the text is the one that
        was sent" is the other half, and CBC never provided it.

        GCM authenticates as it decrypts. A single altered byte raises
        InvalidTag and the request is refused rather than obeyed.

    The old CBC path is not kept as a fallback on purpose. An attacker who can
    choose which format the server accepts can simply choose the weak one, and
    a downgrade left available is a downgrade that will be used.
    """
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    raw = base64.b64decode(enc_b64)
    if len(raw) < 13:
        raise ValueError("ciphertext too short to contain a nonce")
    nonce, payload = raw[:12], raw[12:]
    return AESGCM(aes_key).decrypt(nonce, payload, None).decode("utf-8")


_BLOCK_CACHE = None


def blocking_firewall_rules() -> list:
    """Inbound Windows BLOCK rules aimed at the interpreter running this app.

    Public, read-only and never elevated, so the interface can warn about the
    one failure that is invisible from inside the app: a block rule overrides
    every allow rule, so the server listens correctly and the phone still
    cannot reach it. Empty on every other platform and whenever nothing is
    blocked.

    -> [(rule name, program path), ...]
    """
    import sys
    if sys.platform != "win32":
        return []

    # Cached for the process. Reading every inbound rule costs about a second,
    # and this is called from the Qt thread when the Remote Control panel
    # opens — a second of frozen interface every time, for an answer that only
    # changes when somebody edits their firewall.
    global _BLOCK_CACHE
    if _BLOCK_CACHE is not None:
        return _BLOCK_CACHE
    import os
    import subprocess

    py_exe = sys.executable
    sibling = os.path.join(
        os.path.dirname(py_exe),
        "pythonw.exe" if py_exe.lower().endswith("python.exe") else "python.exe")
    wanted = {py_exe.lower()}
    if os.path.exists(sibling):
        wanted.add(sibling.lower())

    found: list = []
    try:
        r = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule",
             "name=all", "dir=in", "verbose"],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=20,
        )
        name = program = None
        for line in r.stdout.splitlines():
            if line.startswith("Rule Name:"):
                name = line.split(":", 1)[1].strip()
                program = None
            elif line.startswith("Program:"):
                program = line.split(":", 1)[1].strip().lower()
            elif line.startswith("Action:"):
                if (name and program and program in wanted
                        and line.split(":", 1)[1].strip().lower() == "block"
                        and (name, program) not in found):
                    found.append((name, program))
    except Exception as exc:
        print(f"[Dashboard] could not read the firewall rules: {exc}")
    _BLOCK_CACHE = found
    return found


_ACCESS_ASKED = False


def report_network_access(*ports: int) -> bool:
    """Read-only, never elevated: can a phone reach the dashboard? Prints why
    not. Called at startup instead of fixing anything.

    WHY STARTUP NO LONGER FIXES IT
        It used to repair the firewall on every launch, and repairing it needs
        administrator rights — so the app greeted people with Windows' "allow
        this app to make changes to your device?" dialog before it had done
        anything. On a machine where a Windows firewall popup had once been
        cancelled, that block rule came back and so did the dialog, every
        single start. For an open-source app that is the worst first
        impression available: an unexplained request for admin. The repair now
        happens only when somebody opens REMOTE CONTROL — the one feature that
        needs it — where the dialog has an obvious reason.
    """
    import sys
    if sys.platform != "win32":
        return True
    try:
        blocked = blocking_firewall_rules()
    except Exception:
        return True
    if blocked:
        print("[Dashboard] Windows Firewall is blocking this Python from the "
              "network — the phone dashboard will not connect until that is "
              "fixed. Open REMOTE CONTROL to fix it (Windows will ask once).")
        return False
    return True


def fix_network_access(*ports: int) -> None:
    """Make the dashboard reachable from the phone — at most once per run,
    and only because the user asked for the phone dashboard."""
    global _ACCESS_ASKED
    if _ACCESS_ASKED:
        return
    _ACCESS_ASKED = True
    _ensure_network_access(*ports)


def _ensure_network_access(*ports: int) -> None:
    """Cross-platform, best-effort: open port in the OS firewall for LAN access.

    Runs in a background thread. Only ever reached through fix_network_access,
    i.e. from the user opening REMOTE CONTROL — never at startup.

    Windows : writes a .bat file, runs it elevated via Windows ShellExecuteW
              (native UAC dialog, guaranteed to appear). One-time setup.
    macOS   : osascript admin dialog if the Application Firewall is on.
    Linux   : pkexec GUI → sudo -n → prints manual command as fallback.
    """
    import sys, subprocess, os, tempfile, threading

    # ── Windows ──────────────────────────────────────────────────────────────
    if sys.platform == "win32":
        import ctypes, time

        # Every port in one pass. Called once per port, this asked for
        # elevation once per port — two UAC dialogs for one dashboard, and two
        # racing .bat files whose output interleaved into contradictory
        # messages on the console.
        port_rules = {pt: f"JARVIS Dashboard Port {pt}" for pt in ports}
        prog_rule  = "JARVIS Dashboard Python"

        # BOTH interpreters, because the app runs under either one.
        #
        # THIS IS THE BUG THAT MADE THE PHONE UNREACHABLE FROM THE SHORTCUT.
        #     Started from an editor the app runs under `python.exe`. The
        #     desktop shortcut targets `pythonw.exe`, so that there is no
        #     console window — a different executable, and Windows Firewall
        #     rules are per-executable. Allowing one said nothing about the
        #     other, and the symptom was a dashboard that worked when launched
        #     one way and "refused to connect" when launched the other, on the
        #     same machine and the same network.
        py_exe = sys.executable
        _sibling = os.path.join(os.path.dirname(py_exe),
                                "pythonw.exe" if py_exe.lower().endswith("python.exe")
                                else "python.exe")
        py_exes = [py_exe] + ([_sibling] if os.path.exists(_sibling) else [])

        def _netsh_rule_exists(name: str) -> bool:
            try:
                r = subprocess.run(
                    ["netsh", "advfirewall", "firewall", "show", "rule", f"name={name}"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
                )
                return r.returncode == 0 and "No rules match" not in r.stdout
            except Exception:
                return False

        def _network_is_public() -> bool:
            try:
                r = subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                     "(Get-NetConnectionProfile | "
                     "Where-Object {$_.NetworkCategory -eq 'Public'} | "
                     "Measure-Object).Count"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6,
                )
                return r.stdout.strip() not in ("", "0")
            except Exception:
                return False

        # One implementation, at module scope — see blocking_firewall_rules().
        # There were briefly two, and they disagreed about their return type,
        # which surfaced as 'too many values to unpack' in the error path.
        blocked      = blocking_firewall_rules()
        missing_ports = [pt for pt, nm in port_rules.items()
                         if not _netsh_rule_exists(nm)]
        need_prog    = not _netsh_rule_exists(prog_rule)
        if _network_is_public():
            print("[Dashboard] This network is set to Public in Windows, which "
                  "blocks phones on it. If it is your own network, set it to "
                  "Private in Settings > Network & internet. JARVIS will not "
                  "change that for you — on public Wi-Fi it would expose this "
                  "computer.")
        need_private = False

        if blocked:
            print(f"[Dashboard] Windows is BLOCKING inbound connections to "
                  f"{', '.join(sorted(set(os.path.basename(e) for e in py_exes)))} "
                  f"({len(blocked)} block rule(s)). Your phone cannot reach the "
                  f"dashboard until those are removed — asking for permission "
                  f"to do that now.")

        if not missing_ports and not need_prog and not need_private and not blocked:
            return  # already fully configured

        # Build a .bat file — netsh + powershell, runs fast when elevated
        bat_lines = ["@echo off"]
        if need_private:
            bat_lines.append(
                'powershell -NoProfile -NonInteractive -Command "'
                'Get-NetConnectionProfile | '
                "Where-Object {$_.NetworkCategory -eq 'Public'} | "
                'Set-NetConnectionProfile -NetworkCategory Private"'
            )
        for pt in missing_ports:
            bat_lines.append(
                f'netsh advfirewall firewall add rule '
                f'name="{port_rules[pt]}" protocol=TCP dir=in '
                f'localport={pt} action=allow'
            )
        # Remove the blocks FIRST. Adding an allow rule beside a block rule
        # changes nothing at all — Windows resolves the conflict in the block's
        # favour — so this is the line that actually fixes the connection.
        for rule_name, _prog in blocked:
            safe_rule = re.sub(r'[&|<>^%"\r\n]', '', str(rule_name)).strip()
            if safe_rule:
                bat_lines.append(
                    f'netsh advfirewall firewall delete rule '
                    f'name="{safe_rule}" dir=in'
                )

        if need_prog or blocked:
            # One allow rule per interpreter. `add rule` with an existing name
            # appends rather than replacing, so deleting first keeps this from
            # accumulating a new copy on every launch.
            bat_lines.append(
                f'netsh advfirewall firewall delete rule name="{prog_rule}" dir=in'
            )
            for exe in py_exes:
                bat_lines.append(
                    f'netsh advfirewall firewall add rule '
                    f'name="{prog_rule}" dir=in action=allow '
                    f'program="{exe}" enable=yes'
                )

        # Say what will be attempted, so a UAC prompt nobody expected has a
        # reason attached to it in the terminal.
        if blocked:
            print("[Dashboard] The Windows prompt about to appear is JARVIS "
                  "removing those block rules. Declining it leaves the phone "
                  "dashboard unreachable, and nothing else is affected.")

        bat_body = "\r\n".join(bat_lines) + "\r\n"
        fd, bat_path = tempfile.mkstemp(suffix=".bat", prefix="jarvis_fw_")
        try:
            os.write(fd, bat_body.encode("mbcs"))   # Windows cmd.exe expects ANSI
            os.close(fd)
        except Exception:
            try:
                os.close(fd)
            except Exception:
                pass
            return

        # ── Try running directly (succeeds when already admin) ────────────────
        try:
            r = subprocess.run(
                ["cmd.exe", "/c", bat_path], capture_output=True, timeout=8
            )
            if r.returncode == 0:
                print(f"[Dashboard] Firewall configured for {', '.join(str(pt) for pt in ports)}.")
                try:
                    os.unlink(bat_path)
                except Exception:
                    pass
                return
        except Exception:
            pass

        # ── ShellExecuteW: native UAC elevation (most reliable on Windows) ────
        # ShellExecuteW with verb "runas" always shows the UAC dialog regardless
        # of UAC level settings. Non-blocking — uvicorn is already running.
        print("[Dashboard] One-time network setup required.")
        print("[Dashboard] >>> A Windows security dialog will appear — click 'Yes' <<<")
        try:
            ret = ctypes.windll.shell32.ShellExecuteW(
                None,       # hwnd  (no parent window)
                "runas",    # verb  (request elevation)
                bat_path,   # file  (our .bat)
                None,       # params
                None,       # working dir
                0,          # SW_HIDE (run without a visible cmd window)
            )
            if int(ret) > 32:
                # ShellExecuteW returns immediately; bat finishes in ~1 second.
                # Sleep briefly so the rules are in place before the first retry.
                time.sleep(2)
                # CHECK, DO NOT ASSUME. ShellExecuteW succeeding means the
                # dialog was accepted, not that netsh did what was asked — and
                # the whole point of this release is not to report an outcome
                # nobody looked at.
                still = blocking_firewall_rules()
                if still:
                    print("[Dashboard] ⚠️  Windows is STILL blocking inbound "
                          "connections to this interpreter.")
                    print("[Dashboard] ⚠️  Remove these by hand in Windows "
                          "Defender Firewall > Inbound Rules: "
                          + ", ".join(sorted({n for n, _ in still})))
                else:
                    print(f"[Dashboard] Network setup complete — "
                          f"{', '.join(str(pt) for pt in ports)} open.")
                    print("[Dashboard] Refresh your phone browser to connect.")
            else:
                print("[Dashboard] Setup was not allowed.")
                if blocked:
                    print("[Dashboard] Your phone CANNOT reach the dashboard "
                          "until this is done: Windows has block rules for "
                          + ", ".join(sorted({n for n, _ in blocked}))
                          + " which override every allow rule.")
                    print("[Dashboard] Either restart JARVIS and accept the "
                          "prompt, or delete those rules in Windows Defender "
                          "Firewall > Inbound Rules.")
                else:
                    print("[Dashboard] Phone connections may fail until JARVIS "
                          "is run as Administrator.")
        except Exception as e:
            print(f"[Dashboard] Firewall setup error: {e}")
        finally:
            # Cleanup after the bat has had time to run
            def _cleanup(path: str) -> None:
                time.sleep(5)
                try:
                    os.unlink(path)
                except Exception:
                    pass
            threading.Thread(target=_cleanup, args=(bat_path,), daemon=True).start()
        return

    # ── macOS ─────────────────────────────────────────────────────────────────
    if sys.platform == "darwin":
        fw_ctl = "/usr/libexec/ApplicationFirewall/socketfilterfw"
        try:
            r = subprocess.run(
                [fw_ctl, "--getglobalstate"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
            )
            if "disabled" in r.stdout.lower():
                return  # firewall off — nothing to do

            py = sys.executable
            listed = subprocess.run(
                [fw_ctl, "--listapps"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
            )
            if py in listed.stdout:
                return  # already allowed

            print("[Dashboard] One-time network setup — enter your password in the macOS dialog.")
            shell_cmd = f"{shlex.quote(fw_ctl)} --add {shlex.quote(py)} && {shlex.quote(fw_ctl)} --unblockapp {shlex.quote(py)}"
            as_escaped = shell_cmd.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.run(
                ["osascript", "-e",
                 f'do shell script "{as_escaped}" with administrator privileges'],
                timeout=60,
            )
        except Exception:
            pass  # macOS firewall is off by default — silent failure is fine
        return

    # ── Linux ─────────────────────────────────────────────────────────────────
    def _privileged(cmd: list[str]) -> bool:
        for prefix in (["pkexec"], ["sudo", "-n"]):
            try:
                r = subprocess.run(prefix + cmd, capture_output=True, timeout=30)
                if r.returncode == 0:
                    return True
            except Exception:
                pass
        return False

    for port in (ports or (PORT,)):
        try:  # ufw
            r = subprocess.run(["ufw", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
            if "active" in r.stdout.lower():
                if _privileged(["ufw", "allow", f"{port}/tcp"]):
                    print(f"[Dashboard] ufw: port {port} allowed.")
                else:
                    print(f"[Dashboard] Run manually:  sudo ufw allow {port}/tcp")
                continue
        except FileNotFoundError:
            pass

        try:  # firewalld
            r = subprocess.run(
                ["firewall-cmd", "--state"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
            )
            if "running" in r.stdout.lower():
                ok = (_privileged(["firewall-cmd", "--add-port", f"{port}/tcp", "--permanent"])
                      and _privileged(["firewall-cmd", "--reload"]))
                if ok:
                    print(f"[Dashboard] firewalld: port {port} allowed.")
                else:
                    print(f"[Dashboard] Run manually:  sudo firewall-cmd --add-port={port}/tcp --permanent && sudo firewall-cmd --reload")
                continue
        except FileNotFoundError:
            pass

        try:  # iptables (not persistent but works until reboot)
            r = subprocess.run(["iptables", "-L", "INPUT", "-n"], capture_output=True, timeout=5)
            if r.returncode == 0:
                if _privileged(["iptables", "-A", "INPUT", "-p", "tcp", "--dport", str(port), "-j", "ACCEPT"]):
                    print(f"[Dashboard] iptables: port {port} opened.")
                else:
                    print(f"[Dashboard] Run manually:  sudo iptables -A INPUT -p tcp --dport {port} -j ACCEPT")
        except FileNotFoundError:
            pass  # no iptables means firewall is probably off — nothing to do




# ── helpers ───────────────────────────────────────────────────────────────────

def _tailscale_ip() -> str | None:
    """Return this machine's Tailscale IPv4 (100.64.0.0/10) if connected."""
    import ipaddress
    import shutil
    import subprocess
    ts = shutil.which("tailscale")
    if ts:
        try:
            out = subprocess.run([ts, "ip", "-4"], capture_output=True, text=True, timeout=2)
            if out.returncode == 0:
                for line in out.stdout.splitlines():
                    ip = line.strip()
                    try:
                        if ipaddress.ip_address(ip) in ipaddress.ip_network("100.64.0.0/10"):
                            return ip
                    except ValueError:
                        continue
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        net = ipaddress.ip_network("100.64.0.0/10")
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            try:
                if ipaddress.ip_address(ip) in net:
                    return ip
            except ValueError:
                continue
    except Exception:
        pass
    return None


def _bind_host() -> str:
    """Return the safe interface address to bind the dashboard to.

    Defaults to the local Tailscale IP when available (encrypted remote phone
    access with no public ports), otherwise loopback 127.0.0.1. Never binds
    to 0.0.0.0 unless explicitly opted in via JARVIS_DASHBOARD_HOST.
    """
    import os
    override = os.environ.get("JARVIS_DASHBOARD_HOST", "").strip()
    if override:
        return override
    ts_ip = _tailscale_ip()
    if ts_ip:
        return ts_ip
    return "127.0.0.1"


def _local_ip() -> str:
    """Return the best LAN-facing IPv4 address, no internet required."""
    # Method 1: route trick (fast, works when internet is available)
    for probe in ("8.8.8.8", "1.1.1.1", "192.168.1.1"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.5)
            s.connect((probe, 80))
            ip = s.getsockname()[0]
            s.close()
            if not ip.startswith("127."):
                return ip
        except Exception:
            pass

    # Method 2: hostname resolution (works offline on most systems)
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if not ip.startswith("127."):
            return ip
    except Exception:
        pass

    # Method 3: enumerate all interfaces (fully offline, no external deps)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except Exception:
        pass

    return "127.0.0.1"


def _ensure_certs() -> bool:
    """
    Make sure config/certs holds a TLS key pair, generating a self-signed one the
    first time the dashboard runs.

    The pair is deliberately NOT shipped in the repository. A private key that
    every user downloads is the same as having no private key at all: anyone can
    present a certificate that matches it. Generating locally gives each install
    its own key, costs about a second, and happens exactly once.

    Returns True when a usable pair exists afterwards; False leaves the caller on
    plain HTTP, which still works — the QR code simply encodes http:// instead.
    """
    certs = BASE_DIR / "config" / "certs"
    key_p = certs / "jarvis.key"
    crt_p = certs / "jarvis.crt"
    if key_p.exists() and crt_p.exists():
        return True

    try:
        import datetime
        import ipaddress
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID
    except ImportError:
        print("[Dashboard] cryptography not installed — serving over plain HTTP.")
        print("[Dashboard] For HTTPS run:  pip install cryptography")
        return False

    try:
        certs.mkdir(parents=True, exist_ok=True)
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

        who = x509.Name([
            x509.NameAttribute(NameOID.COMMON_NAME, "JARVIS Dashboard"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "JARVIS"),
        ])

        # The SAN has to cover every address the phone might use: the LAN IP the
        # QR code encodes, plus localhost when testing on the machine itself.
        alt = [x509.DNSName("localhost"),
               x509.IPAddress(ipaddress.IPv4Address("127.0.0.1"))]
        try:
            lan = _local_ip()
            if not lan.startswith("127."):
                alt.append(x509.IPAddress(ipaddress.IPv4Address(lan)))
        except Exception:
            pass          # no LAN address resolvable — localhost entries still work

        # Timezone-aware UTC: datetime.utcnow() is deprecated from Python 3.12 on,
        # and the builder normalises aware values to UTC itself.
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(who)
            .issuer_name(who)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256())
        )

        key_p.write_bytes(key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        ))
        crt_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

        try:
            import os as _os
            _os.chmod(key_p, 0o600)   # best effort — largely a no-op on Windows
        except Exception:
            pass

        print(f"[Dashboard] Generated a self-signed certificate for this machine: {certs}")
        return True
    except Exception as e:
        print(f"[Dashboard] Certificate generation failed ({e}) — serving over plain HTTP.")
        return False


def _read(name: str) -> str:
    return (STATIC_DIR / name).read_text(encoding="utf-8")


# ── DashboardServer ───────────────────────────────────────────────────────────

# How long an auth token stays valid, and how many failed logins an address
# gets before it has to wait.
#
# The old code had neither. A token, once issued, worked until the process
# ended — no expiry, no logout — and /login accepted unlimited guesses at the
# pairing key as fast as a script could send them. Eight characters is a large
# space, but "large" is not the same as "let them try forever": the point of a
# limit is that an attacker's cost grows while a person who mistypes their key
# twice never notices it exists.
_TOKEN_TTL_SECONDS = 12 * 3600
_LOGIN_MAX_TRIES   = 6
_LOGIN_WINDOW      = 300.0      # seconds the counter looks back over
_LOGIN_LOCKOUT     = 300.0      # seconds an address waits after using them up
_DEVICE_TTL_SECONDS = 30 * 24 * 3600   # 30 days: a remembered device expires

# ── Passcode-free LOCAL desktop access ───────────────────────────────────────
# The 3D Orb and the desktop HUD live on the same machine. Asking that machine
# to type an 8-character pairing code it just generated itself is pure friction,
# so loopback clients get an automatic local session with no passcode.
#
# JARVIS_LOCAL_NOAUTH:
#   "1"    (default) — loopback (127.0.0.0/8, ::1) only; phone/LAN still needs
#                      the pairing key from Remote Control.
#   "all"             — no passcode for any client (explicit "allow all access").
#   "0"               — disabled; every client must pair with a key.
def _local_noauth_mode() -> str:
    return os.environ.get("JARVIS_LOCAL_NOAUTH", "1").strip().lower()


def _is_loopback_client(client) -> bool:
    host = str(getattr(client, "host", "") or "")
    if host in ("::1", "localhost", "testclient"):
        return True
    if host.startswith("127."):
        return True
    if host.startswith("::ffff:127."):
        return True
    return False


def _local_access_allowed(client) -> bool:
    mode = _local_noauth_mode()
    if mode == "0":
        return False
    if mode == "all":
        return True
    return _is_loopback_client(client)


class _Throttle:
    """Failed-attempt counter, per client address.

    Deliberately tiny and in memory: it protects a pairing key that is itself
    only alive for ten minutes, so nothing here needs to survive a restart.
    Successful logins clear the count, which keeps a household on one address
    from locking itself out because somebody fumbled the code once.
    """

    def __init__(self):
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def blocked_for(self, who: str) -> float:
        """Seconds this address must wait, or 0."""
        now = time.time()
        with self._lock:
            tries = [t for t in self._fails.get(who, []) if now - t < _LOGIN_WINDOW]
            self._fails[who] = tries
            if len(tries) < _LOGIN_MAX_TRIES:
                return 0.0
            return max(0.0, _LOGIN_LOCKOUT - (now - tries[-1]))

    def record_failure(self, who: str) -> None:
        with self._lock:
            self._fails.setdefault(who, []).append(time.time())

    def clear(self, who: str) -> None:
        with self._lock:
            self._fails.pop(who, None)


class DashboardServer:

    def __init__(self):
        self._bind                        = _bind_host()
        self._ip                          = (
            _local_ip() if self._bind in ("0.0.0.0", "::") else self._bind
        )
        # token -> issued-at. A set had no way to expire anything; this does,
        # and `_auth` sweeps as it reads so nothing has to run a timer.
        self._tokens: dict[str, float]    = {}
        self._token_keys: dict[str, str]  = {}   # auth_token → session_key
        self._aes_cache:  dict[str, bytes]= {}   # session_key → AES bytes
        self._clients: set[WebSocket]     = set()
        self._history: list[dict]         = []
        self._command_queue               = asyncio.Queue()
        self._wake_callback               = None
        self._connect_callback            = None
        self._hud_callback                = None     # callable(action: str) -> dict | None
        self._state_callback              = None     # callable() -> dict
        self._local_token: str            = ""
        self._local_key: str              = ""
        self._pending_keys: dict[str, float] = {}
        self._throttle                    = _Throttle()
        self._device_sessions: dict[str, dict] = {}  # device_token → {session_key}
        self._phone_audio_queue: asyncio.Queue    = asyncio.Queue(maxsize=200)
        from core import pty_bridge
        self._pty = pty_bridge.MANAGER
        self._uploads_dir                 = UPLOADS_DIR
        # Set by serve() when the port could not be taken, so the UI can say
        # why the QR code leads nowhere instead of showing it regardless.
        self._bind_error: str = ""
        self._login_html                  = _read("login.html")
        self._app_html                    = _read("app.html")
        self._orb_html                    = _read("orb.html")
        self._orb_hud_html                = _read("orb_hud.html")
        self._desktop_html                = _read("desktop.html")
        self.app                          = self._build_app()

    # ── one-time key management ───────────────────────────────────────────

    def new_key(self, expiry_secs: int = 600) -> str:
        now = time.time()
        self._pending_keys = {k: v for k, v in self._pending_keys.items() if v > now}
        key = ''.join(secrets.choice(_KEY_CHARS) for _ in range(8))
        self._pending_keys[key] = now + expiry_secs
        return key

    @staticmethod
    def _ssl_enabled() -> bool:
        """Is HTTPS switched on? Off unless the user asked for it.

        WHY THE DEFAULT IS PLAIN HTTP, AFTER A RELEASE THAT MADE TLS MANDATORY
            The certificate has to be self-signed — there is no certificate
            authority on earth that will vouch for 192.168.1.108 — and a phone
            treats a self-signed certificate as an attack. Chrome shows a
            full-page interstitial; a QR scanner that opens links in its own
            in-app browser often shows nothing at all and offers no way to
            proceed, because those views deliberately have no "Advanced" button.

            So the practical result of requiring TLS was a dashboard nobody
            could reach, which is not a more secure product than one they can.
            The pairing key, the rate limit, the token expiry and the
            revoke-all-devices fix are all unaffected and all still apply.

            What IS lost over plain HTTP is the AES-GCM layer, because
            `crypto.subtle` does not exist outside a secure context. The page
            says so on its own badge rather than pretending, and commands then
            travel the local network in clear — which is what this dashboard
            did for every release before this one.

            Turn it on with "dashboard_https": true in config/api_keys.json if
            the network is one where that matters; the certificate is generated
            automatically and you will have to accept it once per device.
        """
        try:
            import json as _json
            with open(BASE_DIR / "config" / "api_keys.json", "r",
                      encoding="utf-8") as f:
                if not _json.load(f).get("dashboard_https"):
                    return False
        except Exception:
            return False
        certs = BASE_DIR / "config" / "certs"
        return (certs / "jarvis.key").exists() and (certs / "jarvis.crt").exists()

    def get_url(self) -> str:
        """The full URL the QR code carries — always with its scheme, so a
        scanner never has to guess."""
        if self._ssl_enabled():
            return f"https://{self._ip}:{SECURE_PORT}"
        return f"http://{self._ip}:{PORT}"

    def get_manual_url(self) -> str:
        """What to type into a phone browser by hand.

        Points at the redirect port when TLS is on, because a bare `ip:port`
        typed into a browser is tried over HTTP — and HTTP against the TLS port
        looks exactly like the server being switched off. The redirector speaks
        HTTP, so it answers, and sends the browser on to the secure page.
        """
        return f"{self._ip}:{PORT}"

    def _aes_key(self, session_key: str) -> bytes:
        if session_key not in self._aes_cache:
            self._aes_cache[session_key] = _derive_key(session_key)
        return self._aes_cache[session_key]

    # ── passcode-free local session ──────────────────────────────────────────

    def local_session(self) -> dict:
        """Return (and cache) the automatic desktop session's token + AES key.

        Used both by /api/local-session and directly in-process by main.py for
        the native floating 3D Orb window. A real random key is generated once
        per server run, so the AES-GCM command encryption path is identical to
        the paired-phone path — only the passcode prompt disappears.
        """
        if not self._local_token:
            self._local_key = ''.join(secrets.choice(_KEY_CHARS) for _ in range(16))
            self._local_token = secrets.token_urlsafe(32)
            self._tokens[self._local_token] = time.time()
            self._token_keys[self._local_token] = self._local_key
            self._aes_key(self._local_key)
        return {"ok": True, "token": self._local_token,
                "key": self._local_key, "local": True}

    def _effective_token(self, client, supplied: str = "") -> str:
        """Resolve the bearer token, auto-issuing one for local desktop access."""
        tok = str(supplied or "").strip()
        issued = self._tokens.get(tok)
        if issued is not None and time.time() - issued <= _TOKEN_TTL_SECONDS:
            return tok
        if _local_access_allowed(client):
            return self.local_session()["token"]
        return ""

    def set_hud_callback(self, fn) -> None:
        self._hud_callback = fn

    def set_state_callback(self, fn) -> None:
        self._state_callback = fn

    def get_hud_state(self) -> dict:
        if self._state_callback:
            try:
                return dict(self._state_callback() or {})
            except Exception:
                return {}
        return {}

    def _decrypt(self, token: str, enc_b64: str) -> str | None:
        sk = self._token_keys.get(token)
        if not sk:
            return None
        try:
            return _decrypt(self._aes_key(sk), enc_b64)
        except Exception:
            return None

    # ── callbacks ────────────────────────────────────────────────────────

    def set_wake_callback(self, fn) -> None:
        self._wake_callback = fn

    def set_connect_callback(self, fn) -> None:
        self._connect_callback = fn

    # ── broadcast ────────────────────────────────────────────────────────

    async def broadcast(self, msg: dict, store: bool = True) -> None:
        # High-frequency audio frames are for live orb animation only — storing
        # them would flood every newly connected client with hundreds of frames.
        if store:
            self._history.append(msg)
            if len(self._history) > 300:
                self._history = self._history[-300:]
        dead: set[WebSocket] = set()
        for ws in list(self._clients):
            try:
                await ws.send_json(msg)
            except Exception:
                dead.add(ws)
        self._clients -= dead

    # ── FastAPI app ───────────────────────────────────────────────────────

    def _is_trusted_origin(self, headers) -> bool:
        """Block cross-site CSRF & CSWSH from untrusted third-party browser pages."""
        sfs = str(headers.get("sec-fetch-site") or "").strip().lower()
        if sfs == "cross-site":
            return False
        origin = str(headers.get("origin") or "").strip()
        if not origin:
            return True
        if origin.lower() == "null":
            return False
        parsed = urlparse(origin)
        if parsed.scheme.lower() not in ("http", "https", "ws", "wss"):
            return False
        orig_host = (parsed.hostname or "").lower()
        host_hdr = str(headers.get("host") or "").split(":")[0].strip("[]").lower()
        allowed_hosts = {"127.0.0.1", "localhost", "::1", "testserver", self._ip.lower()}
        if self._bind and self._bind not in ("0.0.0.0", "::"):
            allowed_hosts.add(self._bind.lower())
        if host_hdr:
            allowed_hosts.add(host_hdr)
        return orig_host in allowed_hosts

    @staticmethod
    async def _json_body(req: Request) -> dict | None:
        try:
            body = await req.json()
            return body if isinstance(body, dict) else {}
        except Exception:
            return None

    def _prune_sessions(self) -> None:
        now = time.time()
        expired = [t for t, ts in self._tokens.items() if now - ts > _TOKEN_TTL_SECONDS]
        for t in expired:
            self._tokens.pop(t, None)
            self._token_keys.pop(t, None)
        if len(self._device_sessions) > 64:
            oldest = sorted(self._device_sessions.items(), key=lambda kv: kv[1].get("last_used", 0))[:-64]
            for k, _ in oldest:
                self._device_sessions.pop(k, None)

    def _build_app(self) -> "FastAPI":
        app = FastAPI(docs_url=None, redoc_url=None)

        @app.middleware("http")
        async def _security_headers(request: Request, call_next):
            path = request.url.path
            if (
                request.method not in ("GET", "HEAD", "OPTIONS")
                or path.startswith("/api/")
                or path.startswith("/uploads/")
            ):
                if not self._is_trusted_origin(request.headers):
                    return JSONResponse({"error": "Cross-origin request blocked"}, status_code=403)
            response = await call_next(request)
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("X-Frame-Options", "DENY")
            response.headers.setdefault("Referrer-Policy", "no-referrer")
            if path.startswith("/api/"):
                response.headers.setdefault("Cache-Control", "no-store")
            return response

        def _valid(tok: str) -> bool:
            """Is this token live? Expired ones are dropped as they are found,
            which keeps the sweep free and needs no background timer."""
            if not tok:
                return False
            issued = self._tokens.get(tok)
            if issued is None:
                return False
            if time.time() - issued > _TOKEN_TTL_SECONDS:
                self._tokens.pop(tok, None)
                self._token_keys.pop(tok, None)
                return False
            return True

        def _auth(req: Request) -> bool:
            return _valid(self._effective_token(
                getattr(req, "client", None),
                req.headers.get("authorization", "").removeprefix("Bearer ").strip(),
            ))

        def _who(req: Request) -> str:
            """The client address a throttle counts against."""
            return (getattr(getattr(req, "client", None), "host", "") or "unknown")

        def _owner_auth(req: Request, owner_token: str = "") -> bool:
            """Owner authorization for privileged dashboard endpoints.

            Checks the bearer token first (using the same effective-token
            resolution as _auth, so loopback clients get an auto-issued local
            session), then the owner token (from the X-Owner-Token header or
            passed explicitly). The owner key must exist (~/.jarvis/owner.key)
            for this to be meaningful; when no owner lock is configured,
            privileged endpoints stay open.
            """
            client = getattr(req, "client", None)
            tok = self._effective_token(
                client,
                req.headers.get("authorization", "").removeprefix("Bearer ").strip(),
            )
            if not _valid(tok):
                return False
            # Loopback desktop (local HUD/orb) is already trusted; the owner
            # token gate applies to remote clients when owner lock is enabled.
            if _local_access_allowed(client):
                return True
            path = str(req.url.path)
            token = owner_token or req.headers.get("x-owner-token") or ""
            return dashboard_allowed(path, token or None)

        @app.get("/login", response_class=HTMLResponse)
        async def login_page(req: Request):
            # On this machine the 3D Orb / desktop chat needs no passcode at all:
            # silently hand the browser a local session and continue. Remote
            # clients still see the pairing-code screen.
            if _local_access_allowed(getattr(req, "client", None)):
                s = self.local_session()
                return HTMLResponse(f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>JARVIS · Local</title></head>
<body style="background:#070402;color:#ffaa30;font-family:monospace;padding:24px">
Connecting to JARVIS locally…
<script>
  sessionStorage.setItem('jarvis_token', {json.dumps(s['token'])});
  sessionStorage.setItem('jarvis_key', {json.dumps(s['key'])});
  location.replace('/');
</script></body></html>""")
            return HTMLResponse(self._login_html)

        @app.get("/api/local-session")
        async def local_session_ep(req: Request):
            """Passcode-free session for the local desktop / 3D Orb."""
            if not _local_access_allowed(getattr(req, "client", None)):
                return JSONResponse(
                    {"ok": False, "error": "Local desktop access only"},
                    status_code=403,
                )
            return JSONResponse(self.local_session())

        @app.get("/api/hud-state")
        async def hud_state_ep(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            return JSONResponse(self.get_hud_state())

        @app.get("/api/plan")
        async def plan_ep(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            for msg in reversed(self._history):
                if isinstance(msg, dict) and msg.get("type") == "plan":
                    return JSONResponse(msg)
            return JSONResponse({"type": "plan", "goal": "", "steps": [], "done": 0, "total": 0})

        @app.post("/api/hud-action")
        async def hud_action_ep(req: Request):
            """Bidirectional HUD control from the 3D Orb to the desktop app."""
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            try:
                body = await req.json()
            except Exception:
                return JSONResponse({"error": "Bad request"}, status_code=400)
            action = str(body.get("action") or "").strip().lower()
            owner_token = str(body.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/hud-action", f"action={action}", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            action = str(body.get("action") or "").strip().lower()
            if action not in (
                "wake", "interrupt", "mute", "unmute", "toggle_mute",
                "ptt_start", "ptt_end", "toggle_wake_word", "toggle_classic_hud",
                "toggle_voice_lock", "toggle_noise_gate", "enroll_voice",
                "brain_audit", "security_status", "operator_system",
                "operator_curator", "toggle_owner_lock", "focus", "reconnect", "status", "ping",
            ):
                return JSONResponse({"error": f"Unknown action: {action}"}, status_code=400)
            result = {}
            if self._hud_callback:
                try:
                    result = dict(self._hud_callback(action) or {})
                except Exception as e:
                    result = {"error": str(e)}
            await self.broadcast({"type": "hud_action", "action": action})
            return JSONResponse({"ok": True, "action": action, **result})

        @app.get("/", response_class=HTMLResponse)
        async def index(req: Request):
            # Auth is handled client-side via sessionStorage bearer token.
            # Server-side header auth can't work here because browser navigations
            # don't send custom headers (location.href doesn't carry Authorization).
            html = (self._app_html
                    .replace("__IP__", self._ip)
                    .replace("__PORT__", str(PORT)))
            if _local_access_allowed(getattr(req, "client", None)):
                s = self.local_session()
                boot = (f"<script>sessionStorage.setItem('jarvis_token',{json.dumps(s['token'])});"
                        f"sessionStorage.setItem('jarvis_key',{json.dumps(s['key'])});</script>")
                html = html.replace("<head>", "<head>" + boot, 1)
            return HTMLResponse(html)

        @app.get("/orb", response_class=HTMLResponse)
        async def orb_page():
            # The standalone browser orb was removed at the owner's request.
            # The 3D orb is embedded in the native desktop HUD via /orb-hud.
            return JSONResponse({"error": "Orb endpoint disabled — JARVIS runs desktop-native only"}, status_code=404)

        @app.get("/orb-hud", response_class=HTMLResponse)
        async def orb_hud_page(req: Request):
            """Transparent original ULTRON Orb embedded inside the native Qt HUD."""
            if not _local_access_allowed(getattr(req, "client", None)):
                return JSONResponse({"error": "Local desktop access only"}, status_code=403)
            html = self._orb_hud_html
            s = self.local_session()
            boot = (f"<script>sessionStorage.setItem('jarvis_token',{json.dumps(s['token'])});"
                    f"sessionStorage.setItem('jarvis_key',{json.dumps(s['key'])});</script>")
            html = html.replace("<head>", "<head>" + boot, 1)
            resp = HTMLResponse(html)
            resp.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; "
                "img-src 'self' data: blob:; media-src 'self' blob:; "
                "connect-src 'self' ws: wss: blob: data:; "
                "frame-ancestors 'self'; base-uri 'none'"
            )
            return resp

        @app.get("/orb/{asset_path:path}")
        async def orb_asset(asset_path: str, req: Request):
            if not _local_access_allowed(getattr(req, "client", None)):
                return JSONResponse({"error": "Local desktop access only"}, status_code=403)
            orb_root = (Path(__file__).resolve().parent / "static" / "orb").resolve()
            target = (orb_root / asset_path).resolve()
            if not target.is_relative_to(orb_root) or not target.is_file():
                return JSONResponse({"error": "Not found"}, status_code=404)
            mime_map = {
                ".js": "application/javascript; charset=utf-8",
                ".mjs": "application/javascript; charset=utf-8",
                ".wasm": "application/wasm",
                ".task": "application/octet-stream",
                ".json": "application/json",
                ".css": "text/css; charset=utf-8",
            }
            return FileResponse(
                target,
                media_type=mime_map.get(target.suffix.lower(), "application/octet-stream"),
                headers={
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "public, max-age=86400",
                },
            )

        # ── Unified JARVIS Desktop (JARVIS-dark + original Sagar Ultron Orb) ──
        @app.get("/desktop", response_class=HTMLResponse)
        async def desktop_page(req: Request):
            if _local_access_allowed(getattr(req, "client", None)):
                s = self.local_session()
                boot = (f"<script>sessionStorage.setItem('jarvis_token',{s['token']!r});"
                        f"sessionStorage.setItem('jarvis_key',{s['key']!r});</script>")
                html = self._desktop_html.replace("<head>", "<head>" + boot, 1)
            else:
                html = self._desktop_html
            resp = HTMLResponse(html)
            resp.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; "
                "img-src 'self' data: blob: https:; media-src 'self' blob:; "
                "font-src 'self' data:; "
                "connect-src 'self' ws: wss: blob: data:; "
                "frame-src https: http:; "
                "frame-ancestors 'self'; base-uri 'none'"
            )
            return resp

        @app.get("/desktop/skills/{asset_path:path}")
        async def desktop_skill_asset(asset_path: str):
            skills_root = (BASE_DIR / "skills").resolve()
            target = (skills_root / asset_path).resolve()
            if not target.is_relative_to(skills_root) or not target.is_file():
                return JSONResponse({"error": "Not found"}, status_code=404)
            mime_map = {
                ".js": "application/javascript; charset=utf-8",
                ".mjs": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".html": "text/html; charset=utf-8",
                ".json": "application/json",
                ".svg": "image/svg+xml",
                ".png": "image/png",
            }
            return FileResponse(
                target,
                media_type=mime_map.get(target.suffix.lower(), "application/octet-stream"),
                headers={"X-Content-Type-Options": "nosniff",
                         "Cache-Control": "no-cache"},
            )

        def _sb():
            import sys
            if str(BASE_DIR) not in sys.path:
                sys.path.insert(0, str(BASE_DIR))
            from core import self_build
            return self_build

        def _safe_error(exc: Exception):
            """Return a sanitized error to the client; log details locally."""
            msg = str(exc)
            # Never echo local paths or internal details to a remote client.
            for prefix in (str(BASE_DIR), str(Path.home()), "/Users", "/private/"):
                if msg.startswith(prefix):
                    msg = "Internal error"
                    break
            # Also redact anything that looks like an absolute path.
            import re as _re
            if _re.match(r"^/", msg) or "No such file" in msg or "Permission denied" in msg:
                msg = "Internal error"
            print(f"[Dashboard] API error: {exc!r}")
            return JSONResponse({"ok": False, "error": msg}, status_code=400)

        @app.post("/api/cli")
        async def desktop_cli(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body = await self._json_body(req)
            if body is None:
                return JSONResponse({"error": "Bad request"}, status_code=400)
            tool = str(body.get("tool") or "").strip()
            args = body.get("args") or []
            owner_token = str(body.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/cli", f"tool={tool}", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            if not isinstance(args, list):
                args = [str(args)]
            try:
                from core import self_build
                out = await asyncio.to_thread(
                    self_build.run_cli_constrained,
                    tool, args,
                    cwd=body.get("cwd"),
                    timeout=float(body.get("timeout") or 60),
                )
                audit("/api/cli", f"tool={tool}", allowed=True)
                return JSONResponse({"ok": True, "output": out})
            except Exception as exc:
                audit("/api/cli", f"tool={tool} error={exc}", allowed=False)
                return _safe_error(exc)

        @app.post("/api/compile")
        async def desktop_compile(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            owner_token = str(req.headers.get("x-owner-token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/compile", "compile", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            try:
                audit("/api/compile", "compile", allowed=True)
                return JSONResponse({"ok": True, "output": await asyncio.to_thread(_sb().compile_self)})
            except Exception as exc:
                audit("/api/compile", f"compile error={exc}", allowed=False)
                return _safe_error(exc)

        @app.get("/api/embed-check")
        async def desktop_embed_check(req: Request):
            """Check whether a site allows being shown inside the Web panel.

            Google, YouTube, Gmail and most modern sites send X-Frame-Options
            or CSP frame-ancestors, which makes Chrome show "refused to
            connect" in an iframe. Knowing this up front lets the panel offer
            a clean 'Open in browser' action instead of a broken frame.
            """
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            import ipaddress
            import urllib.error
            import urllib.parse
            import urllib.request

            raw = str(req.query_params.get("url") or "").strip()
            try:
                parsed = urllib.parse.urlparse(raw)
                host = (parsed.hostname or "").lower()
                if parsed.scheme not in ("http", "https") or not host:
                    raise ValueError("Only http/https URLs are supported.")
                # SSRF guard: refuse loopback / private / link-local / reserved IPs.
                infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
                resolved_ips = []
                for info in infos:
                    ip = ipaddress.ip_address(info[4][0])
                    if not ip.is_global:
                        raise ValueError("Local or private addresses cannot be checked.")
                    resolved_ips.append(ip)
                url = urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path or "/",
                                               parsed.params, parsed.query, ""))
                req_hdr = {"User-Agent": "Mozilla/5.0 (compatible; JARVIS-Desktop/1.0)"}
                # Follow redirects but re-validate every hop — a redirect could
                # point back to a private/internal address (DNS rebinding).
                max_redirects = 5
                redirect_count = 0
                current_url = url
                final_headers = {}
                final_url = current_url
                while redirect_count < max_redirects:
                    try:
                        with urllib.request.urlopen(urllib.request.Request(current_url, headers=req_hdr, method="HEAD"),
                                                    timeout=6) as resp:
                            final_headers = resp.headers
                            final_url = resp.geturl()
                            break  # HEAD succeeded, no redirect
                    except urllib.error.HTTPError as exc:
                        final_headers = exc.headers
                        final_url = exc.url or current_url
                        break  # Got a response, even if error
                    except urllib.error.URLError as exc:
                        # Could be a redirect (3xx) that urllib doesn't follow for HEAD
                        reason = str(exc).lower()
                        if "301" in reason or "302" in reason or "307" in reason or "308" in reason:
                            redirect_count += 1
                            # Extract redirect Location
                            if hasattr(exc, 'headers') and exc.headers:
                                loc = exc.headers.get("Location") or exc.headers.get("location")
                                if loc:
                                    current_url = urllib.parse.urljoin(current_url, loc)
                                    # Re-validate the redirect target
                                    loc_parsed = urllib.parse.urlparse(current_url)
                                    loc_host = (loc_parsed.hostname or "").lower()
                                    loc_infos = socket.getaddrinfo(loc_host, loc_parsed.port or (443 if loc_parsed.scheme == "https" else 80))
                                    for info in loc_infos:
                                        loc_ip = ipaddress.ip_address(info[4][0])
                                        if not loc_ip.is_global:
                                            raise ValueError(f"Redirect to private address blocked: {current_url}")
                            continue
                        raise
                    except Exception:
                        with urllib.request.urlopen(urllib.request.Request(current_url, headers=req_hdr),
                                                    timeout=6) as resp:
                            final_headers = resp.headers
                            final_url = resp.geturl()
                            break
                # Final URL validation after all redirects
                final_parsed = urllib.parse.urlparse(final_url)
                final_host = (final_parsed.hostname or "").lower()
                if final_host != host:
                    final_infos = socket.getaddrinfo(final_host, final_parsed.port or (443 if final_parsed.scheme == "https" else 80))
                    for info in final_infos:
                        final_ip = ipaddress.ip_address(info[4][0])
                        if not final_ip.is_global:
                            raise ValueError(f"Final redirect target is private: {final_url}")
                xfo = (final_headers.get("X-Frame-Options") or "").strip()
                csp = (final_headers.get("Content-Security-Policy") or "").lower()
                reason = ""
                if xfo and xfo.upper() not in ("", "ALLOWALL"):
                    reason = f"X-Frame-Options: {xfo}"
                else:
                    for part in csp.split(";"):
                        part = part.strip()
                        if part.startswith("frame-ancestors"):
                            val = part.split(None, 1)[1].strip() if len(part.split(None, 1)) > 1 else ""
                            if not val or val not in ("*", "'self'"):
                                reason = "CSP: " + part
                            break
                return JSONResponse({"ok": True, "url": url, "final_url": final_url,
                                     "embeddable": not reason, "reason": reason})
            except Exception as exc:
                return JSONResponse({"ok": True, "url": raw, "embeddable": False,
                                     "reason": str(exc)})

        @app.post("/api/pty/start")
        async def pty_start(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body = await self._json_body(req)
            if body is None:
                return JSONResponse({"error": "Bad request"}, status_code=400)
            owner_token = str(body.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/pty/start", "start", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            loop = asyncio.get_running_loop()
            def _emit(sid, data):
                try:
                    asyncio.run_coroutine_threadsafe(
                        self.broadcast({"type": "pty", "session_id": sid,
                                        "data": data}, store=False), loop)
                except RuntimeError:
                    pass
            try:
                audit("/api/pty/start", "start", allowed=True)
                return JSONResponse(await asyncio.to_thread(
                    self._pty.start, str(body.get("command") or ""),
                    cwd=body.get("cwd"),
                    cols=int(body.get("cols") or 100),
                    rows=int(body.get("rows") or 30),
                    on_output=_emit))
            except Exception as exc:
                return _safe_error(exc)

        @app.post("/api/pty/input")
        async def pty_input(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body = await self._json_body(req)
            if body is None:
                return JSONResponse({"error": "Bad request"}, status_code=400)
            owner_token = str(body.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/pty/input", "input", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            try:
                audit("/api/pty/input", "input", allowed=True)
                return JSONResponse(self._pty.write(str(body.get("session_id") or ""),
                                                    str(body.get("data") or "")))
            except Exception as exc:
                return _safe_error(exc)

        @app.get("/api/pty/output")
        async def pty_output(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            owner_token = str(req.query_params.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/pty/output", "output", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            return JSONResponse(self._pty.snapshot(
                str(req.query_params.get("session_id") or ""),
                int(req.query_params.get("offset") or 0)))

        @app.post("/api/pty/resize")
        async def pty_resize(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body = await self._json_body(req)
            if body is None:
                return JSONResponse({"error": "Bad request"}, status_code=400)
            owner_token = str(body.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/pty/resize", "resize", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            return JSONResponse(self._pty.resize(str(body.get("session_id") or ""),
                                                 int(body.get("rows") or 30),
                                                 int(body.get("cols") or 100)))

        @app.post("/api/pty/stop")
        async def pty_stop(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body = await self._json_body(req)
            if body is None:
                return JSONResponse({"error": "Bad request"}, status_code=400)
            owner_token = str(body.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/pty/stop", "stop", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            return JSONResponse(await asyncio.to_thread(
                self._pty.stop, str(body.get("session_id") or "")))

        @app.get("/api/pty/sessions")
        async def pty_sessions(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            owner_token = str(req.query_params.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/pty/sessions", "list", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            return JSONResponse({"ok": True, "sessions": self._pty.list()})

        @app.post("/api/cli/ask")
        async def cli_ask(req: Request):
            """Ask opencode / any CLI a question and stream the answer to the feed."""
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body = await self._json_body(req)
            if body is None:
                return JSONResponse({"error": "Bad request"}, status_code=400)
            prompt = str(body.get("prompt") or "").strip()
            target = str(body.get("target") or "opencode").strip().lower()
            owner_token = str(body.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/cli/ask", f"target={target}", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            try:
                from core import pty_bridge
                answer = await asyncio.to_thread(
                    pty_bridge.ask_cli, prompt, tool=target,
                    cwd=body.get("cwd"),
                    continue_session=bool(body.get("continue")))
                audit("/api/cli/ask", f"target={target}", allowed=True)
                await self.broadcast({"type": "agent_log", "speaker": target,
                                      "prompt": prompt, "text": answer}, store=False)
                return JSONResponse({"ok": True, "answer": answer})
            except Exception as exc:
                audit("/api/cli/ask", f"target={target} error={exc}", allowed=False)
                return _safe_error(exc)

        @app.post("/api/desktop-event")
        async def desktop_event(req: Request):
            """Let JARVIS / automation drive the desktop UI state and orb."""
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body = await self._json_body(req)
            if body is None:
                return JSONResponse({"error": "Bad request"}, status_code=400)
            owner_token = str(body.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/desktop-event", f"kind={body.get('type')}", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            kind = str(body.get("type") or "")
            if kind not in ("control", "status", "audio", "agent_log"):
                return JSONResponse({"ok": False, "error": "Unsupported event type"}, status_code=400)
            # Never let the generic desktop-event path trigger privileged HUD
            # actions (CLI/PTY/gesture/voice control). Use /api/hud-action for
            # those, which remains explicitly authenticated and action-whitelisted.
            if kind == "control":
                return JSONResponse({"ok": False, "error": "Control actions must use /api/hud-action"}, status_code=403)
            await self.broadcast(body, store=False)
            return JSONResponse({"ok": True})

        @app.get("/api/files")
        async def desktop_files(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            rel = str(req.query_params.get("path") or ".")
            sb = _sb()
            try:
                p = sb.safe_path(rel)
                if p.is_file():
                    return JSONResponse({"ok": True, "path": str(p.relative_to(sb.ROOT)),
                                         "content": sb.read_source(str(p.relative_to(sb.ROOT)))})
                dirs, files = [], []
                for entry in sorted(p.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower())):
                    if entry.name.startswith((".git", "__pycache__", ".jarvis_backups", ".venv")):
                        continue
                    try:
                        sb.safe_path(str(entry.relative_to(sb.ROOT)))
                    except Exception:
                        continue
                    item = {"name": entry.name,
                            "path": str(entry.relative_to(sb.ROOT)),
                            "dir": entry.is_dir()}
                    if entry.is_file():
                        item["size"] = entry.stat().st_size
                    (dirs if entry.is_dir() else files).append(item)
                return JSONResponse({"ok": True, "path": str(p.relative_to(sb.ROOT)),
                                     "dirs": dirs, "files": files})
            except Exception as exc:
                return _safe_error(exc)

        @app.get("/api/files/read")
        async def desktop_file_read(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            owner_token = str(req.query_params.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/files/read", f"path={req.query_params.get('path')}", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            try:
                sb = _sb()
                rel = str(req.query_params.get("path") or "")
                audit("/api/files/read", f"path={rel}", allowed=True)
                return JSONResponse({"ok": True, "path": rel, "content": sb.read_source(rel)})
            except Exception as exc:
                return _safe_error(exc)

        @app.post("/api/files/write")
        async def desktop_file_write(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body = await self._json_body(req)
            if body is None:
                return JSONResponse({"error": "Bad request"}, status_code=400)
            owner_token = str(body.get("owner_token") or "").strip()
            if not _owner_auth(req, owner_token):
                audit("/api/files/write", f"path={body.get('path')}", allowed=False)
                return JSONResponse({"error": "Owner authorization required"}, status_code=403)
            try:
                out = await asyncio.to_thread(
                    _sb().write_source,
                    str(body.get("path") or ""),
                    str(body.get("content") or ""),
                    reason=str(body.get("reason") or "edited in JARVIS Desktop"),
                )
                audit("/api/files/write", f"path={body.get('path')}", allowed=True)
                return JSONResponse({"ok": True, "message": out})
            except Exception as exc:
                audit("/api/files/write", f"path={body.get('path')} error={exc}", allowed=False)
                return _safe_error(exc)

        @app.get("/api/skills")
        async def desktop_skills(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            skills_root = BASE_DIR / "skills"
            cards = []
            try:
                import json as _json
                for entry in sorted(skills_root.rglob("skill.json")):
                    rel_dir = entry.parent.relative_to(skills_root).as_posix()
                    card = _json.loads(entry.read_text(encoding="utf-8"))
                    card["id"] = card.get("id") or (rel_dir if rel_dir != "." else entry.parent.name)
                    card["dir"] = rel_dir
                    if card.get("entry"):
                        prefix = "" if rel_dir == "." else rel_dir
                        card["url"] = f"/desktop/skills/{prefix}/{card['entry']}".replace("//", "/")
                    cards.append(card)
                manifest = skills_root / "manifest.json"
                if manifest.is_file():
                    for card in _json.loads(manifest.read_text(encoding="utf-8")).get("skills", []):
                        if not any(c.get("id") == card.get("id") for c in cards):
                            cards.append(card)
            except Exception as exc:
                return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
            return JSONResponse({"ok": True, "skills": cards})

        @app.post("/login")
        async def login(req: Request):
            who  = _who(req)
            wait = self._throttle.blocked_for(who)
            if wait > 0:
                # 429 rather than 401 on purpose: it tells an honest user why
                # their correct key was refused, and it tells a script that
                # guessing is not working.
                return JSONResponse(
                    {"ok": False,
                     "error": f"Too many attempts. Try again in "
                              f"{int(wait) + 1} seconds."},
                    status_code=429,
                )
            body = await self._json_body(req)
            if body is None:
                return JSONResponse({"ok": False, "error": "Invalid JSON"}, status_code=400)
            entered = str(body.get("pin", "")).strip().upper()
            now     = time.time()
            matched_key = ""
            for pending, exp in list(self._pending_keys.items()):
                if exp <= now:
                    self._pending_keys.pop(pending, None)
                elif secrets.compare_digest(entered, pending):
                    matched_key = pending
                    break
            if matched_key:
                self._throttle.clear(who)
                del self._pending_keys[matched_key]          # one-time use
                self._prune_sessions()
                tok = secrets.token_urlsafe(32)
                self._tokens[tok] = time.time()
                self._token_keys[tok] = matched_key
                self._aes_key(matched_key)                   # pre-derive & cache
                if self._connect_callback:
                    self._connect_callback()
                asyncio.create_task(self.broadcast(
                    {"type": "sys", "text": "Remote connection established."}
                ))
                # Bearer token in response body — no cookies needed (works on any browser/HTTP)
                return JSONResponse({"ok": True, "token": tok})
            self._throttle.record_failure(who)
            return JSONResponse({"ok": False, "error": "Invalid or expired key"},
                                status_code=401)

        @app.get("/auto-login")
        async def auto_login(key: str = ""):
            """QR code target — validates one-time key, creates session, redirects phone."""
            now = time.time()
            if not key or key not in self._pending_keys or self._pending_keys[key] <= now:
                return HTMLResponse("""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width">
<style>
  body{background:#070402;color:#fff3e6;font-family:sans-serif;
       display:flex;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center}
  h2{color:#f87171;margin-bottom:12px}p{color:#5e6a7e;font-size:14px}
</style></head>
<body><div><h2>Link Expired</h2>
<p>Press <strong style="color:#dde3ed">Remote Control</strong> in JARVIS to get a new QR code.</p>
</div></body></html>""")

            del self._pending_keys[key]
            tok     = secrets.token_urlsafe(32)
            dev_tok = secrets.token_urlsafe(32)
            self._tokens[tok] = time.time()
            self._token_keys[tok] = key
            self._aes_key(key)
            self._device_sessions[dev_tok] = {"session_key": key,
                                              "issued_at": now,
                                              "last_used": now}

            if self._connect_callback:
                self._connect_callback()
            asyncio.create_task(self.broadcast(
                {"type": "sys", "text": "Remote connection established via QR code."}
            ))

            return HTMLResponse(f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width">
<style>
  body{{background:#070402;color:#fff3e6;font-family:sans-serif;
       display:flex;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center}}
  p{{color:#5e6a7e;font-size:14px}}
</style></head>
<body>
<script>
  sessionStorage.setItem('jarvis_token', {json.dumps(tok)});
  sessionStorage.setItem('jarvis_key', {json.dumps(key)});
  localStorage.setItem('jarvis_device_token', {json.dumps(dev_tok)});
  setTimeout(function(){{location.replace('/')}}, 400);
</script>
<p>Connecting to JARVIS…</p>
</body></html>""")

        @app.post("/api/device-login")
        async def device_login_ep(req: Request):
            """Return a fresh auth token for a previously paired device token."""
            who = _who(req)
            wait = self._throttle.blocked_for(who)
            if wait > 0:
                return JSONResponse(
                    {"ok": False, "error": f"Too many attempts. Try again in {int(wait) + 1} seconds."},
                    status_code=429,
                )
            body = await self._json_body(req)
            if body is None:
                return JSONResponse({"ok": False}, status_code=400)
            dev_tok = (body.get("device_token") or "").strip()
            matched_dev = ""
            if dev_tok:
                for cand in list(self._device_sessions):
                    if secrets.compare_digest(dev_tok, cand):
                        matched_dev = cand
                        break
            if not matched_dev:
                self._throttle.record_failure(who)
                return JSONResponse({"ok": False}, status_code=401)
            self._throttle.clear(who)
            entry = self._device_sessions[matched_dev]
            now = time.time()
            # Device credentials expire: refuse a device remembered too long ago.
            if now - float(entry.get("issued_at", 0)) > _DEVICE_TTL_SECONDS:
                del self._device_sessions[dev_tok]
                return JSONResponse({"ok": False, "error": "Device session expired"},
                                    status_code=401)
            session_key = entry["session_key"]
            entry["last_used"] = now
            tok = secrets.token_urlsafe(32)
            self._tokens[tok] = time.time()
            self._token_keys[tok] = session_key
            self._aes_key(session_key)
            if self._connect_callback:
                self._connect_callback()
            asyncio.create_task(self.broadcast(
                {"type": "sys", "text": "Known device reconnected automatically."}
            ))
            return JSONResponse({"ok": True, "token": tok, "key": session_key})

        @app.post("/api/revoke-devices")
        async def revoke_devices(req: Request):
            """Invalidate all persistent device tokens (admin action)."""
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            # ALSO drop the live tokens, which this did not do.
            #
            # It cleared the remembered devices and left every session those
            # devices had already opened working until the app restarted — so
            # "revoke all devices" revoked nothing anybody was currently using,
            # which is the one case somebody presses it for.
            #
            # The caller's own token is kept, or pressing the button would log
            # out the person who pressed it.
            mine  = req.headers.get("authorization", "").removeprefix("Bearer ").strip()
            count = len(self._device_sessions)
            live  = len(self._tokens) - (1 if mine in self._tokens else 0)
            self._device_sessions.clear()
            keep = self._tokens.get(mine)
            self._tokens.clear()
            self._token_keys = {k: v for k, v in self._token_keys.items() if k == mine}
            if keep is not None:
                self._tokens[mine] = keep
            return JSONResponse({"ok": True, "revoked": count, "sessions_ended": live})

        @app.post("/api/command")
        async def command(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            body  = await req.json()
            token = req.headers.get("authorization", "").removeprefix("Bearer ").strip()
            enc   = body.get("enc", "")
            if enc:
                text = self._decrypt(token, enc)
                if text is None:
                    return JSONResponse({"error": "Decryption failed"}, status_code=400)
            else:
                text = (body.get("text") or "").strip()
            if text:
                await self._command_queue.put(text)
                if self._wake_callback:
                    self._wake_callback()
            return JSONResponse({"ok": True})

        @app.post("/api/wake")
        async def wake_ep(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            if self._wake_callback:
                self._wake_callback()
            return JSONResponse({"ok": True})

        # ── Phone mic real-time audio → Gemini Live ──────────────────────────

        @app.websocket("/ws/phone-audio")
        async def phone_audio_ws(websocket: WebSocket, token: str = ""):
            if not self._is_trusted_origin(websocket.headers):
                await websocket.close(code=4003)
                return
            # Token can be passed as query param (legacy) or in the
            # Sec-WebSocket-Protocol header (secure, never logged in URLs).
            tok = token or websocket.headers.get("sec-websocket-protocol", "").removeprefix("Bearer ").strip()
            tok = self._effective_token(getattr(websocket, "client", None), tok)
            if not _valid(tok):
                await websocket.close(code=4001)
                return
            await websocket.accept()
            asyncio.create_task(self.broadcast(
                {"type": "sys", "text": "Phone microphone live."}
            ))
            try:
                while True:
                    data = await websocket.receive_bytes()
                    try:
                        self._phone_audio_queue.put_nowait(
                            {"data": data, "mime_type": "audio/pcm"}
                        )
                    except asyncio.QueueFull:
                        pass  # drop frame rather than block
            except WebSocketDisconnect:
                pass
            finally:
                asyncio.create_task(self.broadcast(
                    {"type": "sys", "text": "Phone microphone stopped."}
                ))

        # ── File sharing ──────────────────────────────────────────────────────

        def _safe_filename(raw: str) -> str:
            name = Path(raw).name                          # strip path components
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(". ")
            return name or "upload"

        if _UPLOAD_OK:
            @app.post("/api/upload")
            async def upload_file(req: Request, file: UploadFile = FastAPIFile(...)):
                if not _auth(req):
                    return JSONResponse({"error": "Unauthorized"}, status_code=401)

                safe = _safe_filename(file.filename or "upload")
                # Atomic upload: reserve a unique temp name, write there, then
                # rename into place. Two simultaneous same-name uploads can never
                # truncate or replace each other.
                dest = self._uploads_dir / safe
                if dest.exists():
                    stem, suffix = Path(safe).stem, Path(safe).suffix
                    counter = 1
                    while True:
                        candidate = self._uploads_dir / f"{stem}_{counter}{suffix}"
                        try:
                            fd = os.open(str(candidate), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                            os.close(fd)
                            candidate.unlink()
                            dest = candidate
                            break
                        except FileExistsError:
                            counter += 1
                            continue
                else:
                    try:
                        fd = os.open(str(dest), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                        os.close(fd)
                        dest.unlink()
                    except FileExistsError:
                        # Another process created it between check and open
                        stem, suffix = Path(safe).stem, Path(safe).suffix
                        counter = 1
                        while True:
                            candidate = self._uploads_dir / f"{stem}_{counter}{suffix}"
                            try:
                                fd = os.open(str(candidate), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                                os.close(fd)
                                candidate.unlink()
                                dest = candidate
                                break
                            except FileExistsError:
                                counter += 1
                                continue

                # Write to a unique temp file in the same directory, then atomic
                # rename so readers never see a partial file.
                tmp_dest = self._uploads_dir / (dest.name + f".tmp-{os.getpid()}-{secrets.token_hex(8)}")
                size = 0
                max_bytes = MAX_UPLOAD_MB * 1024 * 1024
                try:
                    with open(tmp_dest, "wb") as fout:
                        while True:
                            chunk = await file.read(65536)
                            if not chunk:
                                break
                            size += len(chunk)
                            if size > max_bytes:
                                fout.close()
                                tmp_dest.unlink(missing_ok=True)
                                return JSONResponse(
                                    {"error": f"File too large (max {MAX_UPLOAD_MB} MB)"},
                                    status_code=413,
                                )
                            fout.write(chunk)
                    os.replace(tmp_dest, dest)
                except Exception as exc:
                    tmp_dest.unlink(missing_ok=True)
                    return JSONResponse({"error": str(exc)}, status_code=500)

                asyncio.create_task(self.broadcast({
                    "type": "file_received",
                    "name": dest.name,
                    "size": size,
                    "saved_to": str(self._uploads_dir),
                }))
                return JSONResponse({"ok": True, "name": dest.name, "size": size})
        else:
            @app.post("/api/upload")
            async def upload_unavailable(req: Request):
                return JSONResponse(
                    {"error": "File uploads require: pip install python-multipart"},
                    status_code=503,
                )

        @app.get("/api/uploads")
        async def list_uploads(req: Request):
            if not _auth(req):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            files = []
            try:
                for f in sorted(
                    (p for p in self._uploads_dir.iterdir() if p.is_file()),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                ):
                    files.append({"name": f.name, "size": f.stat().st_size})
            except Exception:
                pass
            return JSONResponse({"files": files})

        @app.get("/uploads/{filename}")
        async def download_file(filename: str, token: str = "", req: Request = None):
            # Auth via query param — browser <a download> can't send custom headers
            tok = self._effective_token(getattr(req, "client", None), token)
            if not _valid(tok):
                return JSONResponse({"error": "Unauthorized"}, status_code=401)
            safe = _safe_filename(filename)
            root = self._uploads_dir.resolve()
            path = (self._uploads_dir / safe).resolve()
            if not path.is_relative_to(root) or not path.exists() or not path.is_file():
                return JSONResponse({"error": "Not found"}, status_code=404)
            return FileResponse(str(path), filename=path.name)

        @app.websocket("/ws")
        async def ws_ep(websocket: WebSocket, token: str = ""):
            if not self._is_trusted_origin(websocket.headers):
                await websocket.close(code=4003)
                return
            # Token can be passed as query param (legacy) or in the
            # Sec-WebSocket-Protocol header (secure, never logged in URLs).
            tok = token or websocket.headers.get("sec-websocket-protocol", "").removeprefix("Bearer ").strip()
            tok = self._effective_token(getattr(websocket, "client", None), tok)
            if not _valid(tok):
                await websocket.close(code=4001)
                return
            await websocket.accept()
            self._clients.add(websocket)
            replay = self._history[-50:]
            for entry in replay:
                try:
                    await websocket.send_json(entry)
                except Exception:
                    break
            try:
                await websocket.send_json({"type": "sync", "replayed": len(replay)})
            except Exception:
                pass
            try:
                while True:
                    data = await websocket.receive_json()
                    if data.get("type") == "command":
                        enc = data.get("enc", "")
                        t   = self._decrypt(tok, enc) if enc else (data.get("text") or "").strip()
                        if t:
                            await self._command_queue.put(t)
                            if self._wake_callback:
                                self._wake_callback()
            except WebSocketDisconnect:
                pass
            finally:
                self._clients.discard(websocket)

        return app

    # ── serve ─────────────────────────────────────────────────────────────

    async def _serve_redirector(self) -> None:
        """A plain-HTTP listener whose only job is to send people to HTTPS.

        THE PROBLEM THIS SOLVES, WHICH LOOKED LIKE THE SERVER BEING DOWN
            Type `192.168.1.108:8000` into a phone browser and it tries HTTP.
            The TLS server accepts the connection, finds no handshake and
            closes it — which Chrome reports as "This site can't be reached,
            192.168.1.108 refused to connect". The server is running perfectly
            and the user is told it is off.

            The port that used to sit here was a SECOND HTTPS server, added on
            the belief that browsers upgrade a bare `ip:port` to https. Some
            do. Android Chrome does not, so the second port had exactly the
            same failure as the first.

        So this speaks HTTP, and answers everything with a redirect to the same
        path on the HTTPS port. Typing the address by hand now works, which is
        what people do when a QR code is inconvenient.
        """
        from fastapi.responses import RedirectResponse

        bounce = FastAPI(docs_url=None, redoc_url=None)

        @bounce.get("/{path:path}")
        async def _to_https(path: str, request: Request):
            query = f"?{request.url.query}" if request.url.query else ""
            return RedirectResponse(
                f"https://{self._ip}:{SECURE_PORT}/{path}{query}",
                status_code=307)

        cfg = uvicorn.Config(bounce, host=self._bind, port=PORT,
                             log_level="warning")
        print(f"[Dashboard] Type by hand:  {self._ip}:{PORT}  "
              f"(sends you to the secure page)")
        await uvicorn.Server(cfg).serve()

    async def serve(self) -> None:
        if not _DEPS_OK:
            print("[Dashboard] fastapi/uvicorn not installed — dashboard disabled.")
            print("[Dashboard] Run:  pip install fastapi 'uvicorn[standard]' cryptography")
            return

        # Startup only CHECKS — see report_network_access for why it never
        # asks for administrator rights here. In a thread: reading the
        # firewall rules takes about a second.
        asyncio.get_running_loop().run_in_executor(
            None, report_network_access, PORT, SECURE_PORT)

        # Only make a certificate if HTTPS was actually asked for. Generating
        # one nobody uses just leaves a private key on disk.
        try:
            import json as _json
            with open(BASE_DIR / "config" / "api_keys.json", "r",
                      encoding="utf-8") as f:
                if _json.load(f).get("dashboard_https"):
                    _ensure_certs()
        except Exception:
            pass

        use_ssl  = self._ssl_enabled()
        ssl_key  = BASE_DIR / "config" / "certs" / "jarvis.key"
        ssl_cert = BASE_DIR / "config" / "certs" / "jarvis.crt"

        # TLS IS WANTED, BUT NOT AT THE COST OF NOT STARTING.
        #
        # An earlier version returned here when certificates could not be made,
        # on the argument that serving a remote-control channel in clear is a
        # different product. The argument is right and the behaviour was wrong:
        # a dashboard that does not start is not more secure, it is absent, and
        # the user is left with "refused to connect" and nothing to act on.
        #
        # So: HTTPS whenever it can be had — which is almost always, since the
        # certificate is generated locally on first run — and plain HTTP with a
        # loud, repeated warning when it cannot. The page keeps working either
        # way; without a secure context it simply cannot encrypt, and it says
        # so on screen rather than pretending.
        if use_ssl:
            asyncio.create_task(self._serve_redirector())
        else:
            print("[Dashboard] Plain HTTP on your local network. Commands are "
                  "not encrypted; the pairing key still gates access.")
            print('[Dashboard] For HTTPS set "dashboard_https": true in '
                  'config/api_keys.json (your phone will ask you to trust the '
                  'certificate once).')

        cfg = uvicorn.Config(
            self.app, host=self._bind,
            port=SECURE_PORT if use_ssl else PORT, log_level="warning",
            **({"ssl_keyfile": str(ssl_key), "ssl_certfile": str(ssl_cert)}
               if use_ssl else {}),
        )

        # CAN THIS PORT ACTUALLY BE TAKEN?
        #
        # uvicorn raises when the port is busy, and under pythonw.exe there is
        # no console for that to be seen in — so a second JARVIS, or anything
        # else already on 8000, produced a dashboard that was silently dead
        # while the HUD went on showing a QR code pointing at it. The phone
        # then reports ERR_CONNECTION_REFUSED, which is true and impossible to
        # act on.
        # ── Probe BOTH listener ports before starting any server ───────────
        # If either port is busy, report accurately instead of starting one
        # server and letting the other fail silently (the redirector's bind
        # failure was previously invisible, leaving the dashboard seemingly
        # running while port 8000 was dead).
        import socket as _socket
        _probe_ports = [PORT]  # redirector port (HTTP → HTTPS bounce)
        if use_ssl:
            _probe_ports.append(SECURE_PORT)
        else:
            _probe_ports.append(PORT)
        _probe_ports = list(dict.fromkeys(_probe_ports))  # dedupe, preserve order

        for _pport in _probe_ports:
            _probe = _socket.socket()
            try:
                _probe.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
                _probe.bind((self._bind, _pport))
            except OSError as exc:
                _probe.close()
                self._bind_error = (
                    f"port {_pport} is already in use — another copy of "
                    f"JARVIS is probably running. Close it and restart, or "
                    f"the phone dashboard will stay unreachable "
                    f"({exc.__class__.__name__})")
                print(f"[Dashboard] {self._bind_error}")
                return
            _probe.close()

        print(f"[Dashboard] {self.get_url()}")
        print("[Dashboard] Press 'Remote Control' in JARVIS UI to get the QR code.")
        await uvicorn.Server(cfg).serve()
