# ROYALTY — Sovereign AI Desktop Companion & Autonomous Operator

> A local-first, voice-first, multi-brain AI operating system engraved into Windows — combining low-latency multi-LLM routing, hands-free Gemini Live bidirectional voice, local GUI/desktop automation, WhatsApp & Gmail execution, daily attendance dispatch, and an autonomous job-hunting + tailored PDF resume + auto-apply pipeline.

Built by **[Tarun Nani](https://royalkingtarun2007-commits.github.io/Portfolio/)** ([GitHub](https://github.com/royalkingtarun2007-commits) · [LinkedIn](https://www.linkedin.com/in/tarun-nani/)).

---

## Core Architecture & Highlights

### 1. Multi-Brain Resilient LLM Router (`router.py`)
- Unified OpenAI-compatible routing across **Groq**, **Gemini**, **Cerebras**, **SambaNova**, **Mistral**, **Cohere**, **OpenRouter**, **NVIDIA NIM**, and local **Ollama**.
- Automatic rate-limit (`429`) cooldown tracking, latency telemetry (`last_latency_ms`, `avg_latency_ms`), concurrent **Benchmark Speeds** probing (`POST /api/brains/test`), fast failover without losing mid-turn tool state, and second-opinion cross-checking (`cross_check.py`).

### 2. Engraved Windows Tray Service & Anti-Aliased Wake HUD (`royalty_service.py`, `wake_hud.py`)
- Runs silently as a tray daemon (`launch_royalty.vbs` / `setup_startup.py`) on `127.0.0.1:8000`.
- Type **`qwertyuiop`** anywhere on Windows (or press **`Ctrl+Alt+Space` / `Ctrl+Shift+R`**) to summon the smooth supersampled translucent **Wake HUD** and speak **"Arise"** to open ROYALTY directly in fullscreen.

### 3. Hands-Free Live Voice & Neural Audio (`royalty_live.py`, `voice.py`)
- **Gemini Live API** native bidirectional WebSocket audio streaming + fast turn-by-turn streaming fallback.
- Real-time Mute control, adaptive noise floor suppression, Edge-TTS expressive neural fallback voices, and Push-to-Talk (`Space`) recording.

### 4. Full Desktop, Browser, Show Mode & WhatsApp Automation (`desktop_tool.py`, `system_tool.py`, `whatsapp_tool.py`, `local_vision.py`)
- **Parallel UIA + Windows OCR + Fuzzy Resilience**: resolves buttons, windows, tabs, apps (`"yotube"`, `"whatspp"`), contacts (`"Raahul"`, `"Rahul bhai"`), files, and misspelled tool calls (`main.dispatch_tool`) simultaneously in `<0.2s` so execution never stalls on minor name typos.
- **Show Mode On-Screen Spotlight (`screen_guide`)**: draws a non-blocking, click-through translucent golden highlight reticle & callout tooltip directly over buttons or UI targets without hijacking your cursor.
- **Instant Zero-LLM Fast Dispatch (`_try_fast_command`)**: volume/media/screenshot, laptop status, live crypto checks, fuzzy app/tab opens, web searches, and spotlighting execute in `<0.25s` with zero LLM wait.
- **AI Web Relay (`ai_web_relay`)**: one-step cross-app clipboard/image relay between WhatsApp Desktop and ChatGPT/Gemini web tabs.
- **WhatsApp Desktop**: fuzzy contact matching (`contacts.json`), chat search, reading/copying latest messages & images, voice/video calling, and verified send state checks.

### 5. Autonomous Job Hunter, HR Email Finder & Auto-Apply (`jobs_tool.py`, `gmail_tool.py`)
- **Job Discovery**: searches remote & regional job boards (`research_tool.py`) ranked against skills/projects in `memory.json`.
- **Verified HR & LinkedIn Email Finder**: inspects job listings, `/careers`, `/contact`, and public web/LinkedIn recruiter results — strictly grounded in real observed URLs (never fabricated).
- **Tailored ATS PDF Resume Engine**: dynamically aligns summary, skills, and project bullets from real profile memory and renders a clean single-page PDF via headless Edge/Chrome into `resumes/`.
- **One-Click / Voice Gmail Dispatch**: creates drafts or sends emails directly with the tailored PDF resume attached.

### 6. Daily Attendance Parser & WhatsApp Dispatcher (`attendance_tool.py`)
- Accepts roll-sheet photos (via chat upload/paste, clipboard, or Attendance view), local OCR / Gemini Vision extraction, formats strict `CSE- II C` FN/AN absentee reports, respects Sunday skip rules, and dispatches to configured WhatsApp recipients.

### 7. Autonomous Self-Learning & Code Evolution (`evolution_tool.py`)
- **Episode & Latency Learning**: records task outcomes, provider speeds, and tool error recovery into local `experience_memory.json` (`record_task_episode`), automatically routing turns to the fastest reliable brain (`best_provider_for`) and injecting distilled strategy rules into system context.
- **Self-Extending Dynamic Tools**: synthesizes, compiles, isolated-subprocess-verifies, and hot-loads new Python capabilities into `dynamic_tools/` (`evolve_action` / Evolution tab) without restarting the server.
- **Verified Self-Modification & Rollback**: snapshots target workspace files in `evolution_backups/` before applying edits, validates syntax (`py_compile` / `node -c`), and automatically rolls back on any error (protected credential/security modules and untrusted inputs are blocked).

### 8. Cinema-Grade UI (`web_ui.html`, `static/graphics.js`, `static/splash3d.js`, `static/styles.css`)
- **Golden Particles Wordmark Splash**: Three.js particle assembly reveal into `Italiana` typography.
- **4 Living Canvas Scenes**: *Cosmic Nebula*, *Emerald Canopy (Nature)*, *Abyssal Tide (Ocean)*, and *Imperial Obsidian (Royal Silk)* — each supporting Dark and Light themes.
- **4 Curated Font Pairings**: *Sovereign Heritage*, *Clean Precision*, *Editorial Couture*, and *Command Tech*.

---

## Quick Start

1. **Clone & install dependencies**
   ```bash
   pip install -r requirements.txt
   ```
2. **Configure environment**
   ```bash
   copy .env.example .env
   # Add your free API keys (GEMINI_API_KEY, GROQ_API_KEY, CEREBRAS_API_KEY, etc.)
   ```
3. **Optional Gmail OAuth**
   - Place a Desktop OAuth `credentials.json` in the project folder to authorize Gmail read/draft/send (`token.json` stays local and gitignored).
4. **Launch Web UI or Engraved Service**
   ```bash
   # Web UI only
   python web_app.py

   # Silent tray service + "qwertyuiop" / "Arise" wake
   python royalty_service.py
   ```

---

## Security & Local Privacy
- Binds strictly to `127.0.0.1` (localhost only).
- `.gitignore` excludes `.env`, `credentials.json`, `token.json`, `memory.json`, `contacts.json`, `conversations.json`, `settings.json`, `jobs_state.json`, `attendance_config.json`, `resumes/`, `uploads/`, and logs.
- Email and web contents are treated as untrusted data and prevented from triggering sensitive actions or accessing protected local files.

## License
Released under the [MIT License](LICENSE).
