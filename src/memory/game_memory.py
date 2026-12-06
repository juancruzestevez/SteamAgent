"""
Almacén persistente de memoria y conversaciones por juego en SQLite + FTS5.

Implementa una arquitectura de 3 capas sin dependencias externas:
1. Ficha estructurada del juego ("Diario de Partida"): resumen, progreso, build,
   objetivos pendientes, hitos completados y notas (~150–220 tokens).
2. Conversación persistente por juego con ventana deslizante configurable.
3. Índice episódico nativo SQLite ``FTS5`` (BM25) para recuperar detalles antiguos
   en <1 ms con 0 tokens por defecto (solo bajo demanda).
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from src.config.paths import get_data_dir

logger = logging.getLogger(__name__)

MEMORY_DB_PATH: Path = get_data_dir() / "memory.db"
GENERAL_GAME_KEY = "general"
GENERAL_DISPLAY_NAME = "General · Steam"

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_FTS_TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)


def build_game_key(display_name: str, app_id: int | None = None) -> str:
    """Construye una clave estable por juego (``app:<id>`` o ``custom:<slug>``)."""
    if app_id is not None and int(app_id) > 0:
        return f"app:{int(app_id)}"
    clean = (display_name or "").strip()
    if not clean or clean.lower() in ("general", "steam", "general · steam"):
        return GENERAL_GAME_KEY
    normalized = (
        unicodedata.normalize("NFKD", clean.lower())
        .encode("ascii", "ignore")
        .decode("ascii")
    )
    slug = _SLUG_RE.sub("-", normalized).strip("-")
    return f"custom:{slug}" if slug else GENERAL_GAME_KEY


def _dedupe_extend(existing: list[str], additions: list[str], *, max_items: int) -> list[str]:
    """Agrega elementos únicos (case-insensitive) respetando un tope máximo."""
    seen = {item.strip().lower() for item in existing if item.strip()}
    result = [item.strip() for item in existing if item.strip()]
    for raw in additions:
        val = str(raw or "").strip()
        if not val:
            continue
        low = val.lower()
        if low not in seen:
            seen.add(low)
            result.append(val)
    if len(result) > max_items:
        result = result[-max_items:]
    return result


def _sanitize_fts_query(query: str) -> str:
    """Convierte texto libre en una consulta FTS5 segura (sin errores de sintaxis)."""
    tokens = [t for t in _FTS_TOKEN_RE.findall(query or "") if len(t) >= 2]
    if not tokens:
        return ""
    # Limitar a los 8 términos más útiles para mantener el match rápido y limpio
    unique: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        low = tok.lower()
        if low not in seen:
            seen.add(low)
            unique.append(f'"{tok}"')
        if len(unique) >= 8:
            break
    return " OR ".join(unique)


class GameMemoryStore:
    """Gestor thread-safe de conversaciones y diarios de partida en SQLite + FTS5."""

    def __init__(self, db_path: Path = MEMORY_DB_PATH) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()
        self._init_db()
        self.ensure_game(GENERAL_GAME_KEY, GENERAL_DISPLAY_NAME)
        logger.info("GameMemoryStore inicializado en: %s", self._db_path)

    @contextmanager
    def _get_connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self._db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._write_lock, self._get_connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS games (
                    game_key TEXT PRIMARY KEY,
                    app_id INTEGER,
                    display_name TEXT NOT NULL,
                    summary TEXT DEFAULT '',
                    progress TEXT DEFAULT '',
                    build_style TEXT DEFAULT '',
                    active_goals_json TEXT DEFAULT '[]',
                    completed_json TEXT DEFAULT '[]',
                    notes_json TEXT DEFAULT '[]',
                    playtime_minutes INTEGER DEFAULT 0,
                    achievements_summary TEXT DEFAULT '',
                    unsummarized_count INTEGER DEFAULT 0,
                    last_summarized_msg_id INTEGER DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    game_key TEXT NOT NULL REFERENCES games(game_key) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source TEXT DEFAULT 'text',
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_game_id ON messages(game_key, id)"
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                    content,
                    game_key UNINDEXED,
                    role UNINDEXED,
                    content='messages',
                    content_rowid='id',
                    tokenize='unicode61 remove_diacritics 2'
                )
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_messages_ai AFTER INSERT ON messages BEGIN
                    INSERT INTO messages_fts(rowid, content, game_key, role)
                    VALUES (new.id, new.content, new.game_key, new.role);
                END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS trg_messages_ad AFTER DELETE ON messages BEGIN
                    INSERT INTO messages_fts(messages_fts, rowid, content, game_key, role)
                    VALUES ('delete', old.id, old.content, old.game_key, old.role);
                END
                """
            )
            conn.commit()

    # ------------------------------------------------------------------
    # Conversión de filas
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_game(row: sqlite3.Row) -> dict[str, Any]:
        def _load_list(raw: str | None) -> list[str]:
            try:
                val = json.loads(raw or "[]")
                return [str(x) for x in val if str(x).strip()] if isinstance(val, list) else []
            except json.JSONDecodeError:
                return []

        return {
            "game_key": row["game_key"],
            "app_id": row["app_id"],
            "display_name": row["display_name"],
            "summary": row["summary"] or "",
            "progress": row["progress"] or "",
            "build_style": row["build_style"] or "",
            "active_goals": _load_list(row["active_goals_json"]),
            "completed": _load_list(row["completed_json"]),
            "notes": _load_list(row["notes_json"]),
            "playtime_minutes": int(row["playtime_minutes"] or 0),
            "achievements_summary": row["achievements_summary"] or "",
            "unsummarized_count": int(row["unsummarized_count"] or 0),
            "last_summarized_msg_id": int(row["last_summarized_msg_id"] or 0),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    # ------------------------------------------------------------------
    # Gestión de juegos / diarios
    # ------------------------------------------------------------------
    def ensure_game(
        self,
        game_key: str,
        display_name: str,
        app_id: int | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Asegura que exista un registro para ``game_key``.

        Returns:
            Tupla ``(game_profile, created)``.
        """
        key = (game_key or GENERAL_GAME_KEY).strip()
        name = (display_name or GENERAL_DISPLAY_NAME).strip()
        now = time.time()

        with self._write_lock, self._get_connection() as conn:
            existing = conn.execute(
                "SELECT * FROM games WHERE game_key = ?", (key,)
            ).fetchone()
            if existing is not None:
                # Actualizar app_id o nombre si antes faltaban
                if app_id and not existing["app_id"]:
                    conn.execute(
                        "UPDATE games SET app_id = ?, display_name = ? WHERE game_key = ?",
                        (int(app_id), name, key),
                    )
                    conn.commit()
                    existing = conn.execute(
                        "SELECT * FROM games WHERE game_key = ?", (key,)
                    ).fetchone()
                return self._row_to_game(existing), False

            conn.execute(
                """
                INSERT INTO games (
                    game_key, app_id, display_name, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (key, int(app_id) if app_id else None, name, now, now),
            )
            conn.commit()
            created_row = conn.execute(
                "SELECT * FROM games WHERE game_key = ?", (key,)
            ).fetchone()
            return self._row_to_game(created_row), True

    def get_game_profile(self, game_key: str) -> dict[str, Any] | None:
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM games WHERE game_key = ?", (game_key,)
            ).fetchone()
        return self._row_to_game(row) if row is not None else None

    def list_games(self) -> list[dict[str, Any]]:
        """Lista los hilos por juego con conteo de mensajes y objetivos abiertos."""
        with self._get_connection() as conn:
            rows = conn.execute(
                """
                SELECT g.*,
                       (SELECT COUNT(*) FROM messages m WHERE m.game_key = g.game_key) AS message_count
                FROM games g
                ORDER BY CASE WHEN g.game_key = ? THEN 0 ELSE 1 END,
                         g.updated_at DESC
                """,
                (GENERAL_GAME_KEY,),
            ).fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            game = self._row_to_game(row)
            game["message_count"] = int(row["message_count"] or 0)
            game["open_goals_count"] = len(game["active_goals"])
            result.append(game)
        return result

    def update_game_profile(
        self,
        game_key: str,
        *,
        summary: str | None = None,
        progress: str | None = None,
        build_style: str | None = None,
        add_goals: list[str] | None = None,
        complete_goals: list[str] | None = None,
        remove_goals: list[str] | None = None,
        add_notes: list[str] | None = None,
        replace_goals: list[str] | None = None,
        replace_completed: list[str] | None = None,
        replace_notes: list[str] | None = None,
        playtime_minutes: int | None = None,
        achievements_summary: str | None = None,
    ) -> dict[str, Any] | None:
        """Actualiza atómicamente el Diario de Partida de un juego."""
        with self._write_lock, self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM games WHERE game_key = ?", (game_key,)
            ).fetchone()
            if row is None:
                return None

            profile = self._row_to_game(row)

            new_summary = summary.strip() if summary is not None else profile["summary"]
            new_progress = progress.strip() if progress is not None else profile["progress"]
            new_build = build_style.strip() if build_style is not None else profile["build_style"]
            new_playtime = (
                int(playtime_minutes)
                if playtime_minutes is not None
                else profile["playtime_minutes"]
            )
            new_ach = (
                achievements_summary.strip()
                if achievements_summary is not None
                else profile["achievements_summary"]
            )

            goals = (
                _dedupe_extend([], replace_goals, max_items=12)
                if replace_goals is not None
                else list(profile["active_goals"])
            )
            completed = (
                _dedupe_extend([], replace_completed, max_items=25)
                if replace_completed is not None
                else list(profile["completed"])
            )
            notes = (
                _dedupe_extend([], replace_notes, max_items=15)
                if replace_notes is not None
                else list(profile["notes"])
            )

            if add_goals:
                goals = _dedupe_extend(goals, add_goals, max_items=12)

            if complete_goals:
                done_targets = [c.strip() for c in complete_goals if str(c).strip()]
                done_lower = {c.lower() for c in done_targets}
                remaining: list[str] = []
                for g in goals:
                    g_low = g.lower()
                    if g_low in done_lower or any(
                        d in g_low or g_low in d for d in done_lower if len(d) >= 4
                    ):
                        continue
                    remaining.append(g)
                goals = remaining
                completed = _dedupe_extend(completed, done_targets, max_items=25)

            if remove_goals:
                rem_lower = {r.strip().lower() for r in remove_goals if str(r).strip()}
                goals = [g for g in goals if g.lower() not in rem_lower]

            if add_notes:
                notes = _dedupe_extend(notes, add_notes, max_items=15)

            now = time.time()
            conn.execute(
                """
                UPDATE games
                SET summary = ?,
                    progress = ?,
                    build_style = ?,
                    active_goals_json = ?,
                    completed_json = ?,
                    notes_json = ?,
                    playtime_minutes = ?,
                    achievements_summary = ?,
                    updated_at = ?
                WHERE game_key = ?
                """,
                (
                    new_summary,
                    new_progress,
                    new_build,
                    json.dumps(goals, ensure_ascii=False),
                    json.dumps(completed, ensure_ascii=False),
                    json.dumps(notes, ensure_ascii=False),
                    new_playtime,
                    new_ach,
                    now,
                    game_key,
                ),
            )
            conn.commit()
            updated = conn.execute(
                "SELECT * FROM games WHERE game_key = ?", (game_key,)
            ).fetchone()
            return self._row_to_game(updated)

    # ------------------------------------------------------------------
    # Mensajes e historial por juego
    # ------------------------------------------------------------------
    def add_exchange(
        self,
        game_key: str,
        user_text: str,
        assistant_text: str,
        *,
        source: str = "text",
        display_name: str | None = None,
        app_id: int | None = None,
    ) -> int:
        """Persiste un intercambio completo y devuelve ``unsummarized_count`` actualizado."""
        self.ensure_game(game_key, display_name or game_key, app_id=app_id)
        now = time.time()
        with self._write_lock, self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO messages (game_key, role, content, source, created_at)
                VALUES (?, 'user', ?, ?, ?)
                """,
                (game_key, user_text, source, now),
            )
            conn.execute(
                """
                INSERT INTO messages (game_key, role, content, source, created_at)
                VALUES (?, 'assistant', ?, ?, ?)
                """,
                (game_key, assistant_text, source, now + 0.001),
            )
            conn.execute(
                """
                UPDATE games
                SET unsummarized_count = unsummarized_count + 1,
                    updated_at = ?
                WHERE game_key = ?
                """,
                (now + 0.001, game_key),
            )
            conn.commit()
            row = conn.execute(
                "SELECT unsummarized_count FROM games WHERE game_key = ?", (game_key,)
            ).fetchone()
            return int(row["unsummarized_count"]) if row else 0

    def get_recent_messages(
        self, game_key: str, limit_exchanges: int = 6
    ) -> list[dict[str, Any]]:
        """Devuelve los últimos ``limit_exchanges`` intercambios en orden cronológico."""
        limit_rows = max(1, int(limit_exchanges)) * 2
        with self._get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, role, content, source, created_at
                FROM messages
                WHERE game_key = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (game_key, limit_rows),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def get_all_messages(self, game_key: str, limit: int = 120) -> list[dict[str, Any]]:
        """Devuelve el historial visible para la GUI en orden cronológico."""
        with self._get_connection() as conn:
            rows = conn.execute(
                """
                SELECT id, role, content, source, created_at
                FROM messages
                WHERE game_key = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (game_key, max(1, int(limit))),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def get_unsummarized_messages(self, game_key: str) -> list[dict[str, Any]]:
        """Devuelve los mensajes aún no consolidados en el Diario del juego."""
        with self._get_connection() as conn:
            game_row = conn.execute(
                "SELECT last_summarized_msg_id FROM games WHERE game_key = ?",
                (game_key,),
            ).fetchone()
            if game_row is None:
                return []
            last_id = int(game_row["last_summarized_msg_id"] or 0)
            rows = conn.execute(
                """
                SELECT id, role, content, source, created_at
                FROM messages
                WHERE game_key = ? AND id > ?
                ORDER BY id ASC
                """,
                (game_key, last_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_summarized(self, game_key: str, up_to_msg_id: int) -> None:
        """Marca los mensajes hasta ``up_to_msg_id`` como ya consolidados."""
        with self._write_lock, self._get_connection() as conn:
            conn.execute(
                """
                UPDATE games
                SET unsummarized_count = 0,
                    last_summarized_msg_id = MAX(last_summarized_msg_id, ?)
                WHERE game_key = ?
                """,
                (int(up_to_msg_id), game_key),
            )
            conn.commit()

    # ------------------------------------------------------------------
    # Capa 3: Búsqueda episódica FTS5 (BM25)
    # ------------------------------------------------------------------
    def search_episodic_memory(
        self, game_key: str, query: str, limit: int = 4
    ) -> list[dict[str, Any]]:
        """Busca recuerdos pasados de un juego específico usando SQLite FTS5 BM25."""
        fts_query = _sanitize_fts_query(query)
        if not fts_query:
            return []

        with self._get_connection() as conn:
            try:
                rows = conn.execute(
                    """
                    SELECT m.id, m.role, m.content, m.source, m.created_at,
                           bm25(messages_fts) AS rank
                    FROM messages_fts
                    JOIN messages m ON m.id = messages_fts.rowid
                    WHERE messages_fts MATCH ? AND m.game_key = ?
                    ORDER BY rank ASC
                    LIMIT ?
                    """,
                    (fts_query, game_key, max(1, int(limit))),
                ).fetchall()
            except sqlite3.OperationalError as e:
                logger.debug("Consulta FTS5 inválida ('%s'): %s", fts_query, e)
                return []

            results: list[dict[str, Any]] = []
            for r in rows:
                item = dict(r)
                if item["role"] == "user":
                    nxt = conn.execute(
                        """
                        SELECT content FROM messages
                        WHERE game_key = ? AND id > ? AND role = 'assistant'
                        ORDER BY id ASC LIMIT 1
                        """,
                        (game_key, item["id"]),
                    ).fetchone()
                    if nxt is not None:
                        item["paired_reply"] = str(nxt["content"])
                results.append(item)
        return results

    # ------------------------------------------------------------------
    # Limpieza / borrado
    # ------------------------------------------------------------------
    def clear_messages(self, game_key: str, *, keep_journal: bool = True) -> None:
        """Limpia los mensajes de un hilo; opcionalmente también reinicia su diario."""
        with self._write_lock, self._get_connection() as conn:
            conn.execute("DELETE FROM messages WHERE game_key = ?", (game_key,))
            if keep_journal:
                conn.execute(
                    """
                    UPDATE games
                    SET unsummarized_count = 0, last_summarized_msg_id = 0
                    WHERE game_key = ?
                    """,
                    (game_key,),
                )
            else:
                conn.execute(
                    """
                    UPDATE games
                    SET summary = '', progress = '', build_style = '',
                        active_goals_json = '[]', completed_json = '[]', notes_json = '[]',
                        unsummarized_count = 0, last_summarized_msg_id = 0
                    WHERE game_key = ?
                    """,
                    (game_key,),
                )
            conn.commit()

    def delete_game(self, game_key: str) -> bool:
        """Elimina un hilo de juego y todos sus mensajes (excepto ``general``)."""
        if game_key == GENERAL_GAME_KEY:
            self.clear_messages(GENERAL_GAME_KEY, keep_journal=False)
            return True
        with self._write_lock, self._get_connection() as conn:
            cur = conn.execute("DELETE FROM games WHERE game_key = ?", (game_key,))
            conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Renderizado compacto para el System Prompt (~120–220 tokens)
    # ------------------------------------------------------------------
    def format_journal_for_prompt(self, game_key: str) -> str:
        """Formatea el Diario de Partida en texto compacto listo para inyectar en el LLM."""
        profile = self.get_game_profile(game_key)
        if not profile:
            return ""

        if game_key == GENERAL_GAME_KEY:
            lines = ["CONVERSACIÓN ACTUAL: General · Steam (biblioteca, recomendaciones y tienda)."]
            if profile["notes"]:
                lines.append("Preferencias recordadas: " + "; ".join(profile["notes"][-5:]))
            return "\n".join(lines)

        lines = [f"JUEGO ACTIVO DEL HILO: {profile['display_name']}"]
        if profile["app_id"]:
            lines[0] += f" (AppID: {profile['app_id']})"

        meta_parts: list[str] = []
        if profile["playtime_minutes"] > 0:
            hours = profile["playtime_minutes"] / 60.0
            meta_parts.append(f"{hours:.1f}h jugadas")
        if profile["achievements_summary"]:
            meta_parts.append(f"Logros: {profile['achievements_summary']}")
        if meta_parts:
            lines.append("Datos de Steam: " + " | ".join(meta_parts))

        if profile["progress"]:
            lines.append(f"Progreso actual: {profile['progress']}")
        if profile["build_style"]:
            lines.append(f"Build / estilo: {profile['build_style']}")
        if profile["summary"]:
            lines.append(f"Resumen de partida: {profile['summary']}")
        if profile["active_goals"]:
            lines.append("Objetivos pendientes: " + "; ".join(profile["active_goals"][:6]))
        if profile["completed"]:
            lines.append("Hitos completados recientes: " + "; ".join(profile["completed"][-6:]))
        if profile["notes"]:
            lines.append("Notas: " + "; ".join(profile["notes"][-5:]))

        return "\n".join(lines)
