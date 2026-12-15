import ctypes
import html
import os
import subprocess
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from pyngrok import ngrok

from plimebot import config
from plimebot.state import state


def get_workspaces() -> list[Path]:
    """List project subdirectories inside PROJECTS_ROOT."""
    if not config.PROJECTS_ROOT.exists():
        return []
    return sorted(
        [p for p in config.PROJECTS_ROOT.iterdir() if p.is_dir() and not p.name.startswith(".")],
        key=lambda p: p.name.lower(),
    )


def kill_process_tree(proc: subprocess.Popen) -> None:
    """Kill a process and all its child processes."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        proc.terminate()


def close_active_tunnel() -> None:
    """Disconnect the active ngrok tunnel if one is open."""
    if state.active_tunnel_url:
        try:
            ngrok.disconnect(state.active_tunnel_url)
        except Exception:
            config.logger.exception("Failed to disconnect ngrok tunnel")
        state.active_tunnel_url = None


def _prepare_preview_command(port: int, command: str) -> str:
    """Auto-append Flutter web-server flags when 'flutter run' is passed without them."""
    stripped = command.strip()
    lower = stripped.lower()
    if lower.startswith("flutter run") and "--web-port" not in lower:
        extra = f"--web-port {port} --web-hostname 0.0.0.0"
        if " -d " not in lower and "--device-id" not in lower:
            extra = f"-d web-server {extra}"
        return f"{stripped} {extra}"
    return command


def start_preview_process(
    port: int, command: str, label: str, name: str | None = None
) -> str:
    """Spawn a background preview server on 127.0.0.1:<port> and expose it via ngrok."""
    cmd = _prepare_preview_command(port, command)
    proc = subprocess.Popen(
        cmd,
        shell=True,
        cwd=state.workspace,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    recent_output: deque[str] = deque(maxlen=25)
    state.preview_recent_output.clear()

    def _drain(p: subprocess.Popen) -> None:
        if p.stdout:
            for line in p.stdout:
                text = line.rstrip()
                if text:
                    recent_output.append(text)
                    state.preview_recent_output.append(text)
                    config.logger.info("[preview] %s", text)

    threading.Thread(target=_drain, args=(proc,), daemon=True).start()

    time.sleep(1.5)
    if proc.poll() is not None:
        details = "\n".join(recent_output)[-1500:] or f"Exited with code {proc.returncode}."
        raise RuntimeError(f"Preview server failed to start:\n{details}")

    tunnel = ngrok.connect(f"http://127.0.0.1:{port}", "http")
    url = tunnel.public_url
    key = name or f"p{port}"
    state.previews[key] = {
        "name": key,
        "port": port,
        "cmd": cmd,
        "label": label,
        "proc": proc,
        "url": url,
        "recent": recent_output,
    }
    state.active_process = proc
    state.active_tunnel_url = url
    state.active_cmd_label = label
    return url


def stop_preview_by_name(name: str) -> bool:
    """Stop a specific named preview and disconnect its tunnel."""
    entry = state.previews.pop(name, None)
    if not entry:
        return False
    proc = entry.get("proc")
    if proc and proc.poll() is None:
        kill_process_tree(proc)
    url = entry.get("url")
    if url:
        try:
            ngrok.disconnect(url)
        except Exception:
            pass
    if state.active_process is proc:
        state.active_process = None
        state.active_tunnel_url = None
        state.active_cmd_label = None
    return True


def get_system_stats() -> dict[str, str]:
    """Return CPU, RAM, and disk usage summary."""
    import shutil

    disk_lines = []
    for drive in ("C:\\", "D:\\"):
        if Path(drive).exists():
            usage = shutil.disk_usage(drive)
            free_gb = usage.free / (1024**3)
            total_gb = usage.total / (1024**3)
            disk_lines.append(f"{drive[0]}: {free_gb:.1f}/{total_gb:.0f} GB free")

    mem_str = "N/A"
    if os.name == "nt":
        class _MemStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        mem = _MemStatus(dwLength=ctypes.sizeof(_MemStatus))
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            used_gb = (mem.ullTotalPhys - mem.ullAvailPhys) / (1024**3)
            tot_gb = mem.ullTotalPhys / (1024**3)
            mem_str = f"{used_gb:.1f}/{tot_gb:.1f} GB ({mem.dwMemoryLoad}%)"

    return {
        "ram": mem_str,
        "disk": " | ".join(disk_lines) or "N/A",
    }


def send_preview_input(text: str) -> str:
    """Send input (e.g. 'r' or 'R' for Flutter hot reload/restart) to the active Flutter/preview process."""
    proc = None
    for entry in reversed(list(state.previews.values())):
        p = entry.get("proc")
        if p and p.poll() is None and "flutter" in entry.get("cmd", "").lower():
            proc = p
            break
    if proc is None:
        proc = state.active_process
    if not proc or proc.poll() is not None:
        return "No active preview process is running."
    if not proc.stdin:
        return "Active preview process does not accept stdin."
    try:
        proc.stdin.write(text)
        proc.stdin.flush()
        return f"Sent '{text}' to active process."
    except Exception as exc:
        return f"Failed to send input: {exc}"


def start_log_server(output_lines: list[str], server_state: dict) -> tuple[ThreadingHTTPServer, int]:
    """Start a local HTTP server streaming live terminal output."""

    class LogHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/raw":
                body = "".join(output_lines).encode("utf-8", errors="replace")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)
                return

            status = html.escape(server_state["status"])
            cmd = html.escape(server_state["cmd"])
            page = f"""<!doctype html>
<html>
<head>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Terminal Output</title>
  <style>
    body {{ font-family: monospace; background: #111; color: #eee; padding: 16px; margin: 0; }}
    .bar {{ margin-bottom: 12px; padding: 8px 12px; background: #222; border-radius: 6px; }}
    pre {{ white-space: pre-wrap; word-break: break-word; line-height: 1.4; }}
  </style>
</head>
<body>
  <div class="bar"><b>$ {cmd}</b> &mdash; <span id="st">{status}</span></div>
  <pre id="out">Loading...</pre>
  <script>
    async function poll() {{
      try {{
        const r = await fetch('/raw');
        document.getElementById('out').textContent = await r.text();
        window.scrollTo(0, document.body.scrollHeight);
      }} catch (e) {{}}
    }}
    poll();
    setInterval(poll, 1000);
  </script>
</body>
</html>""".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), LogHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, port


def format_uptime(seconds: float) -> str:
    """Format elapsed seconds into a human-readable uptime string."""
    total = int(seconds)
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours or parts:
        parts.append(f"{hours}h")
    if minutes or parts:
        parts.append(f"{minutes}m")
    parts.append(f"{secs}s")
    return " ".join(parts)


def get_battery_info() -> tuple[bool, int] | None:
    """Return (is_plugged_in, battery_percent) on Windows, or None if unavailable."""
    if os.name != "nt":
        return None

    class _SystemPowerStatus(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", ctypes.c_byte),
            ("BatteryFlag", ctypes.c_byte),
            ("BatteryLifePercent", ctypes.c_byte),
            ("SystemStatusFlag", ctypes.c_byte),
            ("BatteryLifeTime", ctypes.c_ulong),
            ("BatteryFullLifeTime", ctypes.c_ulong),
        ]

    power = _SystemPowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)):
        return None
    if not (0 <= power.BatteryLifePercent <= 100):
        return None
    return (power.ACLineStatus == 1, int(power.BatteryLifePercent))


def get_laptop_state() -> str:
    """Return Windows session lock state and power/battery status."""
    if os.name != "nt":
        return "Awake"

    user32 = ctypes.windll.user32
    desktop = user32.OpenInputDesktop(0, False, 0)
    if desktop:
        user32.CloseDesktop(desktop)
        lock_state = "Awake (Unlocked)"
    else:
        lock_state = "Awake (Locked)"

    battery = get_battery_info()
    if battery is not None:
        plugged, pct = battery
        ac = "Plugged in" if plugged else "On battery"
        return f"{lock_state} | {ac}, {pct}%"
    return lock_state
