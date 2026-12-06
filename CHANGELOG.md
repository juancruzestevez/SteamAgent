# Changelog

All notable changes to **SteamAgent** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-12-06

### Added
- **Per-Game Context & Persistent Conversations ("Diario de Partida"):**
  - 3-layer SQLite WAL + native FTS5 BM25 memory architecture (`data/memory.db`, 0% local GPU/VRAM usage).
  - Compact per-game journal (progress, build/style, summary, pending goals, completed milestones, notes, Steam playtime & achievement stats) injected into the system prompt with static-prefix prompt caching.
  - Sliding conversation window (`3` exchanges in voice mode, `6` in text mode) with on-demand episodic search (`recall_game_memory`) and live journal updates (`update_game_journal`).
  - Automatic background journal compaction every 8 exchanges (`MEMORY_SUMMARIZE_EVERY`) plus manual 0-token editing in the Desktop UI slide-over Journal Drawer.
  - On-demand active game detection on voice hotkey release (local foreground window vs installed Steam games -> cached Steam Web API fallback) with zero background polling.
- **In-Game Push-To-Talk Voice Assistant (`F9`):**
  - Supports Groq Whisper API (fast & 0% local GPU), `faster-whisper`, and `openai-whisper` with Edge-TTS (`+15%` default speed, configurable), compact voice responses, Markdown stripping, and instant barge-in interruption.
- **Native Win32 In-Game HUD Overlay & Background System Tray:**
  - Click-through translucent HUD indicator showing live voice state and microphone audio level without stealing focus from fullscreen/borderless games.
  - Close-to-tray background operation with quick voice toggle and window restore.
- **Desktop GUI (PyWebView):**
  - Valve Steel + Signal Amber interface with per-game thread sidebar, interactive Journal Drawer, live voice transcripts, hot-reloadable BYOK settings (`OpenAI`, `Groq`, `Gemini`, `Claude`), and real connection tester.
- **Steam & Gaming Tools:**
  - Native LangChain `StructuredTool` calling with Pydantic schemas: Steam Web API + local `libraryfolders.vdf` detection, accessible achievement hunter, regional store prices, patch notes, whitelisted `steam://` launcher, screen vision, web search, YouTube transcripts, and SSRF-safe Wiki RAG.
- **Discord Bot Profile:**
  - Isolated multi-session memory, optional user allowlist (`DISCORD_ALLOWED_USER_IDS`), and automatic exclusion of private local tools.
- **Windows Portable Release Pipeline:**
  - PyInstaller portable packaging (`SteamAgent.exe`) with frozen-safe data paths (`src/config/paths.py`) and automated GitHub Releases on `v*.*.*` tags.
