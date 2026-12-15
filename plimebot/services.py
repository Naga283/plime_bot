import ctypes
import html
import os
import subprocess
import threading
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


def start_preview_process(port: int, command: str, label: str) -> str:
    """Spawn a background preview server on 127.0.0.1:<port> and expose it via ngrok."""
    state.active_process = subprocess.Popen(
        command,
        shell=True,
        cwd=state.workspace,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    tunnel = ngrok.connect(f"http://127.0.0.1:{port}", "http")
    state.active_tunnel_url = tunnel.public_url
    state.active_cmd_label = label

    def _drain(proc: subprocess.Popen) -> None:
        if proc.stdout:
            for line in proc.stdout:
                text = line.rstrip()
                if text:
                    config.logger.info("[preview] %s", text)

    threading.Thread(target=_drain, args=(state.active_process,), daemon=True).start()
    return state.active_tunnel_url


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
    if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)):
        ac = "Plugged in" if power.ACLineStatus == 1 else "On battery"
        pct = f", {power.BatteryLifePercent}%" if 0 <= power.BatteryLifePercent <= 100 else ""
        return f"{lock_state} | {ac}{pct}"
    return lock_state
