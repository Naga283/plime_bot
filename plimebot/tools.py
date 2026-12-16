import subprocess
import time
from pathlib import Path

from plimebot import config, security, services
from plimebot.state import state


def safe_path(relative_path: str) -> Path:
    target = (state.workspace / relative_path).resolve()
    if not target.is_relative_to(state.workspace):
        raise ValueError("Access denied: path is outside the workspace.")
    return target


def list_files(subdir: str = ".") -> str:
    """List files in the workspace or a subdirectory."""
    config.logger.info("Tool list_files(%s)", subdir)
    state.notify_progress(f"Listing files in {subdir}...")
    folder = safe_path(subdir)
    if not folder.exists():
        return f"Directory not found: {subdir}"
    files = [
        str(p.relative_to(state.workspace))
        for p in folder.rglob("*")
        if p.is_file() and ".git" not in p.parts and "node_modules" not in p.parts
    ]
    return "\n".join(files[:100]) or "No files found."


def read_file(relative_path: str) -> str:
    """Read the text content of a file in the workspace."""
    config.logger.info("Tool read_file(%s)", relative_path)
    state.notify_progress(f"Reading {relative_path}...")
    target = safe_path(relative_path)
    if not target.exists():
        return f"File not found: {relative_path}"
    return target.read_text(encoding="utf-8")


def write_file(relative_path: str, content: str) -> str:
    """Create or overwrite a file in the workspace with the given content."""
    if state.safe_mode:
        return "Blocked: Safe mode (read-only) is enabled. Send /safemode to disable."
    config.logger.info("Tool write_file(%s) [%d chars]", relative_path, len(content))
    state.notify_progress(f"Writing {relative_path}...")
    target = safe_path(relative_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"Successfully wrote {relative_path}"


def edit_file(relative_path: str, old_text: str, new_text: str) -> str:
    """Replace an exact snippet in an existing workspace file without rewriting the whole file."""
    if state.safe_mode:
        return "Blocked: Safe mode (read-only) is enabled. Send /safemode to disable."
    config.logger.info("Tool edit_file(%s)", relative_path)
    state.notify_progress(f"Editing {relative_path}...")
    target = safe_path(relative_path)
    if not target.is_file():
        return f"File not found: {relative_path}"
    content = target.read_text(encoding="utf-8")
    count = content.count(old_text)
    if count == 0:
        return "Error: old_text not found in file. Use read_file to inspect exact text."
    if count > 1:
        return f"Error: old_text matched {count} times; provide more surrounding lines to make it unique."
    target.write_text(content.replace(old_text, new_text, 1), encoding="utf-8")
    return f"Successfully edited {relative_path}"


RISKY_PATTERNS = (
    "rm -rf",
    "rm -fr",
    "rmdir /s",
    "del /s",
    "del /f",
    "format ",
    "git reset --hard",
    "git clean -fd",
    "drop database",
    "drop table",
    "taskkill",
    "stop-process",
)


def run_terminal(command: str) -> str:
    """Run a short terminal command inside the workspace (e.g., npm install, flutter pub get, pytest, git status). Do NOT use this for long-running dev servers; use start_preview instead."""
    if state.safe_mode:
        return "Blocked: Safe mode (read-only) is enabled. Send /safemode to disable."
    config.logger.info("Tool run_terminal(%s)", command)
    state.notify_progress(f"Running: {command[:60]}...")
    lower_cmd = command.lower()
    if any(tok in lower_cmd for tok in ("taskkill", "stop-process")) and "python" in lower_cmd:
        return (
            "Blocked: Killing python.exe by image name would terminate Plimebot itself. "
            "Use /stop or kill only a specific non-bot PID."
        )
    if any(tok in lower_cmd for tok in ("run dev", "npm start", "vite", "next dev", "flutter run", "nodemon")):
        return (
            "Error: Do not run a dev server with run_terminal (it blocks until timeout). "
            "Use start_preview(port, command) instead."
        )
    if any(pat in lower_cmd for pat in RISKY_PATTERNS):
        if state.confirm_command:
            state.notify_progress("Waiting for confirmation in Telegram...")
            if not state.confirm_command(command):
                return "Cancelled: User denied or timed out confirming the risky command."
        else:
            return "Blocked: Risky command requires interactive user confirmation."
    start = time.monotonic()
    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=state.workspace,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        elapsed = time.monotonic() - start
        config.logger.info("Tool run_terminal finished (exit %d in %.1fs)", result.returncode, elapsed)
        output = security.redact_secrets((result.stdout + "\n" + result.stderr).strip())
        if len(output) > 4000:
            output = output[-4000:]
        return f"Exit code: {result.returncode}\n{output or '(No output)'}"
    except subprocess.TimeoutExpired:
        config.logger.warning("Tool run_terminal timed out after 60s: %s", command)
        return "Error: Command timed out after 60 seconds. Use non-interactive flags (-y/--yes) or start_preview for dev servers."


def start_preview(port: int, command: str) -> str:
    """Start a long-running web or Flutter dev server on the given port and expose it via ngrok."""
    if state.safe_mode:
        return "Blocked: Safe mode (read-only) is enabled. Send /safemode to disable."
    config.logger.info("Tool start_preview(%d, %s)", port, command)
    state.notify_progress(f"Starting preview on port {port}...")

    if state.active_process and state.active_process.poll() is None:
        return f"A process is already running ({state.active_cmd_label}). Tell the user to send /stop first."

    try:
        url = services.start_preview_process(port, command, f"preview:{port} {command}")
        return f"Dev server started on port {port}. Live ngrok URL: {url}"
    except RuntimeError as exc:
        return str(exc)
