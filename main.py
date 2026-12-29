import sys

import httpx
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    PicklePersistence,
    filters,
)
from telegram.request import HTTPXRequest

from plimebot import agent, config, services
from plimebot.handlers.commands import (
    handle_apk,
    handle_branch,
    handle_commit,
    handle_commit_callback,
    handle_diff,
    handle_flutter_reload,
    handle_getfile,
    handle_help,
    handle_logs,
    handle_model,
    handle_model_callback,
    handle_preview,
    handle_push,
    handle_reset,
    handle_run,
    handle_screenshot,
    handle_status,
    handle_stop,
    handle_undo,
    handle_undo_callback,
    handle_workspace,
    handle_workspace_callback,
)
from plimebot.handlers.devtools import (
    handle_audit,
    handle_canceltimer,
    handle_cat,
    handle_cat_callback,
    handle_clean,
    handle_curl,
    handle_db,
    handle_doctor,
    handle_every,
    handle_grep,
    handle_in,
    handle_ls,
    handle_ls_callback,
    handle_qr,
    handle_sys,
    handle_tail,
    handle_tail_callback,
    handle_timers,
    handle_usage,
    handle_zip,
)
from plimebot.handlers.messages import (
    handle_agent_callback,
    handle_confirm_callback,
    handle_document,
    handle_error,
    handle_message,
    handle_photo,
    handle_voice,
    post_init,
)
from plimebot.handlers.newproject import (
    handle_cancel,
    handle_newproject,
    handle_newproject_callback,
)
from plimebot.handlers.ops import (
    handle_autofix,
    handle_bg,
    handle_jobs,
    handle_kill,
    handle_killport,
    handle_lock,
    handle_ports,
    handle_safemode,
    handle_setenv,
    handle_webshot,
)
from plimebot.handlers.workflow import (
    handle_clip,
    handle_copy,
    handle_dash,
    handle_dash_callback,
    handle_deploy,
    handle_docker,
    handle_issues,
    handle_macro,
    handle_plan,
    handle_plan_callback,
    handle_pr,
    handle_queue,
    handle_review,
)
from plimebot.state import state


def _notify_shutdown(message: str) -> None:
    """Best-effort synchronous Telegram notification when the bot stops or crashes."""
    if not config.TELEGRAM_TOKEN or not config.ALLOWED_USER_ID:
        return
    try:
        httpx.post(
            f"https://api.telegram.org/bot{config.TELEGRAM_TOKEN}/sendMessage",
            json={"chat_id": config.ALLOWED_USER_ID, "text": message},
            timeout=5.0,
        )
    except Exception:
        pass


def build_application():
    config.CHAT_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    persistence = PicklePersistence(filepath=str(config.CHAT_HISTORY_DIR / "bot_state.pkl"))
    request = HTTPXRequest(
        connect_timeout=30.0,
        read_timeout=45.0,
        write_timeout=45.0,
        pool_timeout=30.0,
        httpx_kwargs={"transport": httpx.AsyncHTTPTransport(local_address="0.0.0.0")},
    )
    app = (
        ApplicationBuilder()
        .token(config.TELEGRAM_TOKEN)
        .persistence(persistence)
        .request(request)
        .concurrent_updates(True)
        .post_init(post_init)
        .build()
    )
    app.add_handler(CommandHandler(["start", "help"], handle_help))
    app.add_handler(CommandHandler("newproject", handle_newproject))
    app.add_handler(CallbackQueryHandler(handle_newproject_callback, pattern=r"^np:"))
    app.add_handler(CommandHandler("cancel", handle_cancel))
    app.add_handler(CommandHandler("workspace", handle_workspace))
    app.add_handler(CallbackQueryHandler(handle_workspace_callback, pattern=r"^ws:"))
    app.add_handler(CommandHandler("model", handle_model))
    app.add_handler(CallbackQueryHandler(handle_model_callback, pattern=r"^mdl:"))
    app.add_handler(CommandHandler("run", handle_run))
    app.add_handler(CommandHandler("preview", handle_preview))
    app.add_handler(CommandHandler(["r", "hotrestart"], handle_flutter_reload))
    app.add_handler(CommandHandler("apk", handle_apk))
    app.add_handler(CommandHandler("screenshot", handle_screenshot))
    app.add_handler(CommandHandler("diff", handle_diff))
    app.add_handler(CommandHandler("commit", handle_commit))
    app.add_handler(CallbackQueryHandler(handle_commit_callback, pattern=r"^commit:"))
    app.add_handler(CommandHandler("push", handle_push))
    app.add_handler(CommandHandler("branch", handle_branch))
    app.add_handler(CommandHandler("undo", handle_undo))
    app.add_handler(CallbackQueryHandler(handle_undo_callback, pattern=r"^undo:"))
    app.add_handler(CommandHandler("getfile", handle_getfile))
    app.add_handler(CommandHandler("stop", handle_stop))
    app.add_handler(CommandHandler("reset", handle_reset))
    app.add_handler(CommandHandler("logs", handle_logs))
    app.add_handler(CommandHandler("status", handle_status))
    app.add_handler(CommandHandler("safemode", handle_safemode))
    app.add_handler(CommandHandler("lock", handle_lock))
    app.add_handler(CommandHandler("setenv", handle_setenv))
    app.add_handler(CommandHandler("ports", handle_ports))
    app.add_handler(CommandHandler("killport", handle_killport))
    app.add_handler(CommandHandler("bg", handle_bg))
    app.add_handler(CommandHandler("jobs", handle_jobs))
    app.add_handler(CommandHandler("kill", handle_kill))
    app.add_handler(CommandHandler("autofix", handle_autofix))
    app.add_handler(CommandHandler("webshot", handle_webshot))
    app.add_handler(CommandHandler("sys", handle_sys))
    app.add_handler(CommandHandler("usage", handle_usage))
    app.add_handler(CommandHandler("in", handle_in))
    app.add_handler(CommandHandler("every", handle_every))
    app.add_handler(CommandHandler("timers", handle_timers))
    app.add_handler(CommandHandler("canceltimer", handle_canceltimer))
    app.add_handler(CommandHandler("ls", handle_ls))
    app.add_handler(CallbackQueryHandler(handle_ls_callback, pattern=r"^ls:"))
    app.add_handler(CommandHandler("cat", handle_cat))
    app.add_handler(CallbackQueryHandler(handle_cat_callback, pattern=r"^cat:"))
    app.add_handler(CommandHandler("tail", handle_tail))
    app.add_handler(CallbackQueryHandler(handle_tail_callback, pattern=r"^tail:"))
    app.add_handler(CommandHandler("grep", handle_grep))
    app.add_handler(CommandHandler("qr", handle_qr))
    app.add_handler(CommandHandler("db", handle_db))
    app.add_handler(CommandHandler("curl", handle_curl))
    app.add_handler(CommandHandler("doctor", handle_doctor))
    app.add_handler(CommandHandler("clean", handle_clean))
    app.add_handler(CommandHandler("audit", handle_audit))
    app.add_handler(CommandHandler("zip", handle_zip))
    app.add_handler(CommandHandler("plan", handle_plan))
    app.add_handler(CallbackQueryHandler(handle_plan_callback, pattern=r"^plan:"))
    app.add_handler(CommandHandler("pr", handle_pr))
    app.add_handler(CommandHandler("issues", handle_issues))
    app.add_handler(CommandHandler("macro", handle_macro))
    app.add_handler(CommandHandler("clip", handle_clip))
    app.add_handler(CommandHandler("copy", handle_copy))
    app.add_handler(CommandHandler("docker", handle_docker))
    app.add_handler(CommandHandler("deploy", handle_deploy))
    app.add_handler(CommandHandler("queue", handle_queue))
    app.add_handler(CommandHandler("dash", handle_dash))
    app.add_handler(CallbackQueryHandler(handle_dash_callback, pattern=r"^dash:"))
    app.add_handler(CommandHandler("review", handle_review))
    app.add_handler(CallbackQueryHandler(handle_agent_callback, pattern=r"^agent:"))
    app.add_handler(CallbackQueryHandler(handle_confirm_callback, pattern=r"^cf:"))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_error_handler(handle_error)
    return app


def run_cli() -> None:
    missing = config.missing_required_keys()
    if missing:
        print(f"Missing required keys in {config.ENV_PATH}: {', '.join(missing)}")
        sys.exit(1)

    config.configure_ngrok()
    agent.reset_chat()
    config.logger.info("Gemini bridge active (%s). Watching: %s", state.model, state.workspace)
    app = build_application()
    crash_reason: str | None = None
    try:
        app.run_polling(bootstrap_retries=-1)
    except Exception as exc:
        crash_reason = f"{type(exc).__name__}: {str(exc)[:300]}"
        config.logger.exception("Fatal bot error")
        raise
    finally:
        for name in list(state.previews.keys()):
            services.stop_preview_by_name(name)
        if state.active_process and state.active_process.poll() is None:
            services.kill_process_tree(state.active_process)
            state.active_process = None
        services.close_active_tunnel()
        if crash_reason:
            _notify_shutdown(f"Bot crashed and stopped: {crash_reason}")
        else:
            _notify_shutdown("Bot stopped (offline).")


def main() -> None:
    if "--cli" in sys.argv:
        run_cli()
        return
    from plimebot.ui import PlimebotApp

    PlimebotApp(build_application, _notify_shutdown).run()


if __name__ == "__main__":
    main()
