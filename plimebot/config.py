import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from dotenv import load_dotenv
from pyngrok import ngrok
from pyngrok.exception import PyngrokNgrokError

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent.parent

ENV_PATH = BASE_DIR / ".env"
LOG_FILE = BASE_DIR / "antigravity_bot.log"
CHAT_HISTORY_DIR = BASE_DIR / ".chat_history"
START_TIME = time.monotonic()
TELEGRAM_MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB Bot API upload limit

MODEL_PRIORITY = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

SYSTEM_PROMPT = (
    "You are a coding assistant in the user's Antigravity workspace. "
    "Use list_files and read_file to inspect code before editing. "
    "Prefer edit_file(relative_path, old_text, new_text) for targeted edits to existing files, and write_file for new files. "
    "After editing code, run a quick syntax/lint check with run_terminal (e.g. py_compile, tsc --noEmit, or flutter analyze) when appropriate. "
    "Use run_terminal for builds, installs, tests, or creating projects, and ALWAYS pass non-interactive flags "
    "(e.g., -y, --yes, --template) so commands never wait for prompts. "
    "NEVER use run_terminal for dev servers (e.g. 'npm run dev', 'vite', 'next dev', 'flutter run'); "
    "ALWAYS use start_preview(port, command) for dev servers so the user gets a live ngrok URL. "
    "NEVER run 'taskkill /IM python.exe' or kill all python processes (that terminates this bot). "
    "When creating or editing a Vite app (vite.config.js/ts), set server: { allowedHosts: ['.ngrok-free.app'] } "
    "so ngrok previews are not blocked. "
    "Keep your final reply concise."
)

# Runtime-loaded configuration values
TELEGRAM_TOKEN = ""
GEMINI_API_KEY = ""
NGROK_AUTHTOKEN = ""
ALLOWED_USER_ID = 0
INITIAL_WORKSPACE = BASE_DIR
PROJECTS_ROOT = BASE_DIR.parent
MODEL = "gemini-4-hydrogen"
FALLBACK_MODEL = "gemini-3.5-flash-lite"


def reload_env() -> None:
    """Load or reload configuration from ENV_PATH into module globals."""
    global TELEGRAM_TOKEN, GEMINI_API_KEY, NGROK_AUTHTOKEN, ALLOWED_USER_ID
    global INITIAL_WORKSPACE, PROJECTS_ROOT, MODEL, FALLBACK_MODEL

    if ENV_PATH.exists():
        load_dotenv(ENV_PATH, override=True)

    TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
    NGROK_AUTHTOKEN = os.getenv("NGROK_AUTHTOKEN", "").strip()

    uid_raw = os.getenv("ALLOWED_USER_ID", "0").strip()
    ALLOWED_USER_ID = int(uid_raw) if uid_raw.isdigit() else 0

    ws_raw = os.getenv("WORKSPACE", "").strip()
    INITIAL_WORKSPACE = Path(ws_raw).resolve() if ws_raw else BASE_DIR

    pr_raw = os.getenv("PROJECTS_ROOT", "").strip()
    PROJECTS_ROOT = Path(pr_raw).resolve() if pr_raw else INITIAL_WORKSPACE.parent

    MODEL = os.getenv("MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen"
    FALLBACK_MODEL = os.getenv("FALLBACK_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"


def missing_required_keys() -> list[str]:
    """Return a list of missing or placeholder required configuration keys."""
    missing = []
    if not TELEGRAM_TOKEN or TELEGRAM_TOKEN.startswith("your_") or ":" not in TELEGRAM_TOKEN:
        missing.append("TELEGRAM_TOKEN")
    if not GEMINI_API_KEY or GEMINI_API_KEY.startswith("your_"):
        missing.append("GEMINI_API_KEY")
    if not NGROK_AUTHTOKEN or NGROK_AUTHTOKEN.startswith("your_"):
        missing.append("NGROK_AUTHTOKEN")
    if not ALLOWED_USER_ID or ALLOWED_USER_ID == 123456789:
        missing.append("ALLOWED_USER_ID")
    if not os.getenv("WORKSPACE", "").strip() or "your_project" in str(INITIAL_WORKSPACE):
        missing.append("WORKSPACE")
    return missing


def save_env(values: dict[str, str]) -> None:
    """Persist settings to .env and reload module globals."""
    ordered_keys = [
        "TELEGRAM_TOKEN",
        "GEMINI_API_KEY",
        "NGROK_AUTHTOKEN",
        "ALLOWED_USER_ID",
        "WORKSPACE",
        "PROJECTS_ROOT",
        "MODEL",
    ]
    lines = []
    for k in ordered_keys:
        val = values.get(k, "").strip()
        if val:
            os.environ[k] = val
            lines.append(f"{k}={val}")
        else:
            os.environ.pop(k, None)
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    reload_env()


reload_env()

# --- LOGGING ---
_file_handler = RotatingFileHandler(
    LOG_FILE, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
)
_handlers: list[logging.Handler] = [_file_handler]
if sys.stdout is not None:
    _handlers.append(logging.StreamHandler())

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=_handlers,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("antigravity_bot")


def configure_ngrok() -> None:
    """Configure the ngrok auth token if not already saved."""
    if not NGROK_AUTHTOKEN:
        return
    try:
        ngrok.set_auth_token(NGROK_AUTHTOKEN)
    except PyngrokNgrokError as exc:
        if "Authtoken already set" not in str(exc):
            raise
