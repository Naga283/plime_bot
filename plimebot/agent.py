import hashlib
import json
import time
from pathlib import Path

from google import genai
from google.genai import types

from plimebot import config, tools
from plimebot.state import state

_client: genai.Client | None = None


def get_client() -> genai.Client:
    """Return a lazily initialized Gemini client using the current API key."""
    global _client
    if _client is None:
        _client = genai.Client(
            api_key=config.GEMINI_API_KEY,
            http_options=types.HttpOptions(
                timeout=30_000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
    return _client


def reset_client() -> None:
    """Clear cached client so updated API keys take effect."""
    global _client
    _client = None

MAX_HISTORY_ITEMS = 40
COOLDOWN_SECONDS = 300
_model_cooldowns: dict[str, float] = {}


def clear_cooldowns() -> None:
    _model_cooldowns.clear()


def _history_path() -> Path:
    key = hashlib.sha256(str(state.workspace).lower().encode("utf-8")).hexdigest()[:16]
    return config.CHAT_HISTORY_DIR / f"{key}.json"


def _load_history() -> list[types.Content] | None:
    path = _history_path()
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [types.Content.model_validate(item) for item in raw[-MAX_HISTORY_ITEMS:]]
    except Exception:
        config.logger.warning("Failed to load chat history from %s; starting fresh.", path)
        return None


def _save_history() -> None:
    if not state.chat_session:
        return
    try:
        config.CHAT_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
        history = state.chat_session.get_history()
        serialized = [c.model_dump(mode="json") for c in history[-MAX_HISTORY_ITEMS:]]
        _history_path().write_text(json.dumps(serialized), encoding="utf-8")
    except Exception:
        config.logger.warning("Failed to save chat history.")


def _chat_config() -> types.GenerateContentConfig:
    return types.GenerateContentConfig(
        system_instruction=config.SYSTEM_PROMPT,
        tools=[
            tools.list_files,
            tools.read_file,
            tools.write_file,
            tools.edit_file,
            tools.run_terminal,
            tools.start_preview,
        ],
    )


def create_chat(model: str | None = None, load_saved: bool = True):
    """Create a Gemini chat session bound to workspace tools."""
    history = _load_history() if load_saved else None
    return get_client().chats.create(
        model=model or state.model,
        config=_chat_config(),
        history=history,
    )


def reset_chat(clear_saved: bool = False) -> None:
    """Replace the active chat session, optionally clearing saved workspace history."""
    if clear_saved:
        path = _history_path()
        if path.exists():
            path.unlink()
    state.chat_session = create_chat(load_saved=not clear_saved)


def _record_usage(model_name: str) -> None:
    """Increment daily request count for the given model."""
    today = time.strftime("%Y-%m-%d")
    usage_file = config.CHAT_HISTORY_DIR / "usage.json"
    try:
        config.CHAT_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
        data = json.loads(usage_file.read_text(encoding="utf-8")) if usage_file.exists() else {}
        day_counts = data.get(today, {})
        day_counts[model_name] = day_counts.get(model_name, 0) + 1
        data = {today: day_counts}
        usage_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def get_usage_summary() -> str:
    """Return today's request counts per model."""
    today = time.strftime("%Y-%m-%d")
    usage_file = config.CHAT_HISTORY_DIR / "usage.json"
    if not usage_file.exists():
        return f"Usage ({today}): 0 requests recorded today."
    try:
        data = json.loads(usage_file.read_text(encoding="utf-8"))
        counts = data.get(today, {})
        if not counts:
            return f"Usage ({today}): 0 requests recorded today."
        lines = [f"- {m}: {n} requests" for m, n in sorted(counts.items())]
        return f"Usage ({today}):\n" + "\n".join(lines)
    except Exception:
        return "Could not read usage stats."


def run_agent(prompt: str | list) -> str:
    """Try state.model first (unless cooled down); cascade through MODEL_PRIORITY on error."""
    now = time.monotonic()
    ordered = [state.model] + [m for m in config.MODEL_PRIORITY if m != state.model]
    candidates = [m for m in ordered if _model_cooldowns.get(m, 0) <= now]
    if not candidates:
        _model_cooldowns.clear()
        candidates = ordered
    base_history = state.chat_session.get_history() if state.chat_session else _load_history()
    last_error: Exception | None = None

    for idx, model_name in enumerate(candidates):
        start = time.monotonic()
        config.logger.info("Sending request to Gemini (%s)...", model_name)
        if idx > 0:
            config.logger.info("Switching fallback model: %s -> %s", candidates[idx - 1], model_name)
            state.notify_progress(f"Model {candidates[idx - 1]} failed; trying {model_name}...")
        try:
            _record_usage(model_name)
            if model_name == state.model and state.chat_session is not None:
                session = state.chat_session
            else:
                session = get_client().chats.create(
                    model=model_name,
                    config=_chat_config(),
                    history=base_history,
                )
            response = session.send_message(prompt)
            # Keep primary session synced with latest history so next message tries state.model first
            if model_name == state.model:
                state.chat_session = session
            else:
                state.chat_session = get_client().chats.create(
                    model=state.model,
                    config=_chat_config(),
                    history=session.get_history(),
                )
            _save_history()
            config.logger.info("Gemini (%s) responded in %.1fs", model_name, time.monotonic() - start)
            text = response.text or "Done."
            if model_name != state.model:
                return f"[Fallback: {model_name}]\n\n{text}"
            return text
        except Exception as exc:
            last_error = exc
            _model_cooldowns[model_name] = time.monotonic() + COOLDOWN_SECONDS
            config.logger.warning(
                "Model %s failed after %.1fs (cooldown %ds): %s",
                model_name,
                time.monotonic() - start,
                COOLDOWN_SECONDS,
                exc,
            )

    msg = str(last_error) if last_error else "Unknown error"
    return f"All models failed. Last error: {msg[:400]}"


def generate_commit_details(status_text: str, diff_text: str) -> tuple[str, str]:
    """Return (plain_english_summary, commit_message) from git status and diff."""
    prompt = (
        "Summarize these git changes clearly for a developer on mobile, and propose a one-line commit message.\n"
        "Respond in EXACTLY this format:\n"
        "SUMMARY:\n"
        "- <file_or_area>: <what changed in plain English>\n"
        "MESSAGE:\n"
        "<concise imperative commit message <= 72 chars, no quotes>\n\n"
        f"Files:\n{status_text[:1500]}\n\n"
        f"Diff:\n{diff_text[:6000]}"
    )
    candidates = [state.model] + [m for m in config.MODEL_PRIORITY if m != state.model]
    for model_name in candidates:
        try:
            resp = get_client().models.generate_content(model=model_name, contents=prompt)
            raw = (resp.text or "").strip()
            if "MESSAGE:" in raw:
                summary_part, msg_part = raw.split("MESSAGE:", 1)
                summary = summary_part.replace("SUMMARY:", "").strip()[:1200]
                msg = msg_part.strip().splitlines()[0].strip("`\"' ")[:100]
                if msg:
                    return (summary or "- Updated workspace files"), msg
        except Exception:
            continue
    return ("- Updated workspace files", "Update workspace files")
