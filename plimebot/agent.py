import time

from google import genai
from google.genai import types

from plimebot import config, tools
from plimebot.state import state

client = genai.Client(
    api_key=config.GEMINI_API_KEY,
    http_options=types.HttpOptions(timeout=600_000),
)


def create_chat():
    """Create a fresh Gemini chat session bound to workspace tools."""
    return client.chats.create(
        model=config.MODEL,
        config=types.GenerateContentConfig(
            system_instruction=config.SYSTEM_PROMPT,
            tools=[
                tools.list_files,
                tools.read_file,
                tools.write_file,
                tools.run_terminal,
                tools.start_preview,
            ],
        ),
    )


def reset_chat() -> None:
    """Replace the active chat session with a fresh one."""
    state.chat_session = create_chat()


state.chat_session = create_chat()


def run_agent(prompt: str) -> str:
    """Send a prompt to the active Gemini chat session and return its reply."""
    start = time.monotonic()
    config.logger.info("Sending request to Gemini (%s)...", config.MODEL)
    try:
        response = state.chat_session.send_message(prompt)
        config.logger.info("Gemini responded in %.1fs", time.monotonic() - start)
        return response.text or "Done."
    except Exception as exc:
        config.logger.exception("Gemini agent error after %.1fs", time.monotonic() - start)
        return f"Gemini error ({type(exc).__name__}): {exc}"
