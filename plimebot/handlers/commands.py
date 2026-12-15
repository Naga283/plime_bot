import asyncio
import io
import subprocess
import time
from collections import deque
from pathlib import Path

from pyngrok import ngrok
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from plimebot import agent, config, security, services, tools
from plimebot.state import state


async def handle_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    help_text = (
        "Antigravity Bridge Commands:\n\n"
        "- Send text or a screenshot: Ask Gemini to read/edit workspace code\n"
        "- /newproject: Wizard to create a new project from templates\n"
        "- /workspace [num|name|path]: Switch active project\n"
        "- /model [name]: Switch Gemini model without restarting\n"
        "- /run <cmd>: Run a command with live ngrok log viewer\n"
        "- /preview <port> <cmd>: Start Web/Flutter dev server & get live UI link\n"
        "- /r or /R (/hotrestart): Flutter hot reload / hot restart\n"
        "- /apk [debug|release]: Build split-ABI Flutter APK and send it here\n"
        "- /screenshot: Capture Android emulator/device screen via ADB\n"
        "- /diff: Show uncommitted git diff in workspace\n"
        "- /commit [msg]: Stage all and commit changes\n"
        "- /push: Push current branch to remote\n"
        "- /branch [name]: List branches or switch/create a branch\n"
        "- /undo: Discard uncommitted git changes (with confirmation)\n"
        "- /getfile <path>: Download a file from the workspace\n"
        "- /stop: Stop active command/preview and close ngrok\n"
        "- /status: Check laptop state, uptime, workspace, and active process\n"
        "- /logs [n]: View last n log lines (default 20)\n"
        "- /reset: Clear Gemini chat memory"
    )
    await update.message.reply_text(help_text)


def _list_subdirs(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    return sorted(
        [p for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".")],
        key=lambda p: p.name.lower(),
    )


def _build_workspace_browser(folder: Path) -> tuple[str, InlineKeyboardMarkup]:
    subdirs = _list_subdirs(folder)
    keyboard = [[InlineKeyboardButton(f"[Select This Folder] {folder.name or str(folder)}", callback_data="ws:pick")]]
    if folder != config.PROJECTS_ROOT and folder.is_relative_to(config.PROJECTS_ROOT):
        keyboard.append([InlineKeyboardButton(".. (Up)", callback_data="ws:up")])
    for idx, sub in enumerate(subdirs[:20]):
        marker = "[Active] " if sub.resolve() == state.workspace else ""
        keyboard.append([InlineKeyboardButton(f"{marker}{sub.name}/", callback_data=f"ws:open:{idx}")])
    text = f"Browsing: {folder}\nActive: {state.workspace}\n\nOpen a folder or tap Select:"
    return text, InlineKeyboardMarkup(keyboard)


async def handle_workspace(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    projects = services.get_workspaces()
    if not context.args:
        context.user_data["ws_browse"] = str(config.PROJECTS_ROOT)
        text, markup = _build_workspace_browser(config.PROJECTS_ROOT)
        await update.message.reply_text(text, reply_markup=markup)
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
        f"Switched workspace to: {state.workspace.name}\nPath: {state.workspace}\n(Chat memory loaded/reset.)"
    )


async def handle_workspace_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return

    await query.answer()
    data = query.data or ""
    if not data.startswith("ws:"):
        return

    current = Path(context.user_data.get("ws_browse", str(config.PROJECTS_ROOT))).resolve()
    if not current.is_relative_to(config.PROJECTS_ROOT):
        current = config.PROJECTS_ROOT

    if data == "ws:up":
        parent = current.parent if current != config.PROJECTS_ROOT else config.PROJECTS_ROOT
        context.user_data["ws_browse"] = str(parent)
        text, markup = _build_workspace_browser(parent)
        await query.edit_message_text(text, reply_markup=markup)
        return

    if data.startswith("ws:open:"):
        subdirs = _list_subdirs(current)
        try:
            idx = int(data.split(":", 2)[2])
            next_dir = subdirs[idx].resolve()
        except (ValueError, IndexError):
            await query.edit_message_text("Folder list changed. Send /workspace again.")
            return
        context.user_data["ws_browse"] = str(next_dir)
        text, markup = _build_workspace_browser(next_dir)
        await query.edit_message_text(text, reply_markup=markup)
        return

    if data == "ws:pick":
        if state.active_process and state.active_process.poll() is None:
            await query.edit_message_text("Stop the running process (/stop) before switching workspaces.")
            return
        async with state.chat_lock:
            state.workspace = current
            agent.reset_chat()
        config.logger.info("Switched workspace via browser to: %s", state.workspace)
        await query.edit_message_text(
            f"Switched workspace to: {state.workspace.name}\nPath: {state.workspace}\n(Chat memory loaded/reset.)"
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
    tunnel = ngrok.connect(f"http://127.0.0.1:{port}", "http")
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

    args = context.args or []
    name = None
    if len(args) >= 3 and not args[0].isdigit() and args[1].isdigit():
        name = args[0]
        port = int(args[1])
        cmd = " ".join(args[2:])
    elif len(args) >= 2 and args[0].isdigit():
        port = int(args[0])
        cmd = " ".join(args[1:])
        name = f"p{port}"
    else:
        await update.message.reply_text(
            "Usage: /preview [name] <port> <command>\n"
            "Examples:\n"
            "/preview 5173 npm run dev\n"
            "/preview api 8000 uvicorn main:app --port 8000"
        )
        return

    if name in state.previews:
        await update.message.reply_text(f"Preview '{name}' is already running. Send /stop {name} first.")
        return

    config.logger.info("Starting preview '%s' on port %d: %s", name, port, cmd)

    try:
        url = await asyncio.to_thread(
            services.start_preview_process, port, cmd, f"/preview {name} {port}", name
        )
    except RuntimeError as exc:
        await update.message.reply_text(str(exc))
        return

    await update.message.reply_text(
        f"Preview `{name}` started on port {port}.\n"
        f"Live UI: {url}\n"
        f"(Send `/stop {name}` or `/stop` when done.)",
        parse_mode="Markdown",
    )


async def handle_apk(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    mode = "release" if (context.args and context.args[0].lower() == "release") else "debug"
    cmd = f"flutter build apk --{mode} --split-per-abi"
    apk_dir = state.workspace / "build" / "app" / "outputs" / "flutter-apk"
    split_apk = apk_dir / f"app-arm64-v8a-{mode}.apk"
    fallback_apk = apk_dir / f"app-{mode}.apk"

    config.logger.info("Building Flutter APK (%s, split-per-abi)...", mode)
    await update.message.reply_text(
        f"Building Flutter {mode} APK (arm64-v8a split)... This may take 1-3 minutes."
    )

    def _build() -> subprocess.CompletedProcess:
        return subprocess.run(
            cmd,
            shell=True,
            cwd=state.workspace,
            capture_output=True,
            text=True,
        )

    result = await asyncio.to_thread(_build)
    apk_path = split_apk if split_apk.exists() else fallback_apk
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

    if context.args:
        name = context.args[0].strip()
        if services.stop_preview_by_name(name):
            await update.message.reply_text(f"Stopped preview `{name}` and closed its ngrok tunnel.", parse_mode="Markdown")
        else:
            await update.message.reply_text(f"No active preview named '{name}'.")
        return

    stopped_anything = False
    for name in list(state.previews.keys()):
        if services.stop_preview_by_name(name):
            stopped_anything = True

    if state.active_process and state.active_process.poll() is None:
        services.kill_process_tree(state.active_process)
        state.active_process = None
        stopped_anything = True

    if state.active_tunnel_url:
        services.close_active_tunnel()
        stopped_anything = True

    state.active_cmd_label = None
    if stopped_anything:
        config.logger.info("Stopped active process(es) and closed ngrok via /stop.")
        await update.message.reply_text("Process(es) terminated and ngrok tunnel(s) closed.")
    else:
        await update.message.reply_text("No active process or tunnel is running.")


async def handle_reset(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    async with state.chat_lock:
        agent.reset_chat(clear_saved=True)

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

    await update.message.reply_text(security.redact_secrets(recent_lines))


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

    previews_info = (
        "\n".join(f"  - {k} (:{v['port']}): {v['url']}" for k, v in state.previews.items())
        if state.previews
        else "None"
    )
    status_text = (
        f"Status: Online\n"
        f"Laptop: {laptop_state}\n"
        f"Model: {state.model}\n"
        f"Safe Mode: {'ON' if state.safe_mode else 'OFF'}\n"
        f"Workspace: {state.workspace} ({workspace_ok})\n"
        f"Active Process: {running}\n"
        f"Active Previews:\n{previews_info}\n"
        f"Uptime: {uptime}"
    )
    await update.message.reply_text(status_text)


PRESET_MODELS = config.MODEL_PRIORITY


async def handle_model(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    if not context.args:
        keyboard = []
        for idx, name in enumerate(PRESET_MODELS):
            label = f"[Active] {name}" if name == state.model else name
            keyboard.append([InlineKeyboardButton(label, callback_data=f"mdl:{idx}")])
        await update.message.reply_text(
            f"Current model: {state.model}\nSelect a model or pass `/model <name>`:",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown",
        )
        return

    new_model = context.args[0].strip()
    async with state.chat_lock:
        state.model = new_model
        agent.clear_cooldowns()
        agent.reset_chat()

    config.logger.info("Switched model to: %s", state.model)
    await update.message.reply_text(
        f"Switched model to: {state.model}\n(Chat memory reset for the new model.)"
    )


async def handle_model_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return

    await query.answer()
    data = query.data or ""
    if not data.startswith("mdl:"):
        return

    try:
        idx = int(data.split(":", 1)[1])
        new_model = PRESET_MODELS[idx]
    except (ValueError, IndexError):
        await query.edit_message_text("Invalid model choice. Send /model again.")
        return

    async with state.chat_lock:
        state.model = new_model
        agent.clear_cooldowns()
        agent.reset_chat()

    config.logger.info("Switched model via button to: %s", state.model)
    await query.edit_message_text(
        f"Switched model to: {state.model}\n(Chat memory reset for the new model.)"
    )


async def handle_flutter_reload(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    text = (update.message.text or "").strip()
    is_restart = text.startswith("/R") or text.lower().startswith("/hotrestart")
    key = "R" if is_restart else "r"
    label = "Hot restart" if is_restart else "Hot reload"
    result = services.send_preview_input(key)
    await update.message.reply_text(f"{label}: {result}")


async def handle_screenshot(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    await update.message.reply_text("Capturing Android device/emulator screen...")
    try:
        result = await asyncio.to_thread(
            subprocess.run,
            ["adb", "exec-out", "screencap", "-p"],
            capture_output=True,
            timeout=15,
        )
    except FileNotFoundError:
        await update.message.reply_text("`adb` not found in PATH. Install Android platform-tools.")
        return
    except subprocess.TimeoutExpired:
        await update.message.reply_text("Timed out waiting for `adb` screenshot.")
        return

    if result.returncode != 0 or not result.stdout:
        err = (result.stderr or b"").decode("utf-8", errors="replace").strip() or "No device/emulator connected."
        await update.message.reply_text(f"Screenshot failed: {err}")
        return

    await update.message.reply_photo(
        photo=io.BytesIO(result.stdout),
        caption="Android screen capture",
    )


async def _get_file_diff(rel_path: str) -> str:
    """Return git diff for a single file (or its content if new/untracked)."""
    res = await asyncio.to_thread(
        subprocess.run,
        ["git", "diff", "HEAD", "--", rel_path],
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=15,
    )
    out = security.redact_secrets((res.stdout or "").strip())
    if out:
        return out
    try:
        target = tools.safe_path(rel_path)
        if target.is_file():
            lines = target.read_text(encoding="utf-8", errors="replace").splitlines()[:80]
            return security.redact_secrets(f"(New file: {rel_path})\n" + "\n".join(lines))
    except Exception:
        pass
    return f"No diff found for {rel_path}."


async def handle_diff(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    if context.args:
        rel_path = " ".join(context.args).strip()
        output = await _get_file_diff(rel_path)
        if len(output) > 3900:
            output = output[:3900] + "\n... (truncated)"
        await update.message.reply_text(output)
        return

    result = await asyncio.to_thread(
        subprocess.run,
        "git diff --stat && git diff",
        shell=True,
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=15,
    )
    output = security.redact_secrets((result.stdout or result.stderr or "").strip())
    if not output:
        await update.message.reply_text("No uncommitted git changes in workspace.")
        return
    if len(output) > 3900:
        output = output[:3900] + "\n... (truncated)"
    await update.message.reply_text(output)


async def handle_undo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    status = await asyncio.to_thread(
        subprocess.run,
        "git status --short",
        shell=True,
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=10,
    )
    summary = (status.stdout or "").strip()
    if not summary:
        await update.message.reply_text("Nothing to undo (working tree is clean).")
        return

    keyboard = [[
        InlineKeyboardButton("Confirm Discard", callback_data="undo:confirm"),
        InlineKeyboardButton("Cancel", callback_data="undo:cancel"),
    ]]
    await update.message.reply_text(
        f"Discard uncommitted changes?\n\n{summary[:1500]}",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def handle_undo_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return

    await query.answer()
    if (query.data or "") == "undo:cancel":
        await query.edit_message_text("Undo cancelled.")
        return

    result = await asyncio.to_thread(
        subprocess.run,
        "git checkout -- .",
        shell=True,
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if result.returncode == 0:
        await query.edit_message_text("Reverted tracked file changes (`git checkout -- .`).")
    else:
        err = (result.stderr or result.stdout or "Undo failed.")[-1000:]
        await query.edit_message_text(f"Undo failed:\n{err}")


async def handle_getfile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    if not context.args:
        await update.message.reply_text("Usage: /getfile <relative_path>")
        return

    rel_path = " ".join(context.args).strip()
    try:
        target = tools.safe_path(rel_path)
    except ValueError as exc:
        await update.message.reply_text(str(exc))
        return

    if not target.is_file():
        await update.message.reply_text(f"File not found: {rel_path}")
        return

    size = target.stat().st_size
    if size > config.TELEGRAM_MAX_UPLOAD_BYTES:
        await update.message.reply_text(
            f"File is {size / (1024 * 1024):.1f} MB (exceeds Telegram's 50 MB limit)."
        )
        return

    with target.open("rb") as f:
        await update.message.reply_document(document=f, filename=target.name)


def _run_git_commit(msg: str) -> subprocess.CompletedProcess:
    add = subprocess.run(
        ["git", "add", "-A"],
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if add.returncode != 0:
        return add
    return subprocess.run(
        ["git", "commit", "-m", msg],
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=15,
    )


async def execute_pending_commit(update: Update, context: ContextTypes.DEFAULT_TYPE, msg: str) -> None:
    context.user_data.pop("pending_commit", None)
    context.user_data.pop("pending_commit_edit", None)
    result = await asyncio.to_thread(_run_git_commit, msg)
    out = security.redact_secrets((result.stdout or result.stderr or "").strip()) or "(No output)"
    await update.effective_message.reply_text(out[:3500])


def _parse_git_files(status_out: str, numstat_out: str) -> tuple[str, list[str]]:
    """Format git status + numstat into readable per-file lines and return file paths."""
    stats: dict[str, tuple[str, str]] = {}
    for line in numstat_out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            stats[parts[2]] = (parts[0], parts[1])

    labels = {"M": "Modified", "A": "Added", "D": "Deleted", "R": "Renamed", "??": "New"}
    formatted: list[str] = []
    paths: list[str] = []
    for line in status_out.splitlines():
        if len(line) < 4:
            continue
        code = line[:2].strip()
        path = line[3:].strip().strip('"')
        paths.append(path)
        tag = labels.get(code, code or "Changed")
        if path in stats:
            added, removed = stats[path]
            formatted.append(f"- [{tag}] {path} (+{added}/-{removed})")
        else:
            formatted.append(f"- [{tag}] {path}")
    return "\n".join(formatted[:25]), paths[:10]


async def handle_commit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    status_res = await asyncio.to_thread(
        subprocess.run,
        ["git", "status", "--short"],
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=10,
    )
    files_text = (status_res.stdout or "").strip()
    if not files_text:
        await update.message.reply_text("Nothing to commit (working tree is clean).")
        return

    numstat_res = await asyncio.to_thread(
        subprocess.run,
        ["git", "diff", "--numstat", "HEAD"],
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=10,
    )
    readable_files, file_paths = _parse_git_files(files_text, (numstat_res.stdout or "").strip())

    diff_res = await asyncio.to_thread(
        subprocess.run,
        ["git", "diff", "HEAD"],
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=15,
    )
    diff_text = security.redact_secrets((diff_res.stdout or "").strip())

    status_msg = await update.message.reply_text("Summarizing changes...")
    summary_text, ai_msg = await asyncio.to_thread(
        agent.generate_commit_details, readable_files, diff_text
    )
    try:
        await status_msg.delete()
    except Exception:
        pass

    suggested = " ".join(context.args).strip() if context.args else ai_msg
    context.user_data["pending_commit"] = suggested
    context.user_data["pending_commit_files"] = file_paths
    context.user_data.pop("pending_commit_edit", None)

    file_buttons = [
        InlineKeyboardButton(f"Diff: {Path(p).name}", callback_data=f"commit:file:{idx}")
        for idx, p in enumerate(file_paths[:6])
    ]
    kb = [file_buttons[i : i + 2] for i in range(0, len(file_buttons), 2)]
    kb.append([
        InlineKeyboardButton("Confirm & Commit", callback_data="commit:yes"),
        InlineKeyboardButton("Edit Message", callback_data="commit:edit"),
        InlineKeyboardButton("Cancel", callback_data="commit:cancel"),
    ])
    await update.message.reply_text(
        f"Files to commit:\n{readable_files}\n\n"
        f"What changed:\n{summary_text}\n\n"
        f"Proposed commit message:\n{suggested}",
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def handle_commit_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return

    await query.answer()
    data = query.data or ""
    if data.startswith("commit:file:"):
        files = context.user_data.get("pending_commit_files") or []
        try:
            idx = int(data.split(":", 2)[2])
            rel_path = files[idx]
        except (ValueError, IndexError):
            await query.message.reply_text("File list expired. Send /commit again.")
            return
        file_diff = await _get_file_diff(rel_path)
        if len(file_diff) > 3800:
            file_diff = file_diff[:3800] + "\n... (truncated)"
        await query.message.reply_text(f"Diff for {rel_path}:\n\n{file_diff}")
        return

    action = data.split(":", 1)[1]
    if action == "cancel":
        context.user_data.pop("pending_commit", None)
        context.user_data.pop("pending_commit_files", None)
        context.user_data.pop("pending_commit_edit", None)
        await query.edit_message_text("Commit cancelled.")
        return

    msg = context.user_data.get("pending_commit")
    if not msg:
        await query.edit_message_text("No pending commit. Send /commit again.")
        return

    if action == "edit":
        context.user_data["pending_commit_edit"] = True
        await query.edit_message_text(
            f"Current message:\n{msg}\n\nReply with your new commit message (or /cancel):"
        )
        return

    if action == "yes":
        context.user_data.pop("pending_commit", None)
        context.user_data.pop("pending_commit_files", None)
        context.user_data.pop("pending_commit_edit", None)
        result = await asyncio.to_thread(_run_git_commit, msg)
        out = security.redact_secrets((result.stdout or result.stderr or "").strip()) or "(No output)"
        await query.edit_message_text(out[:3500])


async def handle_push(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    await update.message.reply_text("Pushing to remote...")
    result = await asyncio.to_thread(
        subprocess.run,
        ["git", "push"],
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=30,
    )
    out = (result.stdout or result.stderr or "").strip() or "Push complete."
    await update.message.reply_text(out[:3500])


async def handle_branch(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    if not context.args:
        result = await asyncio.to_thread(
            subprocess.run,
            ["git", "branch"],
            cwd=state.workspace,
            capture_output=True,
            text=True,
            timeout=10,
        )
        out = (result.stdout or result.stderr or "").strip() or "No branches found."
        await update.message.reply_text(out[:3500])
        return

    name = context.args[0].strip()

    def _switch_or_create() -> subprocess.CompletedProcess:
        res = subprocess.run(
            ["git", "checkout", name],
            cwd=state.workspace,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0:
            return res
        return subprocess.run(
            ["git", "checkout", "-b", name],
            cwd=state.workspace,
            capture_output=True,
            text=True,
            timeout=10,
        )

    result = await asyncio.to_thread(_switch_or_create)
    out = (result.stdout or result.stderr or "").strip() or f"Switched to {name}"
    await update.message.reply_text(out[:3500])
