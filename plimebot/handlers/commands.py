import asyncio
import subprocess
import time
from collections import deque
from pathlib import Path

from pyngrok import ngrok
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from plimebot import agent, config, services
from plimebot.state import state


async def handle_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    help_text = (
        "Antigravity Bridge Commands:\n\n"
        "- Send any message: Ask Gemini to read/edit workspace code\n"
        "- /newproject: Wizard to create a new project from templates\n"
        "- /workspace [num|name|path]: Tap a button or pass name/number/path to switch project\n"
        "- /run <cmd>: Run a command with live ngrok log viewer\n"
        "- /preview <port> <cmd>: Start Web/Flutter dev server & get live UI link\n"
        "- /apk [debug|release]: Build Flutter APK and send it here\n"
        "- /stop: Stop active command/preview and close ngrok\n"
        "- /status: Check laptop state, uptime, workspace, and active process\n"
        "- /logs [n]: View last n log lines (default 20)\n"
        "- /reset: Clear Gemini chat memory"
    )
    await update.message.reply_text(help_text)


async def handle_workspace(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    projects = services.get_workspaces()
    if not projects:
        await update.message.reply_text(f"No project folders found in {config.PROJECTS_ROOT}")
        return

    if not context.args:
        keyboard = []
        for idx, proj in enumerate(projects):
            label = f"[Active] {proj.name}" if proj.resolve() == state.workspace else proj.name
            keyboard.append([InlineKeyboardButton(label, callback_data=f"ws:{idx}")])
        await update.message.reply_text(
            f"Select a project in {config.PROJECTS_ROOT}:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return

    if state.active_process and state.active_process.poll() is None:
        await update.message.reply_text("Stop the running process (/stop) before switching workspaces.")
        return

    choice = " ".join(context.args).strip()
    target: Path | None = None

    if choice.isdigit():
        idx = int(choice) - 1
        if 0 <= idx < len(projects):
            target = projects[idx].resolve()
    else:
        for proj in projects:
            if proj.name.lower() == choice.lower():
                target = proj.resolve()
                break
        if target is None:
            candidate = Path(choice)
            resolved = (
                candidate if candidate.is_absolute() else (config.PROJECTS_ROOT / candidate)
            ).resolve()
            if resolved.is_dir():
                target = resolved

    if not target or not target.is_relative_to(config.PROJECTS_ROOT):
        await update.message.reply_text(
            f"Workspace '{choice}' not found inside {config.PROJECTS_ROOT}. Send /workspace to see the list."
        )
        return

    async with state.chat_lock:
        state.workspace = target
        agent.reset_chat()

    config.logger.info("Switched workspace to: %s", state.workspace)
    await update.message.reply_text(
        f"Switched workspace to: {state.workspace.name}\nPath: {state.workspace}\n(Chat memory reset for the new project.)"
    )


async def handle_workspace_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return

    await query.answer()

    if state.active_process and state.active_process.poll() is None:
        await query.edit_message_text("Stop the running process (/stop) before switching workspaces.")
        return

    data = query.data or ""
    if not data.startswith("ws:"):
        return

    projects = services.get_workspaces()
    try:
        idx = int(data.split(":", 1)[1])
        target = projects[idx].resolve()
    except (ValueError, IndexError):
        await query.edit_message_text("Project list changed. Send /workspace again.")
        return

    async with state.chat_lock:
        state.workspace = target
        agent.reset_chat()

    config.logger.info("Switched workspace via button to: %s", state.workspace)
    await query.edit_message_text(
        f"Switched workspace to: {state.workspace.name}\nPath: {state.workspace}\n(Chat memory reset for the new project.)"
    )


async def handle_run(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    if not context.args:
        await update.message.reply_text("Usage: /run <command>\nExample: /run python main.py")
        return

    if state.active_process and state.active_process.poll() is None:
        await update.message.reply_text("A process is already running. Send /stop first.")
        return

    cmd = " ".join(context.args)
    config.logger.info("Running command: %s", cmd)

    output_lines: list[str] = []
    server_state = {"cmd": cmd, "status": "Running..."}
    server, port = services.start_log_server(output_lines, server_state)
    tunnel = ngrok.connect(port, "http")
    state.active_tunnel_url = tunnel.public_url
    state.active_cmd_label = f"/run {cmd}"

    await update.message.reply_text(
        f"Running: `{cmd}`\nLive logs: {state.active_tunnel_url}\n(Auto-closes when finished. Send /stop to kill.)",
        parse_mode="Markdown",
    )

    def _execute() -> int:
        try:
            state.active_process = subprocess.Popen(
                cmd,
                shell=True,
                cwd=state.workspace,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            assert state.active_process.stdout is not None
            for line in state.active_process.stdout:
                output_lines.append(line)
            return state.active_process.wait()
        finally:
            state.active_process = None

    try:
        exit_code = await asyncio.to_thread(_execute)
        server_state["status"] = f"Finished (exit code {exit_code})"
    finally:
        services.close_active_tunnel()
        state.active_cmd_label = None
        server.shutdown()
        server.server_close()

    tail = "".join(output_lines[-25:]).strip() or "(No output)"
    if len(tail) > 3500:
        tail = tail[-3500:]
    await update.message.reply_text(
        f"Command finished (exit code {exit_code}). Ngrok closed.\n\nLast output:\n{tail}"
    )


async def handle_preview(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    if not context.args or len(context.args) < 2 or not context.args[0].isdigit():
        await update.message.reply_text(
            "Usage: /preview <port> <command>\n"
            "Web example: /preview 5173 npm run dev\n"
            "Flutter example: /preview 8080 flutter run -d web-server --web-port 8080 --web-hostname 0.0.0.0"
        )
        return

    if state.active_process and state.active_process.poll() is None:
        await update.message.reply_text("A process is already running. Send /stop first.")
        return

    port = int(context.args[0])
    cmd = " ".join(context.args[1:])
    config.logger.info("Starting preview on port %d: %s", port, cmd)

    url = services.start_preview_process(port, cmd, f"/preview {port} {cmd}")

    await update.message.reply_text(
        f"Preview started on port {port}.\n"
        f"Live UI: {url}\n"
        f"(Give the dev server a few seconds to compile. Send /stop when done.)"
    )


async def handle_apk(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    mode = "release" if (context.args and context.args[0].lower() == "release") else "debug"
    cmd = f"flutter build apk --{mode}"
    apk_path = state.workspace / "build" / "app" / "outputs" / "flutter-apk" / f"app-{mode}.apk"

    config.logger.info("Building Flutter APK (%s)...", mode)
    await update.message.reply_text(f"Building Flutter {mode} APK... This may take 1-3 minutes.")

    def _build() -> subprocess.CompletedProcess:
        return subprocess.run(
            cmd,
            shell=True,
            cwd=state.workspace,
            capture_output=True,
            text=True,
        )

    result = await asyncio.to_thread(_build)
    if result.returncode != 0 or not apk_path.exists():
        err = (result.stderr or result.stdout or "Build failed.")[-3000:]
        config.logger.error("APK build failed: %s", err)
        await update.message.reply_text(f"APK build failed:\n{err}")
        return

    size_bytes = apk_path.stat().st_size
    size_mb = size_bytes / (1024 * 1024)
    if size_bytes > config.TELEGRAM_MAX_UPLOAD_BYTES:
        await update.message.reply_text(
            f"Built {apk_path.name} ({size_mb:.1f} MB), which exceeds Telegram's 50 MB upload limit.\n"
            f"Try `/apk release` for a smaller build.",
            parse_mode="Markdown",
        )
        return

    await update.message.reply_text(f"Build succeeded ({size_mb:.1f} MB). Uploading APK...")
    with apk_path.open("rb") as apk_file:
        await update.message.reply_document(
            document=apk_file,
            filename=apk_path.name,
            caption=f"Flutter {mode} APK ready to install.",
        )


async def handle_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    stopped_anything = False
    if state.active_process and state.active_process.poll() is None:
        services.kill_process_tree(state.active_process)
        state.active_process = None
        stopped_anything = True

    if state.active_tunnel_url:
        services.close_active_tunnel()
        stopped_anything = True

    state.active_cmd_label = None
    if stopped_anything:
        config.logger.info("Stopped active process and closed ngrok via /stop.")
        await update.message.reply_text("Process terminated and ngrok tunnel closed.")
    else:
        await update.message.reply_text("No active process or tunnel is running.")


async def handle_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    async with state.chat_lock:
        agent.reset_chat()

    config.logger.info("Chat session reset by user.")
    await update.message.reply_text("Chat memory cleared. Starting a fresh session.")


async def handle_logs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    if not config.LOG_FILE.exists():
        await update.message.reply_text("Log file not found yet.")
        return

    lines_requested = 20
    if context.args and context.args[0].isdigit():
        lines_requested = min(int(context.args[0]), 100)

    with config.LOG_FILE.open("r", encoding="utf-8", errors="replace") as f:
        recent_lines = "".join(deque(f, maxlen=lines_requested)).strip()

    if not recent_lines:
        await update.message.reply_text("Log file is empty.")
        return

    if len(recent_lines) > 4000:
        recent_lines = recent_lines[-4000:]

    await update.message.reply_text(recent_lines)


async def handle_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    uptime = services.format_uptime(time.monotonic() - config.START_TIME)
    workspace_ok = "OK" if state.workspace.exists() else "MISSING"
    running = (
        state.active_cmd_label
        if (state.active_process and state.active_process.poll() is None)
        else "None"
    )
    laptop_state = services.get_laptop_state()

    status_text = (
        f"Status: Online\n"
        f"Laptop: {laptop_state}\n"
        f"Model: {config.MODEL}\n"
        f"Workspace: {state.workspace} ({workspace_ok})\n"
        f"Active Process: {running}\n"
        f"Active Ngrok URL: {state.active_tunnel_url or 'None'}\n"
        f"Uptime: {uptime}"
    )
    await update.message.reply_text(status_text)
