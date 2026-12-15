import asyncio
import ctypes
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections import deque
from pathlib import Path

from telegram import Update
from telegram.ext import ContextTypes

from plimebot import agent, config, security, services
from plimebot.state import state


async def handle_safemode(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    state.safe_mode = not state.safe_mode
    label = "ON (read-only: write_file, run_terminal, start_preview blocked)" if state.safe_mode else "OFF (normal)"
    await update.message.reply_text(f"Safe Mode: {label}")


async def handle_lock(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if os.name != "nt":
        await update.message.reply_text("/lock is only supported on Windows.")
        return
    ctypes.windll.user32.LockWorkStation()
    await update.message.reply_text("Workstation locked.")


async def handle_setenv(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    raw = " ".join(context.args).strip() if context.args else ""
    if "=" not in raw:
        await update.message.reply_text("Usage: /setenv KEY=VALUE (updates active workspace .env)")
        return

    key, value = raw.split("=", 1)
    key = key.strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        await update.message.reply_text("Invalid env key name.")
        return

    env_path = state.workspace / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    replaced = False
    new_lines = []
    for line in lines:
        if line.startswith(f"{key}="):
            new_lines.append(f"{key}={value}")
            replaced = True
        else:
            new_lines.append(line)
    if not replaced:
        new_lines.append(f"{key}={value}")
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")

    try:
        await update.message.delete()
    except Exception:
        pass
    await update.effective_chat.send_message(
        f"Saved `{key}` in `{env_path.name}` (secret message deleted).",
        parse_mode="Markdown",
    )


async def handle_ports(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    cmd = "netstat -ano -p TCP" if os.name == "nt" else "ss -tulpn"
    result = await asyncio.to_thread(
        subprocess.run, cmd, shell=True, capture_output=True, text=True, timeout=10
    )
    lines = [
        line.strip()
        for line in (result.stdout or "").splitlines()
        if "LISTENING" in line or "LISTEN" in line
    ]
    if not lines:
        await update.message.reply_text("No listening TCP ports found.")
        return
    await update.message.reply_text("\n".join(lines[:30]))


async def handle_killport(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /killport <port>")
        return

    port = context.args[0]
    if os.name != "nt":
        await update.message.reply_text("/killport is currently Windows-only.")
        return

    result = await asyncio.to_thread(
        subprocess.run, "netstat -ano -p TCP", shell=True, capture_output=True, text=True, timeout=10
    )
    pids: set[str] = set()
    for line in (result.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 5 and "LISTENING" in line and parts[1].endswith(f":{port}"):
            if parts[-1].isdigit() and parts[-1] != "0":
                pids.add(parts[-1])

    if not pids:
        await update.message.reply_text(f"No listening process found on port {port}.")
        return

    for pid in pids:
        await asyncio.to_thread(
            subprocess.run, ["taskkill", "/F", "/T", "/PID", pid], capture_output=True
        )
    await update.message.reply_text(f"Killed PID(s) {', '.join(sorted(pids))} on port {port}.")


async def handle_bg(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: /bg <command>")
        return

    cmd = " ".join(context.args)
    job_id = uuid.uuid4().hex[:6]
    tail: deque[str] = deque(maxlen=25)
    job = {
        "id": job_id,
        "cmd": cmd,
        "proc": None,
        "status": "running",
        "started": time.monotonic(),
        "tail": tail,
    }
    state.jobs[job_id] = job
    await update.message.reply_text(f"Started background job `{job_id}`: `{cmd}`", parse_mode="Markdown")

    async def _runner() -> None:
        def _exec() -> int:
            proc = subprocess.Popen(
                cmd,
                shell=True,
                cwd=state.workspace,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            job["proc"] = proc
            if proc.stdout:
                for line in proc.stdout:
                    tail.append(line.rstrip())
            return proc.wait()

        code = await asyncio.to_thread(_exec)
        job["status"] = f"exit {code}"
        elapsed = services.format_uptime(time.monotonic() - job["started"])
        summary = security.redact_secrets("\n".join(tail)[-3000:]) or "(No output)"
        await update.get_bot().send_message(
            chat_id=config.ALLOWED_USER_ID,
            text=f"Job `{job_id}` finished (exit {code}, {elapsed}):\n{summary}",
            parse_mode="Markdown",
        )

    asyncio.create_task(_runner())


async def handle_jobs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not state.jobs:
        await update.message.reply_text("No background jobs recorded.")
        return

    lines = []
    for jid, job in list(state.jobs.items())[-10:]:
        elapsed = services.format_uptime(time.monotonic() - job["started"])
        lines.append(f"- `{jid}` [{job['status']}, {elapsed}]: `{job['cmd'][:50]}`")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def handle_kill(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: /kill <job_id>")
        return
    jid = context.args[0].strip()
    job = state.jobs.get(jid)
    if not job or not job.get("proc") or job["proc"].poll() is not None:
        await update.message.reply_text(f"Job '{jid}' is not running.")
        return
    services.kill_process_tree(job["proc"])
    job["status"] = "killed"
    await update.message.reply_text(f"Killed job `{jid}`.", parse_mode="Markdown")


async def handle_autofix(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if state.safe_mode:
        await update.message.reply_text("Safe Mode is ON. Send /safemode to disable before /autofix.")
        return
    if not context.args:
        await update.message.reply_text("Usage: /autofix <test_or_build_cmd>\nExample: /autofix pytest")
        return

    cmd = " ".join(context.args)
    status_msg = await update.message.reply_text(f"Auto-fix loop started for: `{cmd}`", parse_mode="Markdown")

    for attempt in range(1, 4):
        await status_msg.edit_text(f"Auto-fix round {attempt}/3: running `{cmd}`...", parse_mode="Markdown")
        res = await asyncio.to_thread(
            subprocess.run,
            cmd,
            shell=True,
            cwd=state.workspace,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if res.returncode == 0:
            await status_msg.edit_text(f"Auto-fix passed on round {attempt}/3!")
            return

        err_out = security.redact_secrets((res.stdout + "\n" + res.stderr).strip())[-3000:]
        await status_msg.edit_text(f"Round {attempt}/3 failed (exit {res.returncode}). Asking Gemini to fix...")
        async with state.chat_lock:
            fix_reply = await asyncio.to_thread(
                agent.run_agent,
                f"Command `{cmd}` failed with exit code {res.returncode}. Fix the issue in the workspace.\n\nOutput:\n{err_out}",
            )
        await update.message.reply_text(f"Round {attempt} fix:\n{fix_reply[:3500]}")

    await status_msg.edit_text(f"Auto-fix finished 3 rounds; `{cmd}` still failing.", parse_mode="Markdown")


def _find_headless_browser() -> str | None:
    for candidate in (
        shutil.which("msedge"),
        shutil.which("chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    return None


async def handle_webshot(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: /webshot <port_or_url>\nExample: /webshot 5173")
        return

    arg = context.args[0].strip()
    target_url = f"http://127.0.0.1:{arg}" if arg.isdigit() else arg
    browser = _find_headless_browser()
    if not browser:
        await update.message.reply_text("No Edge/Chrome browser found for headless screenshots.")
        return

    await update.message.reply_text(f"Capturing {target_url}...")
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        shot_path = Path(tmp.name)

    try:
        res = await asyncio.to_thread(
            subprocess.run,
            [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--virtual-time-budget=3000",
                f"--screenshot={shot_path}",
                "--window-size=1280,800",
                target_url,
            ],
            capture_output=True,
            text=True,
            timeout=25,
        )
        if res.returncode != 0 or not shot_path.exists() or shot_path.stat().st_size == 0:
            await update.message.reply_text(f"Webshot failed: {(res.stderr or 'No image produced')[:500]}")
            return
        with shot_path.open("rb") as f:
            await update.message.reply_photo(photo=f, caption=f"Webshot: {target_url}")
    finally:
        shot_path.unlink(missing_ok=True)
