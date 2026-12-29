import asyncio
import logging
import os
import queue
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from plimebot import agent, config, services
from plimebot.state import state

BG = "#0f172a"
CARD = "#1e293b"
INPUT_BG = "#0b1220"
FG = "#f8fafc"
MUTED = "#94a3b8"
ACCENT = "#38bdf8"
GREEN = "#22c55e"
RED = "#ef4444"
BORDER = "#334155"


class _QueueLogHandler(logging.Handler):
    def __init__(self, log_queue: queue.Queue[str]) -> None:
        super().__init__()
        self.log_queue = log_queue

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.log_queue.put_nowait(self.format(record))
        except Exception:
            pass


class PlimebotApp:
    """Clean desktop control panel for configuring and running Plimebot."""

    def __init__(self, build_app_fn, notify_shutdown_fn) -> None:
        self.build_app_fn = build_app_fn
        self.notify_shutdown_fn = notify_shutdown_fn

        self.root = tk.Tk()
        self.root.title("Plimebot — Antigravity Telegram Bridge")
        self.root.geometry("820x640")
        self.root.minsize(720, 560)
        self.root.configure(bg=BG)

        self.log_queue: queue.Queue[str] = queue.Queue()
        self.bot_thread: threading.Thread | None = None
        self.bot_loop: asyncio.AbstractEventLoop | None = None
        self.bot_app = None
        self.running = False

        self._setup_styles()
        self._build_ui()
        self._attach_logger()
        self._load_fields()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(150, self._poll_logs)

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD)
        style.configure("TLabel", background=BG, foreground=FG, font=("Segoe UI", 10))
        style.configure("Card.TLabel", background=CARD, foreground=FG, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=BG, foreground=FG, font=("Segoe UI", 15, "bold"))
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            background=CARD,
            foreground=MUTED,
            padding=(14, 8),
            font=("Segoe UI", 10, "bold"),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", INPUT_BG)],
            foreground=[("selected", ACCENT)],
        )

    def _build_ui(self) -> None:
        # --- HEADER ---
        header = tk.Frame(self.root, bg=BG, padx=18, pady=12)
        header.pack(fill="x")

        title_col = tk.Frame(header, bg=BG)
        title_col.pack(side="left", fill="x", expand=True)
        tk.Label(
            title_col,
            text="Plimebot",
            bg=BG,
            fg=FG,
            font=("Segoe UI", 16, "bold"),
        ).pack(anchor="w")
        tk.Label(
            title_col,
            text="Remote AI coding, previews, Flutter builds & system control via Telegram",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w")

        ctrl_col = tk.Frame(header, bg=BG)
        ctrl_col.pack(side="right")

        self.status_label = tk.Label(
            ctrl_col,
            text="● Offline",
            bg=CARD,
            fg=MUTED,
            font=("Segoe UI", 10, "bold"),
            padx=12,
            pady=6,
        )
        self.status_label.pack(side="left", padx=(0, 10))

        self.start_btn = tk.Button(
            ctrl_col,
            text="Start Bot",
            command=self.start_bot,
            bg=GREEN,
            fg="#052e16",
            activebackground="#16a34a",
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=14,
            pady=6,
            cursor="hand2",
        )
        self.start_btn.pack(side="left", padx=(0, 6))

        self.stop_btn = tk.Button(
            ctrl_col,
            text="Stop Bot",
            command=self.stop_bot,
            bg=CARD,
            fg=MUTED,
            activebackground=RED,
            activeforeground=FG,
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=14,
            pady=6,
            state="disabled",
            cursor="hand2",
        )
        self.stop_btn.pack(side="left")

        # --- TABS ---
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=16, pady=(0, 16))

        self.tab_setup = tk.Frame(self.notebook, bg=BG)
        self.tab_logs = tk.Frame(self.notebook, bg=BG)
        self.tab_commands = tk.Frame(self.notebook, bg=BG)
        self.tab_guide = tk.Frame(self.notebook, bg=BG)

        self.notebook.add(self.tab_setup, text="Setup & Credentials")
        self.notebook.add(self.tab_logs, text="Live Logs & Status")
        self.notebook.add(self.tab_commands, text="Commands & Actions")
        self.notebook.add(self.tab_guide, text="How to Get Keys")

        self._build_setup_tab()
        self._build_logs_tab()
        self._build_commands_tab()
        self._build_guide_tab()

    def _make_entry_row(
        self, parent: tk.Widget, label: str, hint: str, secret: bool = False, browse: bool = False
    ) -> tk.StringVar:
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill="x", pady=6)

        lbl_frame = tk.Frame(row, bg=CARD, width=210)
        lbl_frame.pack(side="left", fill="y")
        lbl_frame.pack_propagate(False)
        tk.Label(lbl_frame, text=label, bg=CARD, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        tk.Label(lbl_frame, text=hint, bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w")

        var = tk.StringVar()
        entry = tk.Entry(
            row,
            textvariable=var,
            show="*" if secret else "",
            bg=INPUT_BG,
            fg=FG,
            insertbackground=FG,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            font=("Consolas", 10),
        )
        entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(8, 6))

        if secret:
            def _toggle() -> None:
                showing = entry.cget("show") == ""
                entry.config(show="*" if showing else "")
                btn.config(text="Show" if showing else "Hide")

            btn = tk.Button(
                row,
                text="Show",
                command=_toggle,
                bg=BORDER,
                fg=FG,
                relief="flat",
                padx=10,
                pady=4,
                font=("Segoe UI", 9),
                cursor="hand2",
            )
            btn.pack(side="right")

        if browse:
            def _pick() -> None:
                chosen = filedialog.askdirectory(initialdir=var.get() or str(config.BASE_DIR))
                if chosen:
                    var.set(str(Path(chosen).resolve()))

            tk.Button(
                row,
                text="Browse...",
                command=_pick,
                bg=BORDER,
                fg=FG,
                relief="flat",
                padx=10,
                pady=4,
                font=("Segoe UI", 9),
                cursor="hand2",
            ).pack(side="right")

        return var

    def _build_setup_tab(self) -> None:
        card = tk.Frame(self.tab_setup, bg=CARD, padx=18, pady=16)
        card.pack(fill="both", expand=True, pady=10)

        self.var_tg_token = self._make_entry_row(
            card, "Telegram Bot Token", "From @BotFather (id:secret)", secret=True
        )
        self.var_gemini_key = self._make_entry_row(
            card, "Gemini API Key", "From Google AI Studio", secret=True
        )
        self.var_ngrok_token = self._make_entry_row(
            card, "Ngrok Authtoken", "From dashboard.ngrok.com", secret=True
        )
        self.var_user_id = self._make_entry_row(
            card, "Allowed User ID", "Numeric ID from @userinfobot"
        )
        self.var_workspace = self._make_entry_row(
            card, "Default Workspace", "Starting project folder", browse=True
        )
        self.var_projects_root = self._make_entry_row(
            card, "Projects Root", "Parent folder for /workspace", browse=True
        )

        # Model selector row
        mrow = tk.Frame(card, bg=CARD)
        mrow.pack(fill="x", pady=6)
        lbl_frame = tk.Frame(mrow, bg=CARD, width=210)
        lbl_frame.pack(side="left", fill="y")
        lbl_frame.pack_propagate(False)
        tk.Label(lbl_frame, text="Default Model", bg=CARD, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        tk.Label(lbl_frame, text="Auto-falls back on error", bg=CARD, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w")

        self.var_model = tk.StringVar()
        combo = ttk.Combobox(
            mrow,
            textvariable=self.var_model,
            values=config.MODEL_PRIORITY,
            font=("Consolas", 10),
        )
        combo.pack(side="left", fill="x", expand=True, ipady=4, padx=(8, 0))

        # Action buttons
        actions = tk.Frame(card, bg=CARD)
        actions.pack(fill="x", pady=(18, 0))

        tk.Button(
            actions,
            text="Save Settings",
            command=self._save_settings,
            bg=ACCENT,
            fg="#082f49",
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=16,
            pady=8,
            cursor="hand2",
        ).pack(side="left", padx=(0, 8))

        tk.Button(
            actions,
            text="Save & Start Bot",
            command=self._save_and_start,
            bg=GREEN,
            fg="#052e16",
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=16,
            pady=8,
            cursor="hand2",
        ).pack(side="left")

        self.save_note = tk.Label(actions, text="", bg=CARD, fg=GREEN, font=("Segoe UI", 9))
        self.save_note.pack(side="right")

    def _build_logs_tab(self) -> None:
        top = tk.Frame(self.tab_logs, bg=BG, pady=8)
        top.pack(fill="x")

        self.info_label = tk.Label(
            top,
            text=f"Workspace: {state.workspace}  |  Model: {state.model}",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
        )
        self.info_label.pack(side="left")

        tk.Button(
            top,
            text="Open Log File",
            command=self._open_log_file,
            bg=CARD,
            fg=FG,
            relief="flat",
            padx=10,
            pady=4,
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side="right", padx=(6, 0))

        tk.Button(
            top,
            text="Clear View",
            command=self._clear_logs,
            bg=CARD,
            fg=FG,
            relief="flat",
            padx=10,
            pady=4,
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side="right")

        self.log_box = scrolledtext.ScrolledText(
            self.tab_logs,
            bg=INPUT_BG,
            fg="#e2e8f0",
            insertbackground=FG,
            font=("Consolas", 9),
            relief="flat",
            state="disabled",
            wrap="word",
        )
        self.log_box.pack(fill="both", expand=True, pady=(4, 0))

    def _build_commands_tab(self) -> None:
        card = tk.Frame(self.tab_commands, bg=CARD, padx=18, pady=14)
        card.pack(fill="both", expand=True, pady=10)

        tk.Label(
            card,
            text="Desktop Quick Actions",
            bg=CARD,
            fg=FG,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        actions = tk.Frame(card, bg=CARD)
        actions.pack(fill="x", pady=(0, 12))

        for title, fn in (
            ("Lock PC", self._action_lock_pc),
            ("System Health", self._action_sys_health),
            ("Open Workspace", self._action_open_workspace),
            ("Stop Previews", self._action_stop_previews),
            ("Copy BotFather Menu", self._action_copy_botfather),
        ):
            tk.Button(
                actions,
                text=title,
                command=fn,
                bg=BORDER,
                fg=ACCENT,
                relief="flat",
                padx=10,
                pady=6,
                font=("Segoe UI", 9, "bold"),
                cursor="hand2",
            ).pack(side="left", padx=(0, 8))

        tk.Label(
            card,
            text="Built-in Telegram Commands",
            bg=CARD,
            fg=FG,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        cmd_text = (
            "AI Coding & Multimodal:\n"
            "  Send any text, photo/screenshot, voice note, or file upload\n"
            "  /plan <task>         Draft & approve a step-by-step plan before editing\n"
            "  /review              AI code review of uncommitted git diff\n"
            "  /autofix <cmd>       Run test/build loop with Gemini fixes (up to 3 rounds)\n"
            "  /model [name]        Switch Gemini model live (auto-falls back on errors)\n"
            "  /safemode            Toggle read-only safe mode\n"
            "  /usage | /queue      Check daily API usage or queued prompts\n"
            "  /reset               Clear Gemini chat memory\n\n"
            "Workspaces & New Projects:\n"
            "  /newproject          Wizard (Flutter, React/Vite, Next.js, Node, Python, FastAPI, HTML)\n"
            "  /workspace [path]    Browse nested folders or switch active project\n\n"
            "Previews, Terminal & Flutter:\n"
            "  /run <cmd>           Run command with live ngrok log viewer\n"
            "  /bg <cmd> | /jobs    Run background jobs & /kill <id>\n"
            "  /preview [name] <p>  Start Web/Flutter dev server(s) with ngrok URL\n"
            "  /webshot <port|url>  Headless browser screenshot | /qr for QR code\n"
            "  /r | /R              Flutter Hot Reload / Hot Restart\n"
            "  /apk [debug|release] Build split-ABI Flutter APK & send to Telegram\n"
            "  /screenshot          Capture Android device/emulator screen via ADB\n"
            "  /stop [name]         Stop active preview/process and close ngrok\n\n"
            "Files, Git, Docker & System:\n"
            "  /ls | /cat | /tail | /grep | /getfile | /zip | /db | /curl | /clean | /audit\n"
            "  /diff | /commit | /push | /branch | /undo | /pr | /issues\n"
            "  /docker | /deploy | /macro | /in | /every | /timers\n"
            "  /dash | /status | /sys | /doctor | /ports | /killport | /setenv | /clip | /copy | /lock | /logs"
        )
        box = scrolledtext.ScrolledText(
            card,
            bg=INPUT_BG,
            fg="#e2e8f0",
            font=("Consolas", 9),
            relief="flat",
            padx=12,
            pady=10,
            wrap="word",
        )
        box.insert("1.0", cmd_text)
        box.config(state="disabled")
        box.pack(fill="both", expand=True)

    def _action_lock_pc(self) -> None:
        if os.name == "nt":
            import ctypes

            ctypes.windll.user32.LockWorkStation()

    def _action_sys_health(self) -> None:
        stats = services.get_system_stats()
        laptop = services.get_laptop_state()
        messagebox.showinfo(
            "System Health",
            f"Laptop: {laptop}\nRAM: {stats['ram']}\nDisk: {stats['disk']}",
        )

    def _action_open_workspace(self) -> None:
        if state.workspace.exists():
            os.startfile(str(state.workspace))
        else:
            messagebox.showwarning("Workspace", f"Folder not found: {state.workspace}")

    def _action_stop_previews(self) -> None:
        for name in list(state.previews.keys()):
            services.stop_preview_by_name(name)
        if state.active_process and state.active_process.poll() is None:
            services.kill_process_tree(state.active_process)
            state.active_process = None
        services.close_active_tunnel()
        state.active_cmd_label = None
        messagebox.showinfo("Stopped", "Stopped all active previews and tunnels.")

    def _action_copy_botfather(self) -> None:
        menu = "\n".join([
            "start - Start the bot and show commands",
            "help - Show all available commands",
            "dash - Open one-tap control dashboard",
            "newproject - Create a new project from templates",
            "workspace - Browse and switch active workspace",
            "model - Switch Gemini model without restarting",
            "safemode - Toggle read-only safe mode",
            "plan - Draft and approve a plan before editing",
            "review - AI code review of git diff",
            "autofix - Run test/build loop with Gemini fixes",
            "run - Run a terminal command with live ngrok logs",
            "bg - Run a command in the background",
            "jobs - List background jobs",
            "preview - Start Web or Flutter dev server with live UI link",
            "webshot - Capture a headless browser screenshot",
            "r - Flutter hot reload",
            "hotrestart - Flutter hot restart",
            "apk - Build split-ABI Flutter Android APK",
            "screenshot - Capture Android screen via ADB",
            "diff - Show uncommitted git changes",
            "commit - Interactive AI commit with confirm/edit",
            "push - Push current branch to remote",
            "lock - Lock the Windows workstation",
            "sys - Show CPU, RAM, disk, and battery health",
            "stop - Stop active command or preview and close ngrok",
            "status - Check laptop state, uptime, workspace, and previews",
            "logs - View recent bot log lines",
            "reset - Clear Gemini chat memory",
        ])
        self.root.clipboard_clear()
        self.root.clipboard_append(menu)
        messagebox.showinfo("Copied", "BotFather /setcommands list copied to clipboard!")

    def _build_guide_tab(self) -> None:
        card = tk.Frame(self.tab_guide, bg=CARD, padx=18, pady=16)
        card.pack(fill="both", expand=True, pady=10)

        links = tk.Frame(card, bg=CARD)
        links.pack(fill="x", pady=(0, 12))

        for title, url in (
            ("Open @BotFather", "https://t.me/BotFather"),
            ("Open @userinfobot", "https://t.me/userinfobot"),
            ("Open Google AI Studio", "https://aistudio.google.com/apikey"),
            ("Open ngrok Dashboard", "https://dashboard.ngrok.com/get-started/your-authtoken"),
        ):
            tk.Button(
                links,
                text=title,
                command=lambda u=url: webbrowser.open(u),
                bg=BORDER,
                fg=ACCENT,
                relief="flat",
                padx=10,
                pady=6,
                font=("Segoe UI", 9, "bold"),
                cursor="hand2",
            ).pack(side="left", padx=(0, 8))

        guide_text = (
            "1. TELEGRAM_TOKEN (from @BotFather)\n"
            "   - Open @BotFather in Telegram, send /newbot, and follow the prompts.\n"
            "   - Copy the FULL token including the numeric ID and ':' (e.g. 1234567890:AAH...).\n\n"
            "2. ALLOWED_USER_ID (from @userinfobot)\n"
            "   - Message @userinfobot in Telegram and copy your numeric Id.\n"
            "   - Only this Telegram user ID can control your PC.\n\n"
            "3. GEMINI_API_KEY (from Google AI Studio)\n"
            "   - Click 'Open Google AI Studio', sign in, and click 'Create API key'.\n\n"
            "4. NGROK_AUTHTOKEN (from ngrok Dashboard)\n"
            "   - Sign up at ngrok.com and copy your authtoken.\n"
            "   - Windows tip: if Windows Defender blocks ngrok.exe on first run, exclude\n"
            "     C:\\Users\\<you>\\AppData\\Local\\ngrok in Windows Security.\n\n"
            "5. WORKSPACE & PROJECTS_ROOT\n"
            "   - Pick your default coding folder (and parent root like D:\\ for /workspace).\n"
            "   - Click 'Save & Start Bot', then open Telegram and send /help or /dash!"
        )
        box = tk.Text(
            card,
            bg=INPUT_BG,
            fg="#e2e8f0",
            font=("Segoe UI", 10),
            relief="flat",
            padx=14,
            pady=12,
            wrap="word",
        )
        box.insert("1.0", guide_text)
        box.config(state="disabled")
        box.pack(fill="both", expand=True)

    def _attach_logger(self) -> None:
        qh = _QueueLogHandler(self.log_queue)
        qh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        logging.getLogger().addHandler(qh)

    def _poll_logs(self) -> None:
        flushed = False
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            if not flushed:
                self.log_box.config(state="normal")
                flushed = True
            self.log_box.insert("end", line + "\n")
        if flushed:
            self.log_box.see("end")
            self.log_box.config(state="disabled")

        self.info_label.config(text=f"Workspace: {state.workspace}  |  Model: {state.model}")
        self.root.after(200, self._poll_logs)

    def _clear_logs(self) -> None:
        self.log_box.config(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.config(state="disabled")

    def _open_log_file(self) -> None:
        if config.LOG_FILE.exists():
            os.startfile(str(config.LOG_FILE))
        else:
            messagebox.showinfo("Logs", "No log file created yet.")

    def _load_fields(self) -> None:
        self.var_tg_token.set(config.TELEGRAM_TOKEN)
        self.var_gemini_key.set(config.GEMINI_API_KEY)
        self.var_ngrok_token.set(config.NGROK_AUTHTOKEN)
        self.var_user_id.set(str(config.ALLOWED_USER_ID or ""))
        self.var_workspace.set(str(config.INITIAL_WORKSPACE))
        self.var_projects_root.set(str(config.PROJECTS_ROOT))
        self.var_model.set(config.MODEL)

    def _save_settings(self) -> bool:
        values = {
            "TELEGRAM_TOKEN": self.var_tg_token.get(),
            "GEMINI_API_KEY": self.var_gemini_key.get(),
            "NGROK_AUTHTOKEN": self.var_ngrok_token.get(),
            "ALLOWED_USER_ID": self.var_user_id.get(),
            "WORKSPACE": self.var_workspace.get(),
            "PROJECTS_ROOT": self.var_projects_root.get(),
            "MODEL": self.var_model.get() or "gemini-4-hydrogen",
        }
        config.save_env(values)
        state.workspace = config.INITIAL_WORKSPACE
        state.model = config.MODEL
        agent.reset_client()
        missing = config.missing_required_keys()
        if missing:
            self.save_note.config(text=f"Saved (missing: {', '.join(missing)})", fg=RED)
            messagebox.showwarning(
                "Incomplete Credentials",
                f"Settings saved to {config.ENV_PATH}, but these fields need valid values:\n\n"
                + ", ".join(missing),
            )
            return False
        self.save_note.config(text="Saved to .env!", fg=GREEN)
        return True

    def _save_and_start(self) -> None:
        if self._save_settings():
            self.start_bot()

    def _set_running_ui(self, is_running: bool) -> None:
        self.running = is_running
        if is_running:
            self.status_label.config(text="● Running", fg=GREEN)
            self.start_btn.config(state="disabled", bg=CARD, fg=MUTED)
            self.stop_btn.config(state="normal", bg=RED, fg=FG)
        else:
            self.status_label.config(text="● Offline", fg=MUTED)
            self.start_btn.config(state="normal", bg=GREEN, fg="#052e16")
            self.stop_btn.config(state="disabled", bg=CARD, fg=MUTED)

    def start_bot(self) -> None:
        if self.running:
            return
        missing = config.missing_required_keys()
        if missing:
            self.notebook.select(self.tab_setup)
            messagebox.showwarning(
                "Setup Required",
                "Please fill in all required credentials first:\n\n" + ", ".join(missing),
            )
            return

        self._set_running_ui(True)
        self.notebook.select(self.tab_logs)
        self.bot_thread = threading.Thread(target=self._run_bot_thread, daemon=True)
        self.bot_thread.start()

    def _run_bot_thread(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self.bot_loop = loop
        crash_reason: str | None = None
        try:
            config.configure_ngrok()
            state.workspace = config.INITIAL_WORKSPACE
            state.model = config.MODEL
            agent.reset_client()
            agent.reset_chat()
            app = self.build_app_fn()
            self.bot_app = app

            async def _runner() -> None:
                await app.initialize()
                if app.post_init:
                    await app.post_init(app)
                await app.start()
                await app.updater.start_polling(bootstrap_retries=-1)
                while self.running:
                    await asyncio.sleep(0.5)
                await app.updater.stop()
                await app.stop()
                await app.shutdown()

            loop.run_until_complete(_runner())
        except Exception as exc:
            crash_reason = f"{type(exc).__name__}: {str(exc)[:300]}"
            config.logger.exception("Bot stopped with error")
        finally:
            for name in list(state.previews.keys()):
                services.stop_preview_by_name(name)
            if state.active_process and state.active_process.poll() is None:
                services.kill_process_tree(state.active_process)
                state.active_process = None
            services.close_active_tunnel()
            if crash_reason:
                self.notify_shutdown_fn(f"Bot crashed and stopped: {crash_reason}")
            else:
                self.notify_shutdown_fn("Bot stopped (offline).")
            self.bot_app = None
            self.bot_loop = None
            loop.close()
            try:
                self.root.after(0, lambda: self._set_running_ui(False))
            except Exception:
                pass

    def stop_bot(self) -> None:
        if not self.running:
            return
        config.logger.info("Stopping bot from UI...")
        self.running = False

    def _on_close(self) -> None:
        if self.running:
            self.stop_bot()
            if self.bot_thread and self.bot_thread.is_alive():
                self.bot_thread.join(timeout=4)
        self.root.destroy()

    def run(self) -> None:
        if not config.missing_required_keys():
            self.start_bot()
        self.root.mainloop()
