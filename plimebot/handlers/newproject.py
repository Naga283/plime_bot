import asyncio
import re
import subprocess
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from plimebot import agent, config, services
from plimebot.state import state
from plimebot.templates import NEWPROJECT_TEMPLATES


async def handle_newproject(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return

    if state.active_process and state.active_process.poll() is None:
        await update.message.reply_text("Stop the running process (/stop) before creating a new project.")
        return

    context.user_data["newproject"] = {"step": "template"}
    buttons = [
        InlineKeyboardButton(label, callback_data=f"np:tpl:{key}")
        for key, (label, _, _) in NEWPROJECT_TEMPLATES.items()
    ]
    keyboard = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    keyboard.append([InlineKeyboardButton("Cancel", callback_data="np:cancel")])
    await update.message.reply_text(
        "New Project Wizard\n\n1. Choose a template:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def handle_newproject_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or update.effective_user.id != config.ALLOWED_USER_ID:
        return

    await query.answer()
    data = query.data or ""
    if data == "np:cancel":
        context.user_data.pop("newproject", None)
        await query.edit_message_text("New project wizard cancelled.")
        return

    wizard = context.user_data.get("newproject") or {}
    if data.startswith("np:tpl:"):
        tpl_key = data.split(":", 2)[2]
        if tpl_key not in NEWPROJECT_TEMPLATES:
            await query.edit_message_text("Invalid template. Send /newproject to try again.")
            return
        wizard["template"] = tpl_key
        wizard["step"] = "parent"
        context.user_data["newproject"] = wizard

        folders = services.get_workspaces()
        keyboard = [
            [InlineKeyboardButton(f"{config.PROJECTS_ROOT.name} (root)", callback_data="np:dir:root")]
        ]
        for idx, folder in enumerate(folders[:10]):
            keyboard.append(
                [InlineKeyboardButton(f"{config.PROJECTS_ROOT.name}/{folder.name}", callback_data=f"np:dir:{idx}")]
            )
        keyboard.append([InlineKeyboardButton("Cancel", callback_data="np:cancel")])
        tpl_label = NEWPROJECT_TEMPLATES[tpl_key][0]
        await query.edit_message_text(
            f"Template: {tpl_label}\n\n2. Choose the parent folder:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return

    if data.startswith("np:dir:"):
        choice = data.split(":", 2)[2]
        if choice == "root":
            parent = config.PROJECTS_ROOT
        else:
            folders = services.get_workspaces()
            try:
                parent = folders[int(choice)].resolve()
            except (ValueError, IndexError):
                await query.edit_message_text("Folder list changed. Send /newproject again.")
                return

        wizard["parent"] = str(parent)
        wizard["step"] = "name"
        context.user_data["newproject"] = wizard
        tpl_label = NEWPROJECT_TEMPLATES[wizard["template"]][0]
        await query.edit_message_text(
            f"Template: {tpl_label}\nParent: {parent}\n\n"
            "3. Reply with the new project name (letters, numbers, -, _), or send /cancel:"
        )


async def handle_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id != config.ALLOWED_USER_ID:
        return
    cancelled = bool(
        context.user_data.pop("newproject", None)
        or context.user_data.pop("pending_commit", None)
        or context.user_data.pop("pending_commit_edit", None)
    )
    if cancelled:
        await update.message.reply_text("Cancelled.")
    else:
        await update.message.reply_text("Nothing to cancel.")


async def finish_newproject_wizard(
    update: Update, context: ContextTypes.DEFAULT_TYPE, name: str
) -> None:
    wizard = context.user_data.get("newproject") or {}
    tpl_key = wizard.get("template")
    parent = Path(wizard.get("parent", str(config.PROJECTS_ROOT))).resolve()

    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        await update.message.reply_text(
            "Invalid project name. Use only letters, numbers, '-' or '_' (no spaces). Try again or send /cancel:"
        )
        return

    target = (parent / name).resolve()
    if not target.is_relative_to(config.PROJECTS_ROOT):
        context.user_data.pop("newproject", None)
        await update.message.reply_text("Invalid parent path. Send /newproject to start over.")
        return

    if target.exists():
        await update.message.reply_text(
            f"Folder '{target}' already exists. Send a different name or /cancel:"
        )
        return

    context.user_data.pop("newproject", None)
    tpl_label, cmd_template, starter_files = NEWPROJECT_TEMPLATES[tpl_key]
    status_msg = await update.message.reply_text(f"Creating {tpl_label} project '{name}'...")

    if cmd_template is None:
        target.mkdir(parents=True, exist_ok=True)
        for rel_path, content in starter_files.items():
            file_path = target / rel_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content.replace("{name}", name), encoding="utf-8")
    else:
        cmd = cmd_template.format(name=name)
        config.logger.info("Creating project in %s: %s", parent, cmd)
        result = await asyncio.to_thread(
            subprocess.run,
            cmd,
            shell=True,
            cwd=parent,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
        )
        if result.returncode != 0 or not target.exists():
            err = (result.stderr or result.stdout or "Project creation failed.")[-3000:]
            config.logger.error("Project creation failed: %s", err)
            await status_msg.edit_text(f"Failed to create project:\n{err}")
            return

        if tpl_key == "react":
            _configure_vite_ngrok(target)

    async with state.chat_lock:
        state.workspace = target
        agent.reset_chat()

    config.logger.info("Created and switched workspace to: %s", state.workspace)
    await status_msg.edit_text(
        f"Created {tpl_label} project '{name}'!\n"
        f"Switched workspace to: {state.workspace}\n"
        "(Chat memory reset for the new project. You can start coding now.)"
    )


def _configure_vite_ngrok(project_dir: Path) -> None:
    """Allow .ngrok-free.app in vite.config.js/ts if not already configured."""
    for filename in ("vite.config.js", "vite.config.ts"):
        cfg = project_dir / filename
        if not cfg.exists():
            continue
        text = cfg.read_text(encoding="utf-8")
        if "allowedHosts" in text:
            return
        updated = text.replace(
            "defineConfig({",
            "defineConfig({\n  server: { allowedHosts: ['.ngrok-free.app'] },",
            1,
        )
        if updated != text:
            cfg.write_text(updated, encoding="utf-8")
            config.logger.info("Configured allowedHosts in %s", cfg)
        return
