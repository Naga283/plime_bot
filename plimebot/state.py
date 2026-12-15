import asyncio
import subprocess
import threading
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from plimebot import config


@dataclass
class RuntimeState:
    """Mutable runtime state shared across bot handlers and tools."""

    workspace: Path = field(default_factory=lambda: config.INITIAL_WORKSPACE)
    model: str = field(default_factory=lambda: config.MODEL)
    safe_mode: bool = False
    active_process: subprocess.Popen | None = None
    active_tunnel_url: str | None = None
    active_cmd_label: str | None = None
    preview_recent_output: deque[str] = field(default_factory=lambda: deque(maxlen=25))
    previews: dict[str, dict[str, Any]] = field(default_factory=dict)
    jobs: dict[str, dict[str, Any]] = field(default_factory=dict)
    timers: dict[str, dict[str, Any]] = field(default_factory=dict)
    pending_prompts: list[str] = field(default_factory=list)
    progress_notifier: Callable[[str], None] | None = None
    confirm_command: Callable[[str], bool] | None = None
    pending_confirmations: dict[str, tuple[threading.Event, dict[str, bool]]] = field(
        default_factory=dict
    )
    chat_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    chat_session: Any = None

    def notify_progress(self, message: str) -> None:
        if self.progress_notifier:
            try:
                self.progress_notifier(message)
            except Exception:
                pass


state = RuntimeState()
