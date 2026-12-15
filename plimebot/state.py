import asyncio
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from plimebot import config


@dataclass
class RuntimeState:
    """Mutable runtime state shared across bot handlers and tools."""

    workspace: Path = field(default_factory=lambda: config.INITIAL_WORKSPACE)
    active_process: subprocess.Popen | None = None
    active_tunnel_url: str | None = None
    active_cmd_label: str | None = None
    progress_notifier: Callable[[str], None] | None = None
    chat_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    chat_session: Any = None

    def notify_progress(self, message: str) -> None:
        if self.progress_notifier:
            try:
                self.progress_notifier(message)
            except Exception:
                pass


state = RuntimeState()
