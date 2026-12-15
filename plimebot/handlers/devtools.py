import asyncio
import io
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import uuid
import zipfile
from collections import deque
from pathlib import Path

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from plimebot import agent, config, security, services, tools
from plimebot.state import state

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "build", ".dart_tool", "__pycache__"}


async def handle_sys(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    stats = services.get_system_stats()
    laptop = services.get_laptop_state()
    await update.message.reply_text(
        f"System Health:\n"
        f"Laptop: {laptop}\n"
        f"RAM: {stats['ram']}\n"
        f"Disk: {stats['disk']}"
    )


async def handle_usage(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    await update.message.reply_text(agent.get_usage_summary())


def _parse_duration(spec: str) -> int | None:
    m = re.fullmatch(r"(\d+)([smh]?)", spec.strip().lower())
    if not m:
        return None
    val = int(m.group(1))
    unit = m.group(2) or "s"
    mult = {"s": 1, "m": 60, "h": 3600}[unit]
    return val * mult


async def _run_scheduled_action(bot, action: str) -> None:
    if action.strip() == "/stop":
        for name in list(state.previews.keys()):
            services.stop_preview_by_name(name)
        if state.active_process and state.active_process.poll() is None:
            services.kill_process_tree(state.active_process)
            state.active_process = None
        services.close_active_tunnel()
        await bot.send_message(chat_id=config.ALLOWED_USER_ID, text="Scheduled /stop executed.")
        return

    res = await asyncio.to_thread(
        subprocess.run,
        action,
        shell=True,
        cwd=state.workspace,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = security.redact_secrets((res.stdout + "\n" + res.stderr).strip())[-2500:]
    await bot.send_message(
        chat_id=config.ALLOWED_USER_ID,
        text=f"Timer `{action}` finished (exit {res.returncode}):\n{out or '(No output)'}",
        parse_mode="Markdown",
    )


async def handle_in(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args or len(context.args) < 2:
        await update.message.reply_text("Usage: /in <10s|5m|1h> <command or /stop>")
        return
    seconds = _parse_duration(context.args[0])
    if not seconds or seconds <= 0:
        await update.message.reply_text("Invalid delay. Examples: 30s, 10m, 1h")
        return
    action = " ".join(context.args[1:])
    tid = uuid.uuid4().hex[:6]

    async def _job() -> None:
        try:
            await asyncio.sleep(seconds)
            await _run_scheduled_action(update.get_bot(), action)
        except asyncio.CancelledError:
            pass
        finally:
            state.timers.pop(tid, None)

    task = asyncio.create_task(_job())
    state.timers[tid] = {"kind": "once", "spec": context.args[0], "action": action, "task": task}
    await update.message.reply_text(f"Scheduled `{tid}` in {context.args[0]}: `{action}`", parse_mode="Markdown")


async def handle_every(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args or len(context.args) < 2:
        await update.message.reply_text("Usage: /every <10m|1h> <command>")
        return
    seconds = _parse_duration(context.args[0])
    if not seconds or seconds < 30:
        await update.message.reply_text("Interval must be at least 30s (e.g. 5m, 1h).")
        return
    action = " ".join(context.args[1:])
    tid = uuid.uuid4().hex[:6]

    async def _loop() -> None:
        try:
            while True:
                await asyncio.sleep(seconds)
                await _run_scheduled_action(update.get_bot(), action)
        except asyncio.CancelledError:
            pass
        finally:
            state.timers.pop(tid, None)

    task = asyncio.create_task(_loop())
    state.timers[tid] = {"kind": "every", "spec": context.args[0], "action": action, "task": task}
    await update.message.reply_text(f"Recurring timer `{tid}` every {context.args[0]}: `{action}`", parse_mode="Markdown")


async def handle_timers(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not state.timers:
        await update.message.reply_text("No active timers.")
        return
    lines = [
        f"- `{tid}` ({t['kind']} {t['spec']}): `{t['action']}`"
        for tid, t in state.timers.items()
    ]
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def handle_canceltimer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: /canceltimer <id>")
        return
    tid = context.args[0].strip()
    entry = state.timers.pop(tid, None)
    if not entry:
        await update.message.reply_text(f"Timer '{tid}' not found.")
        return
    entry["task"].cancel()
    await update.message.reply_text(f"Cancelled timer `{tid}`.", parse_mode="Markdown")


def _build_ls_view(subdir: str) -> tuple[str, InlineKeyboardMarkup]:
    folder = tools.safe_path(subdir)
    entries = sorted(
        [p for p in folder.iterdir() if p.name not in SKIP_DIRS],
        key=lambda p: (not p.is_dir(), p.name.lower()),
    )
    rel = "." if folder == state.workspace else str(folder.relative_to(state.workspace)).replace("\\", "/")
    lines = [f"Directory: {rel}"]
    buttons = []
    if folder != state.workspace:
        parent_rel = "." if folder.parent == state.workspace else str(folder.parent.relative_to(state.workspace)).replace("\\", "/")
        buttons.append([InlineKeyboardButton(".. (up)", callback_data=f"ls:{parent_rel}")])

    for p in entries[:15]:
        p_rel = str(p.relative_to(state.workspace)).replace("\\", "/")
        if p.is_dir():
            lines.append(f"[DIR]  {p.name}/")
            if len(f"ls:{p_rel}".encode("utf-8")) <= 64:
                buttons.append([InlineKeyboardButton(f"[DIR] {p.name}/", callback_data=f"ls:{p_rel}")])
        else:
            lines.append(f"[FILE] {p.name}")
            if len(f"cat:{p_rel}".encode("utf-8")) <= 64:
                buttons.append([InlineKeyboardButton(f"[FILE] {p.name}", callback_data=f"cat:{p_rel}")])
    return "\n".join(lines[:35]), InlineKeyboardMarkup(buttons[:15])


async def handle_ls(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    subdir = " ".join(context.args).strip() if context.args else "."
    try:
        text, markup = _build_ls_view(subdir)
    except Exception as exc:
        await update.message.reply_text(str(exc))
        return
    await update.message.reply_text(text, reply_markup=markup if markup.inline_keyboard else None)


async def handle_ls_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return
    await query.answer()
    subdir = (query.data or "ls:.").split(":", 1)[1]
    try:
        text, markup = _build_ls_view(subdir)
        await query.edit_message_text(text, reply_markup=markup if markup.inline_keyboard else None)
    except Exception as exc:
        await query.edit_message_text(str(exc))


async def handle_cat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: /cat <file> [start-end]")
        return
    rel = context.args[0]
    start_line, end_line = 1, 80
    if len(context.args) >= 2 and "-" in context.args[1]:
        a, b = context.args[1].split("-", 1)
        if a.isdigit() and b.isdigit():
            start_line, end_line = max(1, int(a)), min(int(b), int(a) + 120)

    try:
        target = tools.safe_path(rel)
    except ValueError as exc:
        await update.message.reply_text(str(exc))
        return
    if not target.is_file():
        await update.message.reply_text(f"File not found: {rel}")
        return

    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    slice_lines = lines[start_line - 1 : end_line]
    numbered = "\n".join(f"{start_line + i}: {ln}" for i, ln in enumerate(slice_lines))
    numbered = security.redact_secrets(numbered)
    if len(numbered) > 3900:
        numbered = numbered[:3900] + "\n... (truncated)"
    await update.message.reply_text(numbered or "(Empty file)")


async def handle_cat_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return
    await query.answer()
    rel = (query.data or "").split(":", 1)[1]
    try:
        target = tools.safe_path(rel)
    except ValueError as exc:
        await query.message.reply_text(str(exc))
        return
    if not target.is_file():
        await query.message.reply_text(f"File not found: {rel}")
        return
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()[:80]
    numbered = "\n".join(f"{i}: {ln}" for i, ln in enumerate(lines, 1))
    numbered = security.redact_secrets(numbered)
    if len(numbered) > 3900:
        numbered = numbered[:3900] + "\n... (truncated)"
    await query.message.reply_text(f"{rel}:\n{numbered or '(Empty file)'}")


async def handle_tail(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: /tail <relative_file> [lines]")
        return
    rel = context.args[0]
    n = int(context.args[1]) if (len(context.args) >= 2 and context.args[1].isdigit()) else 30
    n = min(max(n, 5), 100)
    try:
        target = tools.safe_path(rel)
    except ValueError as exc:
        await update.message.reply_text(str(exc))
        return
    if not target.is_file():
        await update.message.reply_text(f"File not found: {rel}")
        return
    with target.open("r", encoding="utf-8", errors="replace") as f:
        text = security.redact_secrets("".join(deque(f, maxlen=n)).strip())[-3800:] or "(Empty)"
    cb = f"tail:{n}:{rel}"
    kb = [[InlineKeyboardButton("Refresh", callback_data=cb)]] if len(cb.encode("utf-8")) <= 64 else []
    await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(kb) if kb else None)


async def handle_tail_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return
    await query.answer()
    _, n_str, rel = (query.data or "").split(":", 2)
    target = tools.safe_path(rel)
    if not target.is_file():
        await query.edit_message_text(f"File not found: {rel}")
        return
    with target.open("r", encoding="utf-8", errors="replace") as f:
        text = security.redact_secrets("".join(deque(f, maxlen=int(n_str))).strip())[-3800:] or "(Empty)"
    kb = [[InlineKeyboardButton("Refresh", callback_data=query.data)]]
    try:
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb))
    except Exception:
        pass


async def handle_grep(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: /grep <pattern>")
        return
    pattern = " ".join(context.args)
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error:
        rx = re.compile(re.escape(pattern), re.IGNORECASE)

    matches: list[str] = []
    for p in state.workspace.rglob("*"):
        if not p.is_file() or any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.stat().st_size > 512 * 1024:
            continue
        try:
            for idx, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if rx.search(line):
                    rel = p.relative_to(state.workspace)
                    matches.append(f"{rel}:{idx}: {line.strip()[:120]}")
                    if len(matches) >= 40:
                        break
        except Exception:
            continue
        if len(matches) >= 40:
            break

    out = security.redact_secrets("\n".join(matches)) or "No matches found."
    await update.message.reply_text(out[:3900])


async def handle_qr(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    target = " ".join(context.args).strip() if context.args else (state.active_tunnel_url or "")
    if target.isdigit():
        target = f"http://127.0.0.1:{target}"
    if not target:
        await update.message.reply_text("Usage: /qr <url_or_port> (or start a /preview first)")
        return
    resp = await asyncio.to_thread(
        httpx.get,
        "https://api.qrserver.com/v1/create-qr-code/",
        params={"size": "320x320", "data": target},
        timeout=15,
    )
    if resp.status_code != 200:
        await update.message.reply_text(f"QR generation failed (HTTP {resp.status_code}).")
        return
    await update.message.reply_photo(photo=io.BytesIO(resp.content), caption=f"QR: {target}")


async def handle_db(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: /db [db_file] <SELECT_or_PRAGMA_query>")
        return

    first = context.args[0]
    if first.endswith((".db", ".sqlite", ".sqlite3")) and len(context.args) >= 2:
        db_path = tools.safe_path(first)
        sql = " ".join(context.args[1:])
    else:
        dbs = [
            p for p in state.workspace.rglob("*")
            if p.is_file() and p.suffix in (".db", ".sqlite", ".sqlite3") and not any(s in SKIP_DIRS for s in p.parts)
        ]
        if not dbs:
            await update.message.reply_text("No .db/.sqlite file found in workspace.")
            return
        db_path = dbs[0]
        sql = " ".join(context.args)

    if not sql.strip().lower().startswith(("select", "pragma", "with", "explain")):
        await update.message.reply_text("Only read-only queries (SELECT, PRAGMA, WITH, EXPLAIN) are allowed.")
        return

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        cur = conn.execute(sql)
        cols = [d[0] for d in (cur.description or [])]
        rows = cur.fetchmany(25)
        conn.close()
    except Exception as exc:
        await update.message.reply_text(f"DB error: {exc}")
        return

    header = " | ".join(cols)
    body = "\n".join(" | ".join(str(v) for v in row) for row in rows)
    out = f"DB: {db_path.name}\n{header}\n{'-' * min(len(header), 40)}\n{body or '(0 rows)'}"
    await update.message.reply_text(out[:3900])


async def handle_curl(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args or len(context.args) < 2:
        await update.message.reply_text("Usage: /curl <GET|POST|PUT|DELETE> <url_or_8000/path> [json_body]")
        return

    method = context.args[0].upper()
    raw_url = context.args[1]
    if raw_url.startswith(":"):
        url = f"http://127.0.0.1{raw_url}"
    elif re.match(r"^\d+(/|$)", raw_url):
        url = f"http://127.0.0.1:{raw_url}"
    elif not raw_url.startswith(("http://", "https://")):
        url = f"http://{raw_url}"
    else:
        url = raw_url

    body_str = " ".join(context.args[2:]).strip() if len(context.args) > 2 else None
    json_data = None
    content = None
    if body_str:
        try:
            json_data = json.loads(body_str)
        except json.JSONDecodeError:
            content = body_str

    try:
        resp = await asyncio.to_thread(
            httpx.request, method, url, json=json_data, content=content, timeout=20
        )
        body = resp.text
        try:
            body = json.dumps(resp.json(), indent=2)
        except Exception:
            pass
        out = security.redact_secrets(f"HTTP {resp.status_code}\n\n{body}")
        await update.message.reply_text(out[:3900])
    except Exception as exc:
        await update.message.reply_text(f"Request error: {exc}")


async def handle_doctor(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    await update.message.reply_text("Running toolchain check...")
    checks = [
        ("python", "python --version"),
        ("node", "node --version"),
        ("npm", "npm --version"),
        ("git", "git --version"),
        ("flutter", "flutter --version"),
        ("adb", "adb version"),
        ("docker", "docker --version"),
        ("gh", "gh --version"),
    ]
    lines = []
    for name, cmd in checks:
        bin_path = shutil.which(name)
        if not bin_path:
            lines.append(f"- {name}: MISSING")
            continue
        res = await asyncio.to_thread(
            subprocess.run, cmd, shell=True, capture_output=True, text=True, timeout=10
        )
        first_line = (res.stdout or res.stderr or "OK").splitlines()[0][:60]
        lines.append(f"- {name}: {first_line}")

    try:
        r = await asyncio.to_thread(httpx.get, "https://api.telegram.org", timeout=8)
        lines.append(f"- telegram_api: OK ({r.status_code})")
    except Exception as exc:
        lines.append(f"- telegram_api: FAIL ({exc})")

    await update.message.reply_text("Toolchain Doctor:\n" + "\n".join(lines))


async def handle_clean(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    targets = {"build", ".dart_tool", "__pycache__", ".pytest_cache"}
    removed = 0
    freed = 0
    for p in list(state.workspace.rglob("*")):
        if p.is_dir() and p.name in targets and ".venv" not in p.parts:
            size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            shutil.rmtree(p, ignore_errors=True)
            removed += 1
            freed += size
    await update.message.reply_text(
        f"Cleaned {removed} cache/build folders (freed {freed / (1024 * 1024):.1f} MB)."
    )


async def handle_audit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if (state.workspace / "package.json").exists():
        cmd = "npm audit --omit=dev"
    elif (state.workspace / "pubspec.yaml").exists():
        cmd = "flutter pub outdated"
    elif (state.workspace / "requirements.txt").exists():
        cmd = "pip check"
    else:
        await update.message.reply_text("No package.json, pubspec.yaml, or requirements.txt found.")
        return

    await update.message.reply_text(f"Running `{cmd}`...", parse_mode="Markdown")
    res = await asyncio.to_thread(
        subprocess.run, cmd, shell=True, cwd=state.workspace, capture_output=True, text=True, timeout=60
    )
    out = security.redact_secrets((res.stdout + "\n" + res.stderr).strip())[-3800:] or "No issues reported."
    await update.message.reply_text(out)


async def handle_zip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    await update.message.reply_text("Zipping workspace...")
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
        zip_path = Path(tmp.name)

    try:
        def _build_zip() -> None:
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for p in state.workspace.rglob("*"):
                    if p.is_file() and not any(part in SKIP_DIRS for part in p.parts):
                        zf.write(p, p.relative_to(state.workspace))

        await asyncio.to_thread(_build_zip)
        size = zip_path.stat().st_size
        if size > config.TELEGRAM_MAX_UPLOAD_BYTES:
            await update.message.reply_text(
                f"Zip is {size / (1024 * 1024):.1f} MB (exceeds Telegram's 50 MB limit)."
            )
            return
        with zip_path.open("rb") as f:
            await update.message.reply_document(
                document=f,
                filename=f"{state.workspace.name}.zip",
                caption=f"Workspace backup ({size / 1024:.0f} KB)",
            )
    finally:
        zip_path.unlink(missing_ok=True)
