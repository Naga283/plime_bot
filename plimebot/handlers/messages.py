import asyncio
import threading
import time
import uuid

from pathlib import Path

from google.genai import types
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from plimebot import agent, config, security, services, tools
from plimebot.handlers.newproject import finish_newproject_wizard
from plimebot.state import state


def _split_message(text: str, limit: int = 4000) -> list[str]:
    """Split long replies on newline boundaries when possible."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit)
        if split_at <= 0:
            split_at = limit
        chunks.append(remaining[:split_at])
        remaining = remaining[split_at:].lstrip("\n")
    if remaining:
        chunks.append(remaining)
    return chunks


async def run_prompt_with_progress(update: Update, prompt_payload: str | list) -> None:
    label = prompt_payload if isinstance(prompt_payload, str) else str(prompt_payload[0])
    state.pending_prompts.append(label)
    status_msg = await update.message.reply_text("Working on it...")
    loop = asyncio.get_running_loop()
    last_status = "Working on it..."
    last_activity = time.monotonic()

    def _set_progress(text: str) -> None:
        nonlocal last_status, last_activity
        last_activity = time.monotonic()
        if text == last_status:
            return
        last_status = text
        asyncio.run_coroutine_threadsafe(status_msg.edit_text(text), loop)

    def _confirm_command(command: str) -> bool:
        nonlocal last_activity
        last_activity = time.monotonic()
        confirm_id = uuid.uuid4().hex[:8]
        event = threading.Event()
        result_box = {"approved": False}
        state.pending_confirmations[confirm_id] = (event, result_box)
        keyboard = [[
            InlineKeyboardButton("Confirm", callback_data=f"cf:{confirm_id}:yes"),
            InlineKeyboardButton("Cancel", callback_data=f"cf:{confirm_id}:no"),
        ]]
        asyncio.run_coroutine_threadsafe(
            update.message.reply_text(
                f"Confirm risky command?\n`{command[:500]}`",
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode="Markdown",
            ),
            loop,
        )
        event.wait(timeout=60)
        last_activity = time.monotonic()
        state.pending_confirmations.pop(confirm_id, None)
        return result_box["approved"]

    async def _watchdog() -> None:
        warned = False
        while True:
            await asyncio.sleep(30)
            if not warned and (time.monotonic() - last_activity) >= 90:
                warned = True
                kb = [[InlineKeyboardButton("Reset Session", callback_data="agent:reset")]]
                try:
                    await update.message.reply_text(
                        f"Still working (>90s since last update: `{last_status}`).",
                        reply_markup=InlineKeyboardMarkup(kb),
                        parse_mode="Markdown",
                    )
                except Exception:
                    pass

    async with state.chat_lock:
        if label in state.pending_prompts:
            state.pending_prompts.remove(label)
        state.progress_notifier = _set_progress
        state.confirm_command = _confirm_command
        watchdog_task = asyncio.create_task(_watchdog())
        try:
            reply = await asyncio.to_thread(agent.run_agent, prompt_payload)
        finally:
            watchdog_task.cancel()
            state.progress_notifier = None
            state.confirm_command = None

    try:
        await status_msg.edit_text("Done.")
    except Exception:
        pass

    reply = security.redact_secrets(reply)
    for chunk in _split_message(reply):
        await update.message.reply_text(chunk)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        config.logger.warning(
            "Ignored message from unauthorized user ID: %s", update.effective_user.id
        )
        return

    wizard = context.user_data.get("newproject")
    if wizard and wizard.get("step") == "name":
        await finish_newproject_wizard(update, context, update.message.text.strip())
        return

    if context.user_data.get("pending_commit_edit"):
        from plimebot.handlers.commands import execute_pending_commit

        await execute_pending_commit(update, context, update.message.text.strip())
        return

    prompt = update.message.text
    config.logger.info("Received prompt: %s", prompt[:120])
    await run_prompt_with_progress(update, prompt)


async def _download_tg_file(media_obj) -> bytes:
    """Download a Telegram photo/voice/document with retries on transient ConnectTimeout."""
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            tg_file = await media_obj.get_file()
            return bytes(await tg_file.download_as_bytearray())
        except Exception as exc:
            last_exc = exc
            config.logger.warning("Telegram file download attempt %d/3 failed: %s", attempt + 1, exc)
            await asyncio.sleep(1.5 * (attempt + 1))
    raise last_exc  # type: ignore[misc]


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    try:
        img_bytes = await _download_tg_file(update.message.photo[-1])
    except Exception as exc:
        await update.message.reply_text(f"Failed to download photo from Telegram: {exc}")
        return
    caption = (update.message.caption or "").strip() or (
        "Inspect this screenshot and help fix or implement what is shown in the workspace."
    )
    config.logger.info("Received photo (%d bytes) with caption: %s", len(img_bytes), caption[:80])
    payload = [caption, types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg")]
    await run_prompt_with_progress(update, payload)


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    try:
        audio_bytes = await _download_tg_file(update.message.voice)
    except Exception as exc:
        await update.message.reply_text(f"Failed to download voice note from Telegram: {exc}")
        return
    config.logger.info("Received voice note (%d bytes)", len(audio_bytes))
    payload = [
        "Listen to this voice instruction and carry out the request in the workspace.",
        types.Part.from_bytes(data=audio_bytes, mime_type="audio/ogg"),
    ]
    await run_prompt_with_progress(update, payload)


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    doc = update.message.document
    filename = Path(doc.file_name or "uploaded_file").name
    try:
        target = tools.safe_path(filename)
    except ValueError as exc:
        await update.message.reply_text(str(exc))
        return

    try:
        data = await _download_tg_file(doc)
    except Exception as exc:
        await update.message.reply_text(f"Failed to download file from Telegram: {exc}")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    rel = str(target.relative_to(state.workspace))
    config.logger.info("Saved uploaded file to %s (%d bytes)", target, len(data))

    caption = (update.message.caption or "").strip()
    if caption:
        await run_prompt_with_progress(
            update,
            f"I uploaded '{rel}' ({len(data)} bytes) to the workspace. {caption}",
        )
    else:
        await update.message.reply_text(f"Saved `{rel}` to `{state.workspace}`.", parse_mode="Markdown")


async def handle_confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return

    await query.answer()
    parts = (query.data or "").split(":", 2)
    if len(parts) != 3 or parts[0] != "cf":
        return

    _, confirm_id, decision = parts
    entry = state.pending_confirmations.get(confirm_id)
    if not entry:
        await query.edit_message_text("Confirmation expired.")
        return

    event, result_box = entry
    approved = decision == "yes"
    result_box["approved"] = approved
    event.set()
    await query.edit_message_text("Confirmed. Running command..." if approved else "Command cancelled.")


async def handle_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    err = context.error
    config.logger.error("Unhandled Telegram error:", exc_info=err)
    if update is None or err is None:
        return
    # Notify the user in Telegram for any error tied to a user message/callback
    if isinstance(update, Update) and update.effective_user and update.effective_user.id == config.ALLOWED_USER_ID:
        msg = update.effective_message
        if msg:
            try:
                await msg.reply_text(
                    security.redact_secrets(f"Error ({type(err).__name__}): {str(err)[:350]}")
                )
            except Exception:
                pass


async def _battery_monitor(application) -> None:
    import shutil

    alerted_bat = False
    alerted_disk: set[str] = set()
    while True:
        await asyncio.sleep(300)
        info = services.get_battery_info()
        if info:
            plugged, pct = info
            if plugged or pct > 25:
                alerted_bat = False
            elif pct <= 20 and not alerted_bat:
                alerted_bat = True
                try:
                    await application.bot.send_message(
                        chat_id=config.ALLOWED_USER_ID,
                        text=f"Low battery warning: {pct}% remaining (unplugged).",
                    )
                except Exception:
                    config.logger.warning("Failed to send low battery alert.")

        for drive in ("C:\\", "D:\\"):
            if Path(drive).exists():
                free_gb = shutil.disk_usage(drive).free / (1024**3)
                if free_gb >= 6.0:
                    alerted_disk.discard(drive)
                elif free_gb < 5.0 and drive not in alerted_disk:
                    alerted_disk.add(drive)
                    try:
                        await application.bot.send_message(
                            chat_id=config.ALLOWED_USER_ID,
                            text=f"Low disk space warning on {drive}: {free_gb:.1f} GB free.",
                        )
                    except Exception:
                        pass


async def handle_agent_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return
    await query.answer()
    if (query.data or "") == "agent:reset":
        agent.reset_chat(clear_saved=True)
        await query.edit_message_text("Chat session reset.")


async def _preview_health_monitor(application) -> None:
    while True:
        await asyncio.sleep(15)
        proc = state.active_process
        label = state.active_cmd_label
        if proc and label and label.startswith(("/preview", "preview:")) and proc.poll() is not None:
            code = proc.returncode
            state.active_process = None
            state.active_cmd_label = None
            services.close_active_tunnel()
            tail = security.redact_secrets("\n".join(list(state.preview_recent_output)[-15:]))
            try:
                await application.bot.send_message(
                    chat_id=config.ALLOWED_USER_ID,
                    text=f"Preview process exited unexpectedly ({label}, exit {code}). Ngrok closed.\n\n{tail[-2500:]}",
                )
            except Exception:
                config.logger.warning("Failed to send preview crash alert.")


async def post_init(application) -> None:
    me = await application.bot.get_me()
    asyncio.create_task(_battery_monitor(application))
    asyncio.create_task(_preview_health_monitor(application))
    try:
        await application.bot.set_my_commands([
            ("newproject", "Create a new project from templates"),
            ("workspace", "Browse and switch active project folder"),
            ("dash", "Open one-tap control dashboard"),
            ("model", "Switch Gemini model"),
            ("review", "AI code review of git diff"),
            ("safemode", "Toggle read-only safe mode"),
            ("run", "Run a command with live ngrok log viewer"),
            ("bg", "Run a command in the background"),
            ("jobs", "List background jobs"),
            ("kill", "Kill a background job by ID"),
            ("preview", "Start dev server & get live ngrok URL"),
            ("webshot", "Screenshot a local port or URL"),
            ("r", "Flutter hot reload"),
            ("hotrestart", "Flutter hot restart"),
            ("apk", "Build split-ABI Flutter APK and send it here"),
            ("screenshot", "Capture Android emulator/device screen"),
            ("ports", "List listening TCP ports"),
            ("killport", "Kill process listening on a port"),
            ("setenv", "Set a key in workspace .env"),
            ("diff", "Show uncommitted git changes"),
            ("commit", "Stage all and commit changes"),
            ("push", "Push current branch to remote"),
            ("branch", "List or switch git branches"),
            ("undo", "Discard uncommitted git changes"),
            ("getfile", "Download a file from the workspace"),
            ("lock", "Lock the Windows workstation"),
            ("autofix", "Run test/build loop with Gemini fixes"),
            ("stop", "Stop active process and close ngrok"),
            ("status", "Check laptop, workspace, and process status"),
            ("logs", "View recent bot logs"),
            ("reset", "Clear Gemini chat memory"),
            ("cancel", "Cancel active wizard"),
            ("help", "Show all commands"),
        ])
    except Exception:
        config.logger.warning("Could not register Telegram command menu.")
    try:
        await application.bot.send_message(
            chat_id=config.ALLOWED_USER_ID,
            text=f"Bot online (@{me.username}) | Model: {state.model} | Workspace: {state.workspace}",
        )
    except Exception:
        config.logger.warning("Could not send startup notification.")
    config.logger.info("Bot @%s is online and polling for messages. (Press Ctrl+C to stop)", me.username)
