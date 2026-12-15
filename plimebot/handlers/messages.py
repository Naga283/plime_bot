import asyncio

from telegram import Update
from telegram.ext import ContextTypes

from plimebot import agent, config
from plimebot.handlers.newproject import finish_newproject_wizard
from plimebot.state import state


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

    prompt = update.message.text
    config.logger.info("Received prompt: %s", prompt[:120])
    status_msg = await update.message.reply_text("Working on it...")
    loop = asyncio.get_running_loop()
    last_status = "Working on it..."

    def _set_progress(text: str) -> None:
        nonlocal last_status
        if text == last_status:
            return
        last_status = text
        asyncio.run_coroutine_threadsafe(status_msg.edit_text(text), loop)

    async with state.chat_lock:
        state.progress_notifier = _set_progress
        try:
            reply = await asyncio.to_thread(agent.run_agent, prompt)
        finally:
            state.progress_notifier = None

    try:
        await status_msg.edit_text("Done.")
    except Exception:
        pass

    for i in range(0, len(reply), 4000):
        await update.message.reply_text(reply[i : i + 4000])


async def handle_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    config.logger.error("Unhandled Telegram error:", exc_info=context.error)


async def post_init(application) -> None:
    me = await application.bot.get_me()
    try:
        await application.bot.set_my_commands([
            ("newproject", "Create a new project from templates"),
            ("workspace", "Switch active project folder"),
            ("run", "Run a command with live ngrok log viewer"),
            ("preview", "Start dev server & get live ngrok URL"),
            ("apk", "Build Flutter APK and send it here"),
            ("stop", "Stop active process and close ngrok"),
            ("status", "Check laptop, workspace, and process status"),
            ("logs", "View recent bot logs"),
            ("reset", "Clear Gemini chat memory"),
            ("cancel", "Cancel active wizard"),
            ("help", "Show all commands"),
        ])
    except Exception:
        config.logger.warning("Could not register Telegram command menu.")
    config.logger.info("Bot @%s is online and polling for messages. (Press Ctrl+C to stop)", me.username)
