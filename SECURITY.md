# Security Policy

## Supported Versions

| Version | Supported |
| :--- | :--- |
| `1.0.x` | Yes |

## Built-in Privacy & Security Safeguards

SteamAgent is designed as a local, Bring-Your-Own-Key (BYOK) open-source desktop application:
- **No telemetry or central servers:** API keys are stored only in your local `.env` file, and your game journals live locally in `data/memory.db`.
- **Discord tool isolation:** The `discord` profile disables local tools (`analyze_screen`, `open_in_steam`, `get_installed_games`, and local game journal access) and supports an optional allowlist (`DISCORD_ALLOWED_USER_IDS`).
- **Steam URI allowlist:** `open_in_steam` validates targets against a strict whitelist of safe `steam://` schemes.
- **SSRF protection in Wiki RAG:** Web fetching blocks loopback, private, and link-local IP ranges.

## Reporting a Vulnerability

Please **do not** open a public GitHub Issue for security vulnerabilities.

Instead, report vulnerabilities privately through **GitHub Security Advisories** (*Security → Advisories → Report a vulnerability*) on this repository. Include:
- Affected component or file path
- Steps to reproduce or proof of concept
- Potential impact

You can expect an acknowledgment within 72 hours and coordinated disclosure once a fix is released.
