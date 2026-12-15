import logging
import os
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from dotenv import load_dotenv
from pyngrok import ngrok
from pyngrok.exception import PyngrokNgrokError

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
NGROK_AUTHTOKEN = os.environ["NGROK_AUTHTOKEN"]
ALLOWED_USER_ID = int(os.environ["ALLOWED_USER_ID"])
INITIAL_WORKSPACE = Path(os.environ["WORKSPACE"]).resolve()
PROJECTS_ROOT = Path(os.getenv("PROJECTS_ROOT", str(INITIAL_WORKSPACE.parent))).resolve()
MODEL = os.getenv("MODEL", "gemini-4-hydrogen")
LOG_FILE = BASE_DIR / "antigravity_bot.log"
START_TIME = time.monotonic()
TELEGRAM_MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB Bot API upload limit

SYSTEM_PROMPT = (
    "You are a coding assistant in the user's Antigravity workspace. "
    "Use list_files, read_file, and write_file to edit code. "
    "Use run_terminal for builds, installs, tests, or creating projects, and ALWAYS pass non-interactive flags "
    "(e.g., -y, --yes, --template) so commands never wait for prompts. "
    "NEVER use run_terminal for dev servers (e.g. 'npm run dev', 'vite', 'next dev', 'flutter run'); "
    "ALWAYS use start_preview(port, command) for dev servers so the user gets a live ngrok URL. "
    "Keep your final reply concise."
)

# --- LOGGING ---
_file_handler = RotatingFileHandler(
    LOG_FILE, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[_file_handler, logging.StreamHandler()],
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("antigravity_bot")

def configure_ngrok() -> None:
    """Configure the ngrok auth token if not already saved."""
    try:
        ngrok.set_auth_token(NGROK_AUTHTOKEN)
    except PyngrokNgrokError as exc:
        if "Authtoken already set" not in str(exc):
            raise
