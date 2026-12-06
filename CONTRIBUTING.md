# Contributing to SteamAgent

Thank you for your interest in contributing to **SteamAgent**! Contributions of all kinds—bug fixes, new game tools, UI refinements, documentation, and tests—are welcome.

## Development Setup

1. **Fork and clone** the repository:
   ```bash
   git clone https://github.com/<your-username>/SteamAgent.git
   cd SteamAgent
   ```
2. **Create a virtual environment and install dev dependencies**:
   - **Windows (PowerShell):**
     ```powershell
     .\setup.ps1
     .\venv\Scripts\python.exe -m pip install -e ".[dev,discord]"
     ```
   - **Linux / macOS:**
     ```bash
     ./setup.sh
     ./venv/bin/pip install -e ".[dev,discord]"
     ```
3. **Create your local `.env`** from `.env.example` (never commit `.env` or `data/*.db`).

## Code Quality & Testing

Before opening a Pull Request, make sure all checks pass locally:

```bash
# Lint with Ruff (rules configured in pyproject.toml)
ruff check src tests

# Run the full test suite (all tests must run offline without real API keys)
pytest -v
```

If you edit `src/ui/templates/index.html`, also verify inline JavaScript syntax (`node --check`).

## Architectural Guidelines

- **Zero background polling while gaming:** Keep CPU/GPU/VRAM impact near 0% during heavy PC games. Prefer on-demand checks (e.g., on voice hotkey release) over periodic loops.
- **Typed tools (`StructuredTool` + Pydantic):** Add new agent tools under `src/tools/` using `pydantic.BaseModel` schemas so native tool calling works reliably across OpenAI, Groq, Gemini, and Anthropic.
- **SQLite on Windows:** Always close SQLite connections cleanly via `@contextmanager` (`try: yield conn finally: conn.close()`) to prevent file-locking issues (`WinError 32`).
- **Channel isolation:** Never expose local filesystem, screen vision, local journal, or `steam://` action tools to the `discord` agent profile.

## Commit & PR Conventions

Use clear, concise commit prefixes:
- `feat:` new user-facing capability
- `fix:` bug fix
- `docs:` documentation updates
- `test:` adding or improving tests
- `refactor:` internal code improvements without behavior changes

Keep Pull Requests focused on a single topic and fill out the PR template checklist.

## Release Process (Maintainers)

Normal pushes to `main` only run CI. To publish a new Windows portable `.exe` release:

```bash
git tag v1.0.1
git push origin v1.0.1
```

GitHub Actions (`.github/workflows/release.yml`) automatically runs the quality gate, builds the portable Windows ZIP with PyInstaller, computes `SHA256SUMS.txt`, and publishes the GitHub Release.
