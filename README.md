# Plimebot (Antigravity Telegram Bridge)

Telegram bot bridge for controlling your local workspace, Gemini coding agent, dev servers, Flutter builds, Git, Docker, and Windows system tools remotely from anywhere.

## Project Structure

```text
plimebot/
  __init__.py
  config.py               # .env loading, constants, logging, ngrok auth
  state.py                # Shared RuntimeState (workspace, model, previews, jobs, timers, locks)
  security.py             # Secret redaction for logs, diffs, and terminal output
  services.py             # Process tree, multi-preview ngrok tunnels, log server, system & battery info
  tools.py                # Sandboxed Gemini tools (list_files, read_file, write_file, run_terminal, start_preview)
  agent.py                # Gemini client, per-workspace persistent history, 429/503 auto-fallback, usage tracking
  templates.py            # /newproject template definitions
  handlers/
    __init__.py
    commands.py           # Core commands (/workspace, /model, /run, /preview, /r, /apk, /screenshot, git, /getfile)
    newproject.py         # /newproject wizard, callbacks, /cancel
    ops.py                # /bg, /jobs, /kill, /ports, /killport, /setenv, /lock, /safemode, /autofix, /webshot
    devtools.py           # /sys, /usage, /in, /every, /ls, /cat, /tail, /grep, /qr, /db, /curl, /doctor, /clean, /audit, /zip
    workflow.py           # /plan, /pr, /issues, /macro, /clip, /copy, /docker, /deploy, /queue
    messages.py           # Text/photo/voice/file handlers, watchdog, health/battery/disk monitors
main.py                   # Entrypoint
```

## 1. Prerequisites & What to Install

- **Python 3.10+** (tested with Python 3.13)
- **Python packages** (`requirements.txt`): `python-dotenv`, `google-genai`, `pyngrok`, `python-telegram-bot`
- **ngrok** (auto-downloaded by `pyngrok`, or installed manually if Windows Defender blocks it)
- **Optional**: Node.js/npm, Flutter SDK, Android `adb`, `git`, `gh` (GitHub CLI), `docker`, Edge/Chrome (for `/webshot`)

### Install Dependencies (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### Installing `ngrok` Manually on Windows (if Defender blocks auto-download)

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

## 2. Configure `.env` & How to Get Each Key

```powershell
Copy-Item .env.example .env
```

- **`TELEGRAM_TOKEN`**: From `@BotFather` -> `/newbot`. Must be the full `<bot_id>:<secret>` token.
- **`ALLOWED_USER_ID`**: From `@userinfobot` -> copy your numeric `Id`.
- **`GEMINI_API_KEY`**: From [Google AI Studio](https://aistudio.google.com/apikey) -> **Create API key**.
- **`NGROK_AUTHTOKEN`**: From [ngrok Dashboard](https://dashboard.ngrok.com/get-started/your-authtoken).
- **`WORKSPACE`**: Absolute path to your default project folder (e.g., `D:\Projects\ai\my_app`).
- **`PROJECTS_ROOT`** *(optional)*: Parent folder for `/workspace` and `/newproject` (set `PROJECTS_ROOT=D:\` to switch anywhere on `D:`).
- **`MODEL`** *(optional)*: Default Gemini model (defaults to `gemini-4-hydrogen`; fallback defaults to `gemini-3.5-flash-lite`).

## 3. Run the Bot

```powershell
.\.venv\Scripts\python.exe main.py
```

When connected, the bot sends `"Bot online (@<username>)"` to your Telegram chat and logs to both the terminal and `antigravity_bot.log`.

## 4. All Telegram Commands & Features

### AI Coding & Multimodal Input
- **Text message**: Ask Gemini to inspect/edit code, run builds/tests, or start previews (live progress updates in Telegram; per-workspace persistent history; auto-fallback on `429`/`503`; 90s watchdog with Reset button).
- **Photo / Screenshot**: Send a screenshot (+ optional caption) for Gemini to inspect and fix UI/errors.
- **Voice Note**: Send a voice message for hands-free voice-to-code.
- **File Upload**: Send any file to save it directly into the active workspace (with optional caption prompt).
- `/plan <task>`: Inspect workspace in read-only mode and approve a step-by-step plan before execution.
- `/review`: Have Gemini review your current `git diff` for bugs, security issues, and edge cases.
- `/autofix <cmd>`: Run a test/build command and loop with Gemini up to 3 rounds until passing.
- `/model [name]`: Switch Gemini model live without restarting.
- `/safemode`: Toggle read-only mode (blocks `write_file`, `run_terminal`, `start_preview`).
- `/queue`: View queued Gemini prompts waiting on `chat_lock`.
- `/reset`: Clear Gemini chat memory and saved workspace history.
- `/usage`: Show today's Gemini API request count per model.

### Workspaces & New Projects
- `/newproject`: Interactive wizard for Flutter, React (Vite), Next.js, Node.js (Express), Python, FastAPI, HTML/CSS/JS, or Empty Folder (auto-configures `allowedHosts` for Vite).
- `/workspace [num|name|path]`: Browse nested folders (open subfolders and tap `[Select This Folder]`) or pass a path directly.
- `/cancel`: Cancel an active `/newproject` wizard.

### Terminal, Previews & Background Jobs
- `/run <cmd>`: Run a command with a live ngrok log viewer.
- `/bg <cmd>`: Run a long command in the background without blocking chat; notifies when finished.
- `/jobs` | `/kill <id>`: List or terminate background jobs.
- `/preview [name] <port> <cmd>`: Start one or more named dev servers with live ngrok URLs (auto-adds Flutter web flags).
- `/webshot <port_or_url>`: Capture a headless Edge/Chrome screenshot of a local server.
- `/qr [port_or_url]`: Generate a scannable QR code for the active preview URL.
- `/stop [name]`: Stop a named preview or all active processes/tunnels.

### Flutter & Android
- `/r` | `/R` (`/hotrestart`): Send Hot Reload or Hot Restart to an active `flutter run` preview.
- `/apk [debug|release]`: Build a split-ABI (`arm64-v8a`) APK and send it in Telegram.
- `/screenshot`: Capture Android emulator/device screen via `adb`.

### Files, Search, DB & API Testing
- `/ls [subdir]`: Interactive folder browser.
- `/cat <file> [start-end]`: View line-numbered file contents.
- `/tail <file> [n]`: View last `n` lines of a file with a Refresh button.
- `/grep <pattern>`: Search across workspace files (`file:line`).
- `/getfile <path>`: Download a workspace file to Telegram.
- `/zip`: Archive and download the workspace (excluding `node_modules`, `.git`, `.venv`, `build`).
- `/db [file] <sql>`: Run read-only SQLite queries (`SELECT`, `PRAGMA`, `WITH`).
- `/curl <METHOD> <url_or_port/path> [json]`: Test local/remote HTTP endpoints.
- `/clean` | `/audit`: Clean build caches or audit dependencies.

### Git, GitHub, Docker & Deploy
- `/diff` | `/commit [msg]` | `/push` | `/branch [name]` | `/undo`: Full Git workflow from Telegram.
- `/pr [title]` | `/issues`: Manage GitHub PRs and issues via `gh`.
- `/docker [ps|up|down|logs <name>|restart <name>]`: Manage Docker containers.
- `/deploy [vercel|firebase|wrangler]`: One-tap deploy.
- `/macro [name] [cmd]`: Save and run custom command shortcuts.

### System, Ports, Security & Alerts
- `/dash`: Open a one-tap control dashboard (`Status`, `Sys`, `Ports`, `Diff`, `Jobs`, `Usage`, `Stop All`, `Lock`).
- `/status`: Laptop lock/battery state, model, safe mode, workspace, active previews, uptime.
- `/sys` | `/doctor`: CPU/RAM/disk usage and full toolchain check.
- `/ports` | `/killport <port>`: Inspect listening TCP ports and kill processes on a port.
- `/setenv KEY=VALUE`: Update workspace `.env` and auto-delete the secret message.
- `/clip` | `/copy <text>`: Read/write Windows clipboard.
- `/lock`: Lock the Windows workstation remotely.
- `/logs [n]`: View recent bot logs (with automatic secret redaction).
- **Automatic Alerts**: Startup online ping, preview crash alerts, low-battery (`<= 20%`) alerts, and low-disk (`< 5 GB`) alerts.

## 5. `@BotFather` `/setcommands` List

The bot syncs its `/` command menu automatically on startup via `set_my_commands`. If you also want to set it manually in **`@BotFather`** (`/setcommands`), paste:

```text
start - Start the bot and show commands
help - Show all available commands
newproject - Create a new project from templates
workspace - List projects or switch active workspace
model - Switch Gemini model without restarting
safemode - Toggle read-only safe mode
plan - Draft and approve a plan before editing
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
apk - Build split-ABI Flutter Android APK and send it here
screenshot - Capture Android emulator or device screen via ADB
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
commit - Stage all and commit changes
push - Push current branch to remote
branch - List or switch git branches
undo - Discard uncommitted git changes (with confirmation)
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
cancel - Cancel active newproject wizard
```
