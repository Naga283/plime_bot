import asyncio
import json
import os
import shutil
import subprocess

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from plimebot import agent, config, security
from plimebot.handlers.messages import run_prompt_with_progress
from plimebot.state import state

MACROS_FILE = config.CHAT_HISTORY_DIR / "macros.json"


async def handle_plan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not context.args:
        await update.message.reply_text("Usage: /plan <task description>")
        return

    task = " ".join(context.args)
    context.user_data["pending_plan_task"] = task
    prev_safe = state.safe_mode
    state.safe_mode = True
    try:
        status_msg = await update.message.reply_text("Inspecting workspace and drafting plan...")
        async with state.chat_lock:
            plan_text = await asyncio.to_thread(
                agent.run_agent,
                f"Do NOT edit any files or run commands. Inspect the workspace with list_files/read_file and produce a concise step-by-step plan for: {task}",
            )
    finally:
        state.safe_mode = prev_safe

    kb = [[
        InlineKeyboardButton("Approve & Execute", callback_data="plan:run"),
        InlineKeyboardButton("Cancel", callback_data="plan:cancel"),
    ]]
    await status_msg.edit_text(
        security.redact_secrets(plan_text)[:3800],
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def handle_plan_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return
    await query.answer()
    action = (query.data or "").split(":", 1)[1]
    task = context.user_data.pop("pending_plan_task", None)
    if action == "cancel" or not task:
        await query.edit_message_text("Plan cancelled.")
        return

    await query.edit_message_text(f"Approved plan. Executing: {task[:200]}...")
    async with state.chat_lock:
        reply = await asyncio.to_thread(
            agent.run_agent,
            f"Execute the approved plan now for: {task}",
        )
    reply = security.redact_secrets(reply)
    for i in range(0, len(reply), 4000):
        await query.message.reply_text(reply[i : i + 4000])


async def handle_pr(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not shutil.which("gh"):
        await update.message.reply_text("GitHub CLI (`gh`) not found in PATH.")
        return

    args = " ".join(context.args).strip() if context.args else ""
    if not args:
        cmd = "gh pr list"
    elif args.startswith("create"):
        cmd = f"gh pr {args}"
    else:
        cmd = f'gh pr create --fill --title "{args}"'

    res = await asyncio.to_thread(
        subprocess.run, cmd, shell=True, cwd=state.workspace, capture_output=True, text=True, timeout=30
    )
    out = security.redact_secrets((res.stdout or res.stderr or "").strip()) or "(No output)"
    await update.message.reply_text(out[:3900])


async def handle_issues(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not shutil.which("gh"):
        await update.message.reply_text("GitHub CLI (`gh`) not found in PATH.")
        return

    res = await asyncio.to_thread(
        subprocess.run,
        "gh issue list --limit 15",
        shell=True,
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=20,
    )
    out = security.redact_secrets((res.stdout or res.stderr or "").strip()) or "No open issues."
    await update.message.reply_text(out[:3900])


def _load_macros() -> dict[str, str]:
    if not MACROS_FILE.exists():
        return {}
    try:
        return json.loads(MACROS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_macros(macros: dict[str, str]) -> None:
    config.CHAT_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    MACROS_FILE.write_text(json.dumps(macros, indent=2), encoding="utf-8")


async def handle_macro(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    macros = _load_macros()
    if not context.args:
        if not macros:
            await update.message.reply_text("No macros saved.\nSave one: `/macro test pytest -q`", parse_mode="Markdown")
            return
        lines = [f"- `{k}`: `{v}`" for k, v in sorted(macros.items())]
        await update.message.reply_text("Saved macros:\n" + "\n".join(lines), parse_mode="Markdown")
        return

    name = context.args[0].strip()
    if len(context.args) >= 2:
        cmd = " ".join(context.args[1:])
        macros[name] = cmd
        _save_macros(macros)
        await update.message.reply_text(f"Saved macro `{name}` -> `{cmd}`", parse_mode="Markdown")
        return

    cmd = macros.get(name)
    if not cmd:
        await update.message.reply_text(f"Macro '{name}' not found. Send `/macro` to list.")
        return

    await update.message.reply_text(f"Running macro `{name}` (`{cmd}`)...", parse_mode="Markdown")
    res = await asyncio.to_thread(
        subprocess.run,
        cmd,
        shell=True,
        cwd=state.workspace,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = security.redact_secrets((res.stdout + "\n" + res.stderr).strip())[-3500:] or "(No output)"
    await update.message.reply_text(f"Exit {res.returncode}:\n{out}")


async def handle_clip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if os.name != "nt":
        await update.message.reply_text("/clip is currently Windows-only.")
        return
    res = await asyncio.to_thread(
        subprocess.run,
        ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    out = security.redact_secrets((res.stdout or "").strip()) or "(Clipboard is empty)"
    await update.message.reply_text(out[:3900])


async def handle_copy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if os.name != "nt":
        await update.message.reply_text("/copy is currently Windows-only.")
        return
    if not context.args:
        await update.message.reply_text("Usage: /copy <text>")
        return
    text = " ".join(context.args)
    await asyncio.to_thread(
        subprocess.run,
        ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"],
        input=text,
        text=True,
        timeout=10,
    )
    await update.message.reply_text("Copied to Windows clipboard.")


async def handle_docker(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not shutil.which("docker"):
        await update.message.reply_text("`docker` not found in PATH.")
        return

    sub = " ".join(context.args).strip() if context.args else "ps"
    if sub == "up":
        cmd = "docker compose up -d"
    elif sub == "down":
        cmd = "docker compose down"
    elif sub.startswith("logs "):
        cmd = f"docker logs --tail 40 {sub[5:].strip()}"
    else:
        cmd = f"docker {sub}"

    res = await asyncio.to_thread(
        subprocess.run, cmd, shell=True, cwd=state.workspace, capture_output=True, text=True, timeout=60
    )
    out = security.redact_secrets((res.stdout + "\n" + res.stderr).strip())[-3800:] or "(No output)"
    await update.message.reply_text(out)


async def handle_deploy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    target = context.args[0].lower() if context.args else ""
    if not target:
        if (state.workspace / "vercel.json").exists():
            target = "vercel"
        elif (state.workspace / "firebase.json").exists():
            target = "firebase"
        elif (state.workspace / "wrangler.toml").exists() or (state.workspace / "wrangler.jsonc").exists():
            target = "wrangler"
        else:
            await update.message.reply_text("Usage: /deploy <vercel|firebase|wrangler>")
            return

    cmds = {
        "vercel": "vercel --prod --yes",
        "firebase": "firebase deploy",
        "wrangler": "npx wrangler deploy",
    }
    cmd = cmds.get(target)
    if not cmd:
        await update.message.reply_text("Supported targets: vercel, firebase, wrangler")
        return

    await update.message.reply_text(f"Deploying with `{cmd}`...", parse_mode="Markdown")
    res = await asyncio.to_thread(
        subprocess.run,
        cmd,
        shell=True,
        cwd=state.workspace,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=180,
    )
    out = security.redact_secrets((res.stdout + "\n" + res.stderr).strip())[-3500:] or "(No output)"
    await update.message.reply_text(f"Deploy finished (exit {res.returncode}):\n{out}")


async def handle_queue(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    if not state.pending_prompts:
        await update.message.reply_text("Prompt queue is empty.")
        return
    lines = [f"{i}. {p[:80]}" for i, p in enumerate(state.pending_prompts, 1)]
    await update.message.reply_text("Queued prompts:\n" + "\n".join(lines))


async def handle_review(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    res = await asyncio.to_thread(
        subprocess.run,
        "git diff",
        shell=True,
        cwd=state.workspace,
        capture_output=True,
        text=True,
        timeout=15,
    )
    diff = security.redact_secrets((res.stdout or "").strip())
    if not diff:
        await update.message.reply_text("No uncommitted changes to review (`git diff` is empty).")
        return

    status_msg = await update.message.reply_text("Reviewing git diff...")
    prev_safe = state.safe_mode
    state.safe_mode = True
    try:
        async with state.chat_lock:
            review = await asyncio.to_thread(
                agent.run_agent,
                "Review this git diff for bugs, security issues, missing edge cases, and code quality. Do NOT edit files.\n\n"
                + diff[:12000],
            )
    finally:
        state.safe_mode = prev_safe

    review = security.redact_secrets(review)
    await status_msg.edit_text("Code Review:")
    for i in range(0, len(review), 4000):
        await update.message.reply_text(review[i : i + 4000])


async def handle_dash(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    kb = [
        [
            InlineKeyboardButton("Status", callback_data="dash:status"),
            InlineKeyboardButton("Sys", callback_data="dash:sys"),
            InlineKeyboardButton("Ports", callback_data="dash:ports"),
        ],
        [
            InlineKeyboardButton("Diff", callback_data="dash:diff"),
            InlineKeyboardButton("Jobs", callback_data="dash:jobs"),
            InlineKeyboardButton("Usage", callback_data="dash:usage"),
        ],
        [
            InlineKeyboardButton("Stop All", callback_data="dash:stopall"),
            InlineKeyboardButton("Lock PC", callback_data="dash:lock"),
        ],
    ]
    await update.message.reply_text(
        f"Plimebot Control Dashboard\nWorkspace: {state.workspace.name}",
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def handle_dash_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return
    await query.answer()
    action = (query.data or "").split(":", 1)[1]
    msg = query.message

    if action == "status":
        import time
        from plimebot import services

        uptime = services.format_uptime(time.monotonic() - config.START_TIME)
        running = state.active_cmd_label if (state.active_process and state.active_process.poll() is None) else "None"
        await msg.reply_text(
            f"Status: Online | {services.get_laptop_state()}\n"
            f"Model: {state.model} | Safe Mode: {'ON' if state.safe_mode else 'OFF'}\n"
            f"Workspace: {state.workspace}\nActive: {running}\nUptime: {uptime}"
        )
    elif action == "sys":
        from plimebot import services

        stats = services.get_system_stats()
        await msg.reply_text(f"RAM: {stats['ram']}\nDisk: {stats['disk']}")
    elif action == "ports":
        res = await asyncio.to_thread(
            subprocess.run, "netstat -ano -p TCP", shell=True, capture_output=True, text=True, timeout=10
        )
        lines = [ln.strip() for ln in (res.stdout or "").splitlines() if "LISTENING" in ln]
        await msg.reply_text("\n".join(lines[:25]) or "No listening ports.")
    elif action == "diff":
        res = await asyncio.to_thread(
            subprocess.run, "git diff --stat", shell=True, cwd=state.workspace, capture_output=True, text=True, timeout=10
        )
        await msg.reply_text(security.redact_secrets((res.stdout or "").strip())[:3800] or "No uncommitted changes.")
    elif action == "jobs":
        if not state.jobs:
            await msg.reply_text("No background jobs.")
        else:
            lines = [f"- {jid} [{j['status']}]: {j['cmd'][:50]}" for jid, j in list(state.jobs.items())[-10:]]
            await msg.reply_text("\n".join(lines))
    elif action == "usage":
        await msg.reply_text(agent.get_usage_summary())
    elif action == "stopall":
        from plimebot import services

        for name in list(state.previews.keys()):
            services.stop_preview_by_name(name)
        if state.active_process and state.active_process.poll() is None:
            services.kill_process_tree(state.active_process)
            state.active_process = None
        services.close_active_tunnel()
        state.active_cmd_label = None
        await msg.reply_text("Stopped all active processes and tunnels.")
    elif action == "lock":
        if os.name == "nt":
            import ctypes

            ctypes.windll.user32.LockWorkStation()
            await msg.reply_text("Workstation locked.")
