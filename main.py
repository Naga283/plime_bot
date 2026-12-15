import httpx
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)
from telegram.request import HTTPXRequest

from plimebot import config
from plimebot.handlers.commands import (
    handle_apk,
    handle_help,
    handle_logs,
    handle_preview,
    handle_reset,
    handle_run,
    handle_status,
    handle_stop,
    handle_workspace,
    handle_workspace_callback,
)
from plimebot.handlers.messages import handle_error, handle_message, post_init
from plimebot.handlers.newproject import (
    handle_cancel,
    handle_newproject,
    handle_newproject_callback,
)
from plimebot.state import state


def main() -> None:
    config.configure_ngrok()
    config.logger.info("Gemini bridge active (%s). Watching: %s", config.MODEL, state.workspace)
    request = HTTPXRequest(
        connect_timeout=20.0,
        read_timeout=30.0,
        write_timeout=30.0,
        httpx_kwargs={"transport": httpx.AsyncHTTPTransport(local_address="0.0.0.0")},
    )
    app = (
        ApplicationBuilder()
        .token(config.TELEGRAM_TOKEN)
        .request(request)
        .post_init(post_init)
        .build()
    )
    app.add_handler(CommandHandler(["start", "help"], handle_help))
    app.add_handler(CommandHandler("newproject", handle_newproject))
    app.add_handler(CallbackQueryHandler(handle_newproject_callback, pattern=r"^np:"))
    app.add_handler(CommandHandler("cancel", handle_cancel))
    app.add_handler(CommandHandler("workspace", handle_workspace))
    app.add_handler(CallbackQueryHandler(handle_workspace_callback, pattern=r"^ws:"))
    app.add_handler(CommandHandler("run", handle_run))
    app.add_handler(CommandHandler("preview", handle_preview))
    app.add_handler(CommandHandler("apk", handle_apk))
    app.add_handler(CommandHandler("stop", handle_stop))
    app.add_handler(CommandHandler("reset", handle_reset))
    app.add_handler(CommandHandler("logs", handle_logs))
    app.add_handler(CommandHandler("status", handle_status))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_error_handler(handle_error)
    app.run_polling(bootstrap_retries=-1)


if __name__ == "__main__":
    main()
