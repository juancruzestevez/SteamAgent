<div align="center">
  <img src="docs/assets/social-preview.png" alt="SteamAgent — Open-Source AI Gaming Companion for Steam" width="100%" />

  <h1>SteamAgent</h1>
  <p><strong>Open-source AI gaming companion for Steam</strong> — Push-To-Talk in-game voice, persistent per-game journals (SQLite + FTS5), screen vision, native Win32 HUD overlay, and Discord bot.</p>

  <p>
    <a href="https://github.com/juancruzestevez/SteamAgent/actions/workflows/ci.yml"><img src="https://github.com/juancruzestevez/SteamAgent/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="https://github.com/juancruzestevez/SteamAgent/releases"><img src="https://img.shields.io/github/v/release/juancruzestevez/SteamAgent?include_prereleases&label=release&color=e8a33d" alt="Latest Release" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-4fa3ff.svg" alt="License: MIT" /></a>
    <img src="https://img.shields.io/badge/python-3.11%2B-3776ab.svg" alt="Python 3.11+" />
    <img src="https://img.shields.io/badge/code%20style-ruff-261230.svg" alt="Ruff" />
  </p>

  <p>
    <strong>English</strong> · <a href="README.es.md">Español</a>
  </p>
</div>

---

## Why SteamAgent?

Most AI tools force you to Alt-Tab, lose track of your playthrough across sessions, or burn GPU/VRAM with heavy local models while you are gaming. **SteamAgent** is a lightweight, Bring-Your-Own-Key (BYOK) desktop companion engineered for **0% local GPU overhead** and **minimal token usage**:

- **Push-To-Talk In-Game Voice (`F9`)**: Hold a hotkey while playing to ask for boss tips, builds, achievements, or screen analysis—get concise spoken answers (Edge-TTS with configurable speed) and interrupt instantly (*barge-in*).
- **Per-Game Journal & Persistent Conversations ("Diario de Partida")**:
  - **3-layer SQLite WAL + FTS5 architecture** (`data/memory.db`) with zero external vector databases or GPU usage.
  - Compact per-game journal (~150–220 tokens: progress, build/style, pending goals, completed milestones, notes, Steam playtime & achievement stats) always kept in context.
  - Sliding conversation window (`3` exchanges in voice, `6` in text) + on-demand FTS5 BM25 recall (`recall_game_memory`) costing **0 tokens** unless needed.
  - Live updates via `update_game_journal`, automatic background compaction every 8 exchanges, and manual **0-token** editing in the UI.
  - **Zero background polling**: active game detection runs on-demand in `<2 ms` only when you release the voice hotkey.
- **Native Win32 HUD Overlay & System Tray**: Translucent, click-through in-game status indicator + close-to-tray background mode so voice stays active even when the main window is closed.
- **Screen Vision & Anti-Spoiler Mode**: Captures the active game monitor on demand for visual hints, and gives progressive spoiler-free nudges when Anti-Spoiler Mode is enabled.
- **Local + Web Steam Integration**: Reads installed games (`libraryfolders.vdf`), suggests accessible missing achievements, checks regional prices & patch notes, and opens games via whitelisted `steam://` URIs.
- **Secure Discord Bot**: Isolated per-user/channel memory, optional user allowlist (`DISCORD_ALLOWED_USER_IDS`), and automatic exclusion of private local tools.

---

## In Action

<div align="center">
  <img src="docs/assets/demo-usage.gif" alt="SteamAgent daily usage: chat with per-game memory, slide-over Game Journal, completing goals, and background voice mode with Win32 HUD and System Tray icon" width="96%" />
  <p><em>Per-game chat & episodic recall → Slide-over Game Journal → Completing goals (0 tokens) → Close to System Tray with live in-game Win32 HUD (<code>F9</code>)</em></p>
</div>

<details>
<summary><strong>View full-resolution screenshots</strong></summary>

| Per-Game Threads & Slide-Over Game Journal | Hot-Reloadable Settings (No Manual `.env` Required) |
| :---: | :---: |
| ![SteamAgent Desktop Journal](docs/assets/desktop-journal.png) | ![SteamAgent Desktop Settings](docs/assets/desktop-config.png) |

</details>

---

## Quick Start

<div align="center">
  <img src="docs/assets/demo-setup.gif" alt="SteamAgent Quick Start setup: select Groq, paste API key, verify connections, save, and pick an installed Steam game" width="96%" />
  <p><em>First-run setup directly inside the UI — pick provider, paste key, save, and create your first game thread in seconds (no manual <code>.env</code> editing required)</em></p>
</div>

### Option 1 — Windows Portable Executable (Recommended, No Python Required)

1. Download **`SteamAgent-v1.0.0-windows-x64.zip`** from the [**Releases**](https://github.com/juancruzestevez/SteamAgent/releases) page and extract it anywhere.
2. Double-click **`SteamAgent.exe`**.
3. On first launch, SteamAgent opens **Settings** automatically. Paste your AI API key (Groq's free tier is recommended for fast voice + chat) and optional Steam Web API key, then click **Save** — no manual `.env` file editing needed.

> **Note:** On first run, Windows SmartScreen may warn that the executable is unsigned (*More info → Run anyway*). You can verify the ZIP against `SHA256SUMS.txt` attached to each release or run directly from source below.

### Option 2 — Run from Source (Windows / Linux / macOS)

#### Windows (PowerShell)
```powershell
git clone https://github.com/juancruzestevez/SteamAgent.git
cd SteamAgent
.\setup.ps1
.\run_gui.ps1
```

#### Linux / macOS
```bash
git clone https://github.com/juancruzestevez/SteamAgent.git
cd SteamAgent
chmod +x setup.sh run_gui.sh
./setup.sh
./run_gui.sh
```

#### Execution Modes
```bash
python -m src.ui.app    # Desktop App (Chat + Per-Game Journal + Voice + Settings)
python -m src.main      # Interactive CLI (includes /diario command)
python -m src.voice     # Headless Push-To-Talk Voice Assistant
python -m src.bot       # Discord Bot
```

Or install with optional extras from `pyproject.toml`:
```bash
pip install -e ".[voice,gui,discord,dev]"
```

---

## Supported Providers (Bring Your Own Key)

SteamAgent runs 100% locally with **no subscriptions or central backend**—you connect directly to your preferred provider:

| Provider | Chat & Tools | Screen Vision | Voice STT | Notes |
| :--- | :---: | :---: | :---: | :--- |
| **Groq** | Yes | Yes | **Whisper API (Fastest)** | Generous free tier; ideal for low-latency in-game voice |
| **Google Gemini** | Yes | Yes | Fallback | Great multimodal vision & free tier |
| **OpenAI** | Yes | Yes | Fallback | `gpt-4o-mini` / `gpt-4o` |
| **Anthropic Claude** | Yes | Yes | Fallback | `claude-3-5-sonnet` / `haiku` |

<details>
<summary><strong>How to get free API keys (Groq + Steam Web API)</strong></summary>

1. **Groq API Key (Free tier):** Create a key at [console.groq.com/keys](https://console.groq.com/keys) and paste it under *Settings → AI → Groq*.
2. **Steam Web API Key (Free, optional):** Generate one at [steamcommunity.com/dev/apikey](https://steamcommunity.com/dev/apikey) (any domain name like `localhost` works).
3. **SteamID64:** Find your 17-digit ID in Steam → *Account Details* (also explained inside the Settings help modal).

</details>

---

## Architecture Overview

```mermaid
flowchart LR
    U["Player (Voice F9 / Desktop GUI / CLI)"] --> R["GameContextResolver\nOn-demand (<2ms local / cached Steam)"]
    R -->|game_key| DB[("data/memory.db\nSQLite WAL + FTS5")]
    DB -->|Layer 1: Game Journal ~180 tok| SYS["SystemMessage\n(Cache-friendly static prefix)"]
    DB -->|Layer 2: Sliding Window\n3 voice / 6 text| HIST["Recent History"]
    DB -.->|Layer 3: FTS5 BM25\n0 tok by default| REC["Tool: recall_game_memory"]
    SYS & HIST --> AGENT["SteamAgent\nNative LangChain Tool Calling"]
    AGENT -->|Live update| UPD["Tool: update_game_journal"]
    UPD --> DB
    AGENT -->|Every 8 exchanges\nasync daemon thread| COMP["GameJournalCompactor"]
    COMP --> DB
    AGENT --> TOOLS["Steam API · Local VDF · Vision\nWeb Search · YouTube · Wiki RAG"]
```

- **Native Tool Calling (`langchain_core`):** Typed `StructuredTool` + Pydantic schemas across all 4 providers.
- **SQLite WAL Caching (`src/cache/cache_manager.py`):** Deterministic instance-independent cache keys that never cache error payloads.
- **Portable Frozen Paths (`src/config/paths.py`):** Clean separation between read-only bundled UI assets (`sys._MEIPASS`) and persistent user data (`.env`, `data/memory.db`).

---

## Development & Tests

```bash
ruff check src tests
pytest -v
```

All tests run 100% offline with mocked APIs. See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines and [SECURITY.md](SECURITY.md) for security details.

---

## Roadmap

- [ ] Optional signed Windows installer & Linux AppImage releases
- [ ] Export / import game journals as Markdown
- [ ] Custom voice TTS voice selector inside Settings
- [ ] Optional OAuth / local LLM (Ollama) provider toggle

---

## License & Disclaimer

Released under the [MIT License](LICENSE).

*SteamAgent is an independent open-source project and is not affiliated with, endorsed by, or connected to Valve Corporation or Steam.*
