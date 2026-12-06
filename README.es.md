<div align="center">
  <img src="docs/assets/social-preview.png" alt="SteamAgent — Compañero Gamer con IA Open-Source para Steam" width="100%" />

  <h1>SteamAgent</h1>
  <p><strong>Compañero gamer open-source con IA para Steam</strong> — Voz Push-To-Talk en partida, Diario de Partida persistente por juego (SQLite + FTS5), visión de pantalla, HUD flotante nativo Win32 y bot de Discord.</p>

  <p>
    <a href="https://github.com/juancruzestevez/SteamAgent/actions/workflows/ci.yml"><img src="https://github.com/juancruzestevez/SteamAgent/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="https://github.com/juancruzestevez/SteamAgent/releases"><img src="https://img.shields.io/github/v/release/juancruzestevez/SteamAgent?include_prereleases&label=release&color=e8a33d" alt="Último Release" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-4fa3ff.svg" alt="Licencia: MIT" /></a>
    <img src="https://img.shields.io/badge/python-3.11%2B-3776ab.svg" alt="Python 3.11+" />
    <img src="https://img.shields.io/badge/code%20style-ruff-261230.svg" alt="Ruff" />
  </p>

  <p>
    <a href="README.md">English</a> · <strong>Español</strong>
  </p>
</div>

---

## ¿Por qué SteamAgent?

La mayoría de los asistentes de IA te obligan a hacer Alt+Tab, olvidan cómo vas en tu partida al cerrar el chat o consumen GPU/VRAM con modelos locales pesados mientras juegas. **SteamAgent** es una app de escritorio liviana y abierta (BYOK: usas tus propias API keys) diseñada para **0% consumo de GPU local** y **máximo ahorro de tokens**:

- **Voz Push-To-Talk en Partida (`F9`)**: Mantén presionada tu tecla mientras juegas para pedir consejos de jefes, builds, logros o análisis de pantalla — recibe respuestas breves y directas habladas (Edge-TTS con velocidad configurable) e interrúmpelo al instante (*barge-in*).
- **Diario de Partida y Conversaciones Persistentes por Juego**:
  - **Arquitectura de 3 capas en SQLite WAL + FTS5** (`data/memory.db`) sin bases vectoriales pesadas ni uso de GPU.
  - Ficha compacta por juego (~150–220 tokens: progreso actual, build/estilo, objetivos pendientes, hitos completados, notas, horas jugadas y logros de Steam) siempre presente en el contexto.
  - Ventana deslizante de historial (`3` intercambios en voz, `6` en texto) + búsqueda episódica FTS5 BM25 bajo demanda (`recall_game_memory`) que cuesta **0 tokens** si no la necesitas.
  - Actualización en vivo (`update_game_journal`), compactación automática en segundo plano cada 8 intercambios y edición manual en la UI (**0 tokens**).
  - **Cero polling en segundo plano**: detecta el juego activo en `<2 ms` únicamente al soltar la tecla de voz.
- **HUD Flotante Win32 y Segundo Plano (System Tray)**: Indicador translúcido que no roba el foco al juego + cierre a la bandeja del sistema para seguir usando la voz con la ventana cerrada.
- **Visión de Pantalla y Modo Anti-Spoilers**: Captura el monitor del juego activo bajo demanda y ofrece pistas progresivas sin arruinar historia ni puzzles.
- **Integración Local + Web con Steam**: Lee tus juegos instalados (`libraryfolders.vdf`), recomienda los logros faltantes más accesibles, consulta precios regionales, notas de parches y abre juegos con URIs `steam://` verificados.
- **Bot de Discord Seguro**: Memoria aislada por usuario/canal, lista blanca opcional (`DISCORD_ALLOWED_USER_IDS`) y bloqueo automático de herramientas locales privadas.

---

## SteamAgent en Acción

<div align="center">
  <img src="docs/assets/demo-usage.gif" alt="Uso diario de SteamAgent: chat con memoria por juego, Diario de Partida, completar objetivos y modo voz en segundo plano con HUD Win32 y bandeja del sistema" width="96%" />
  <p><em>Chat por juego con recuerdo episódico → Diario de Partida → Completar objetivos (0 tokens) → Ocultar en la bandeja del sistema con voz y HUD Win32 activos (<code>F9</code>)</em></p>
</div>

<details>
<summary><strong>Ver capturas en resolución completa</strong></summary>

| Hilos por Juego y Diario de Partida | Configuración en Caliente (sin editar `.env` a mano) |
| :---: | :---: |
| ![Diario de Partida en SteamAgent](docs/assets/desktop-journal.png) | ![Configuración en SteamAgent](docs/assets/desktop-config.png) |

</details>

---

## Inicio Rápido

<div align="center">
  <img src="docs/assets/demo-setup.gif" alt="Configuración inicial de SteamAgent: elegir Groq, pegar API key, verificar conexiones, guardar y abrir primer juego instalado" width="96%" />
  <p><em>Configuración inicial directa desde la app — elige proveedor, pega tu clave, guarda y abre tu primer juego instalado en segundos (sin tocar ningún <code>.env</code> a mano)</em></p>
</div>

### Opción 1 — Ejecutable Portátil para Windows (Recomendado, sin instalar Python)

1. Descarga **`SteamAgent-v1.0.0-windows-x64.zip`** desde la sección [**Releases**](https://github.com/juancruzestevez/SteamAgent/releases) y descomprímelo donde quieras.
2. Haz doble clic en **`SteamAgent.exe`**.
3. Al abrirlo por primera vez, SteamAgent abre directo **Configuración**. Pega tu clave de API de IA (el plan gratuito de **Groq** es ideal para voz y chat rápido) y opcionalmente tu Steam Web API Key, y pulsa **Guardar cambios** — no hace falta editar ningún archivo `.env` manualmente.

> **Nota sobre Windows SmartScreen:** Al ser un ejecutable open-source gratuito sin certificado comercial pago, la primera vez Windows puede mostrar *"Windows protegió su PC"*. Haz clic en **Más información → Ejecutar de todas formas** (puedes verificar el hash en `SHA256SUMS.txt` o ejecutar desde código fuente).

### Opción 2 — Ejecutar desde Código Fuente (Windows / Linux / macOS)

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

#### Modos de ejecución
```bash
python -m src.ui.app    # App de Escritorio (Chat + Diario por juego + Voz + Config)
python -m src.main      # Consola interactiva (incluye comando /diario)
python -m src.voice     # Solo asistente de voz Push-To-Talk
python -m src.bot       # Bot de Discord
```

También puedes instalar extras opcionales desde `pyproject.toml`:
```bash
pip install -e ".[voice,gui,discord,dev]"
```

---

## Proveedores Soportados (Tus Propias Claves)

SteamAgent corre 100% en tu PC **sin servidores intermedios ni suscripciones**:

| Proveedor | Chat y Herramientas | Visión de Pantalla | Voz (STT) | Notas |
| :--- | :---: | :---: | :---: | :--- |
| **Groq** | Sí | Sí | **Whisper API (Más rápido)** | Tier gratuito generoso; ideal para voz de baja latencia |
| **Google Gemini** | Sí | Sí | Respaldo | Excelente visión multimodal y tier gratuito |
| **OpenAI** | Sí | Sí | Respaldo | `gpt-4o-mini` / `gpt-4o` |
| **Anthropic Claude** | Sí | Sí | Respaldo | `claude-3-5-sonnet` / `haiku` |

<details>
<summary><strong>Cómo obtener tus claves gratuitas (Groq + Steam Web API)</strong></summary>

1. **Groq API Key (Gratis):** Genera tu clave en [console.groq.com/keys](https://console.groq.com/keys) y pégala en *Configuración → Inteligencia artificial → Groq*.
2. **Steam Web API Key (Gratis, opcional):** Créala en [steamcommunity.com/dev/apikey](https://steamcommunity.com/dev/apikey) (puedes poner `localhost` como dominio).
3. **SteamID64:** Tu número de 17 dígitos en Steam → *Detalles de la cuenta* (también tienes ayuda paso a paso dentro de la app).

</details>

---

## Arquitectura General

```mermaid
flowchart LR
    U["Jugador (Voz F9 / App Escritorio / CLI)"] --> R["GameContextResolver\nBajo demanda (<2ms local / caché Steam)"]
    R -->|game_key| DB[("data/memory.db\nSQLite WAL + FTS5")]
    DB -->|Capa 1: Diario ~180 tok| SYS["SystemMessage\n(Prefijo estático cacheable)"]
    DB -->|Capa 2: Ventana deslizante\n3 voz / 6 texto| HIST["Historial reciente"]
    DB -.->|Capa 3: FTS5 BM25\n0 tok por defecto| REC["Tool: recall_game_memory"]
    SYS & HIST --> AGENT["SteamAgent\nTool Calling Nativo LangChain"]
    AGENT -->|Actualización en vivo| UPD["Tool: update_game_journal"]
    UPD --> DB
    AGENT -->|Cada 8 intercambios\nhilo daemon async| COMP["GameJournalCompactor"]
    COMP --> DB
    AGENT --> TOOLS["Steam API · VDF Local · Visión\nBúsqueda Web · YouTube · Wiki RAG"]
```

---

## Desarrollo y Pruebas

```bash
ruff check src tests
pytest -v
```

Toda la suite de tests corre 100% offline con APIs mockeadas. Consulta [CONTRIBUTING.md](CONTRIBUTING.md) para colaborar y [SECURITY.md](SECURITY.md) para políticas de seguridad.

---

## Roadmap

- [ ] Instalador Windows y paquete AppImage para Linux
- [ ] Exportar / importar Diarios de Partida en Markdown
- [ ] Selector de voces de Edge-TTS desde Configuración
- [ ] Soporte opcional para OAuth / modelos locales (Ollama)

---

## Licencia y Aviso

Distribuido bajo [Licencia MIT](LICENSE).

*SteamAgent es un proyecto open-source independiente y no está afiliado, respaldado ni asociado con Valve Corporation ni Steam.*
