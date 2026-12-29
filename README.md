# Plimebot (Antigravity Telegram Bridge)

![Plimebot Banner](docs/banner.jpg)

Desktop app and Telegram bot bridge for controlling your local coding workspace, Gemini AI agent, live dev previews, Flutter builds, Git, Docker, and Windows system tools remotely from anywhere.

## Desktop UI

| Setup & Credentials | Commands & Quick Actions |
| --- | --- |
| ![Plimebot Setup UI](docs/ui-setup.png) | ![Plimebot Commands & Actions UI](docs/ui-commands.png) |

---

## Option A: Quick Start with `plimebot.exe` (Recommended for End Users)

1. Download `plimebot.exe` from the **Releases** page on GitHub (`Releases -> Assets -> plimebot.exe`) and place it in its own dedicated folder (for example, `C:\Plimebot\plimebot.exe`).
   - `.env`, `antigravity_bot.log`, and `.chat_history\` are saved automatically in that same folder.
2. Double-click `plimebot.exe` to open the **Plimebot Desktop UI**.
3. Go to the **Setup & Credentials** tab (or open **How to Get Keys** for direct links), enter your keys, and click **Save & Start Bot**.
4. You will receive a `"Bot online (@<username>)"` message in Telegram—send `/help` or `/dash` to begin.

---

## Option B: Run from Source (Developers)

### 1. Prerequisites
- **Python 3.10+** (tested with Python 3.13)
- **Python packages** (`requirements.txt`): `python-dotenv`, `google-genai`, `pyngrok`, `python-telegram-bot`
- **ngrok** (auto-downloaded by `pyngrok`, or installed manually if Windows Defender blocks it)
- **Optional**: Node.js/npm, Flutter SDK, Android `adb`, `git`, `gh` (GitHub CLI), `docker`, Edge/Chrome (for `/webshot`)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Run
- **Desktop UI mode**:
  ```powershell
  .\.venv\Scripts\python.exe main.py
  ```
- **Headless terminal mode (`--cli`)**:
  ```powershell
  .\.venv\Scripts\python.exe main.py --cli
  ```
- **Rebuild `dist\plimebot.exe`**:
  ```powershell
  Stop-Process -Name plimebot -Force -ErrorAction SilentlyContinue
  .\.venv\Scripts\pyinstaller.exe --onefile --windowed --name plimebot --noconfirm main.py
  ```

### 3. Installing `ngrok` Manually on Windows (if Defender blocks auto-download)
1. Exclude `%LOCALAPPDATA%\ngrok` in **Administrator PowerShell**:
   ```powershell
   Add-MpPreference -ExclusionPath "$env:LOCALAPPDATA\ngrok"
   ```
2. Download and extract `ngrok.exe`:
   ```powershell
   New-Item -ItemType Directory -Force -Path "$env:LOCALAPPDATA\ngrok" | Out-Null
   Invoke-WebRequest -Uri "https://bin.ngrok.com/c/bNyj1mQVY4c/ngrok-v3-stable-windows-amd64.zip" -OutFile "$env:LOCALAPPDATA\ngrok\ngrok.zip"
   Expand-Archive -Path "$env:LOCALAPPDATA\ngrok\ngrok.zip" -DestinationPath "$env:LOCALAPPDATA\ngrok" -Force
   Remove-Item "$env:LOCALAPPDATA\ngrok\ngrok.zip"
   & "$env:LOCALAPPDATA\ngrok\ngrok.exe" version
   ```

---

## How to Get Your `.env` Keys

- **`TELEGRAM_TOKEN`**: Message **`@BotFather`** in Telegram -> `/newbot` -> copy the full `<bot_id>:<secret>` token.
- **`ALLOWED_USER_ID`**: Message **`@userinfobot`** in Telegram -> copy your numeric `Id`.
- **`GEMINI_API_KEY`**: Go to [Google AI Studio](https://aistudio.google.com/apikey) -> **Create API key**.
- **`NGROK_AUTHTOKEN`**: Sign in at [ngrok Dashboard](https://dashboard.ngrok.com/get-started/your-authtoken) -> copy your authtoken.
- **`WORKSPACE`**: Default project folder (e.g., `D:\Projects\my_app`).
- **`PROJECTS_ROOT`** *(optional)*: Parent folder for `/workspace` and `/newproject` (set `D:\` to browse anywhere on `D:`).
- **`MODEL`** *(optional)*: Primary Gemini model (defaults to `gemini-4-hydrogen`; automatically cascades through `MODEL_PRIORITY` with a 5-minute cooldown on errors).

---

## Project Structure

```text
plimebot/
  __init__.py
  config.py               # .env loading/saving, constants, logging, ngrok auth
  state.py                # Shared RuntimeState (workspace, model, previews, jobs, timers, locks)
  security.py             # Secret redaction for logs, diffs, and terminal output
  services.py             # Process tree, multi-preview ngrok tunnels, log server, system & battery info
  tools.py                # Sandboxed Gemini tools (list_files, read_file, write_file, edit_file, run_terminal, start_preview)
  agent.py                # Gemini client, per-workspace persistent history, model fallback & cooldowns, commit summary
  templates.py            # /newproject template definitions
  ui.py                   # Tkinter dark-themed Desktop Control Panel
  handlers/
    __init__.py
    commands.py           # Core commands (/workspace, /model, /run, /preview, /r, /apk, /screenshot, git, /getfile)
    newproject.py         # /newproject wizard, callbacks, /cancel
    ops.py                # /bg, /jobs, /kill, /ports, /killport, /setenv, /lock, /safemode, /autofix, /webshot
    devtools.py           # /sys, /usage, /in, /every, /ls, /cat, /tail, /grep, /qr, /db, /curl, /doctor, /clean, /audit, /zip
    workflow.py           # /plan, /review, /dash, /pr, /issues, /macro, /clip, /copy, /docker, /deploy, /queue
    messages.py           # Text/photo/voice/file handlers, watchdog, health/battery/disk monitors
main.py                   # Entrypoint (Desktop UI by default, --cli for headless terminal)
```

---

## All Telegram Commands

### AI Coding & Multimodal Input
- **Text, Photo, Voice, or File**: Send prompts, screenshots, voice notes, or files directly to Gemini (live progress updates, persistent per-workspace history, automatic model fallback, 90s watchdog).
- `/plan <task>`: Draft and approve a step-by-step plan before editing.
- `/review`: AI code review of your current `git diff`.
- `/autofix <cmd>`: Run test/build command and loop with Gemini fixes (up to 3 rounds).
- `/model [name]`: Switch Gemini model live.
- `/safemode`: Toggle read-only mode.
- `/usage` | `/queue` | `/reset`: View today's request counts, queued prompts, or reset chat memory.

### Workspaces & New Projects
- `/newproject`: Wizard for Flutter, React (Vite), Next.js, Node.js (Express), Python, FastAPI, HTML/CSS/JS, or Empty Folder.
- `/workspace [num|name|path]`: Browse nested folders and tap `[Select This Folder]`.
- `/cancel`: Cancel an active wizard or edit prompt.

### Terminal, Previews & Flutter
- `/run <cmd>` | `/bg <cmd>` | `/jobs` | `/kill <id>`: Run foreground (live ngrok logs) or background commands.
- `/preview [name] <port> <cmd>`: Start one or more named dev servers with ngrok URLs.
- `/webshot <port_or_url>` | `/qr [port_or_url]`: Capture a headless browser screenshot or generate a QR code.
- `/r` | `/R` (`/hotrestart`): Flutter Hot Reload / Hot Restart.
- `/apk [debug|release]` | `/screenshot`: Build split-ABI Flutter APK or capture Android screen via ADB.
- `/stop [name]`: Stop a named preview or all active processes and tunnels.

### Files, Git, Docker & System
- `/ls` | `/cat` | `/tail` | `/grep` | `/getfile` | `/zip` | `/db` | `/curl` | `/clean` | `/audit`
- `/diff [file]` | `/commit` (AI summary + per-file diff buttons + Confirm/Edit/Cancel) | `/push` | `/branch` | `/undo`
- `/pr` | `/issues` | `/docker` | `/deploy` | `/macro` | `/in` | `/every` | `/timers` | `/canceltimer`
- `/dash` | `/status` | `/sys` | `/doctor` | `/ports` | `/killport` | `/setenv` | `/clip` | `/copy` | `/lock` | `/logs`

---

## `@BotFather` `/setcommands` List

*(Synced automatically on startup, or paste manually in `@BotFather` -> `/setcommands`)*

```text
start - Start the bot and show commands
help - Show all available commands
dash - Open one-tap control dashboard
newproject - Create a new project from templates
workspace - Browse and switch active workspace
model - Switch Gemini model without restarting
safemode - Toggle read-only safe mode
plan - Draft and approve a plan before editing
review - AI code review of git diff
autofix - Run test/build loop with Gemini fixes
usage - Show today's Gemini API request counts
queue - View queued Gemini prompts
run - Run a terminal command with live ngrok logs
bg - Run a command in the background
jobs - List background jobs
kill - Kill a background job by ID
in - Schedule a one-time delayed command
every - Schedule a recurring command
timers - List active timers
canceltimer - Cancel a timer by ID
preview - Start Web or Flutter dev server with live UI link
webshot - Capture a headless browser screenshot
qr - Generate a QR code for the preview URL
r - Flutter hot reload
hotrestart - Flutter hot restart
apk - Build split-ABI Flutter Android APK
screenshot - Capture Android screen via ADB
ls - Browse workspace folders
cat - View line-numbered file contents
tail - View last lines of a file
grep - Search across workspace files
getfile - Download a file from the workspace
zip - Download a zip backup of the workspace
db - Run read-only SQLite queries
curl - Test local or remote HTTP endpoints
clean - Clean build and cache folders
audit - Check dependency vulnerabilities or updates
diff - Show uncommitted git changes
commit - Interactive AI commit with confirm/edit
push - Push current branch to remote
branch - List or switch git branches
undo - Discard uncommitted git changes
pr - List or create GitHub pull requests
issues - List open GitHub issues
docker - Manage Docker containers
deploy - Deploy to Vercel, Firebase, or Wrangler
macro - Save or run custom command shortcuts
ports - List listening TCP ports
killport - Kill process listening on a port
setenv - Set a key in workspace .env
clip - Read Windows clipboard
copy - Copy text to Windows clipboard
lock - Lock the Windows workstation
sys - Show CPU, RAM, disk, and battery health
doctor - Check installed dev tools and connectivity
stop - Stop active command or preview and close ngrok
status - Check laptop state, uptime, workspace, and previews
logs - View recent bot log lines
reset - Clear Gemini chat memory
cancel - Cancel active wizard
```

---

## Contributing & Ideas

Found a bug, built a cool workflow, or thought of an even crazier remote-control feature? **Contributions are always welcome!**

- Fork the repo, create a branch, and open a Pull Request.
- Have a wild idea or feature request? Open an Issue—if it makes coding from your phone faster, safer, or more fun, let's ship it.
- If **Plimebot** saved you from walking back to your desk, drop a star on the repo!

![Star Fork Build](docs/contributing.svg)
