"""
Módulo de caché basado en SQLite para el proyecto SteamAgent.

Proporciona un sistema de caché key-value con expiración automática,
modo WAL para concurrencia segura entre hilos, serialización JSON determinista
y un decorador ``@cached`` que ignora ``self``/``cls`` en métodos y evita
cachear respuestas de error.
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import json
import logging
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from src.config.paths import get_data_dir

logger = logging.getLogger(__name__)

# Ruta al archivo de base de datos SQLite
DB_PATH: Path = get_data_dir() / "cache.db"


def _default_should_cache(result: Any) -> bool:
    """Devuelve False si el resultado es None o un diccionario con clave 'error'."""
    if result is None:
        return False
    if isinstance(result, dict) and "error" in result:
        return False
    return True


def _serialize_key_part(value: Any) -> str:
    """Serializa argumentos de manera determinista para generar claves de caché."""
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return repr(value)


def _strip_instance_arg(func: Callable[..., Any], args: tuple[Any, ...]) -> tuple[Any, ...]:
    """Elimina ``self`` o ``cls`` de ``args`` cuando ``func`` es un método de clase/instancia."""
    if not args:
        return args
    try:
        params = list(inspect.signature(func).parameters.keys())
    except (TypeError, ValueError):
        return args

    if params and params[0] in ("self", "cls"):
        return args[1:]
    return args


class CacheManager:
    """Gestor de caché basado en SQLite con soporte de expiración automática."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        logger.info("CacheManager inicializado con DB en: %s", self._db_path)

    @contextmanager
    def _get_connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self._db_path), timeout=5.0)
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cache (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    expires_at REAL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_cache_expires_at ON cache(expires_at)"
            )
            conn.commit()
        logger.debug("Tabla 'cache' verificada/creada correctamente.")

    def get(self, key: str) -> Any | None:
        """Obtiene un valor del caché por su clave, eliminándolo si expiró."""
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT value, expires_at FROM cache WHERE key = ?", (key,)
            ).fetchone()

        if row is None:
            logger.debug("Cache MISS (no encontrado): %s", key)
            return None

        value_str, expires_at = row

        if expires_at < time.time():
            logger.debug("Cache MISS (expirado): %s", key)
            self.delete(key)
            return None

        logger.debug("Cache HIT: %s", key)
        try:
            return json.loads(value_str)
        except json.JSONDecodeError:
            self.delete(key)
            return None

    def set(self, key: str, value: Any, ttl: int = 300) -> None:
        """Almacena un valor serializable en JSON con tiempo de vida ``ttl`` (segundos)."""
        try:
            value_str = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError) as e:
            logger.warning(
                "No se pudo serializar el valor para la clave '%s': %s", key, e
            )
            return

        expires_at = time.time() + ttl

        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO cache (key, value, expires_at)
                VALUES (?, ?, ?)
                """,
                (key, value_str, expires_at),
            )
            conn.commit()
        logger.debug("Cache SET: %s (TTL=%ds)", key, ttl)

    def delete(self, key: str) -> None:
        with self._get_connection() as conn:
            conn.execute("DELETE FROM cache WHERE key = ?", (key,))
            conn.commit()
        logger.debug("Cache DELETE: %s", key)

    def clear(self) -> None:
        with self._get_connection() as conn:
            conn.execute("DELETE FROM cache")
            conn.commit()
        logger.info("Cache limpiado completamente.")

    def cleanup(self) -> int:
        """Elimina todas las entradas expiradas del caché y devuelve la cantidad borrada."""
        now = time.time()
        with self._get_connection() as conn:
            cursor = conn.execute(
                "DELETE FROM cache WHERE expires_at < ?", (now,)
            )
            deleted = cursor.rowcount
            conn.commit()
        if deleted:
            logger.info("Cleanup: %d entradas expiradas eliminadas.", deleted)
        else:
            logger.debug("Cleanup: no se encontraron entradas expiradas.")
        return deleted


# Singleton a nivel de módulo
cache_manager = CacheManager()


def cached(
    ttl: int = 300,
    key_prefix: str = "",
    *,
    manager: CacheManager | None = None,
    should_cache: Callable[[Any], bool] | None = None,
    include_attrs: tuple[str, ...] = (),
):
    """Decorador que cachea el resultado de una función o método.

    - Ignora automáticamente ``self``/``cls`` para que el caché sea persistente
      entre instancias y reinicios.
    - Opcionalmente incluye atributos de ``self`` (``include_attrs``, p. ej.
      ``('user_id', 'country_code')``) en la clave para evitar colisiones.
    - Por defecto no cachea ``None`` ni diccionarios que contengan ``'error'``.
    """
    predicate = should_cache or _default_should_cache

    def decorator(func: Callable[..., Any]):
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any):
            target_manager = manager or cache_manager
            effective_args = _strip_instance_arg(func, args)

            attr_parts: dict[str, Any] = {}
            if include_attrs and args and len(effective_args) < len(args):
                instance = args[0]
                for attr in include_attrs:
                    attr_parts[attr] = getattr(instance, attr, None)

            raw_key = (
                f"{key_prefix}{func.__qualname__}:"
                f"{_serialize_key_part(attr_parts)}:"
                f"{_serialize_key_part(effective_args)}:"
                f"{_serialize_key_part(kwargs)}"
            )
            if len(raw_key) > 180:
                digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
                cache_key = f"{key_prefix}{func.__name__}:{digest}"
            else:
                cache_key = raw_key

            cached_result = target_manager.get(cache_key)
            if cached_result is not None:
                logger.debug(
                    "Decorador @cached: HIT para '%s'.",
                    func.__name__,
                )
                return cached_result

            result = func(*args, **kwargs)

            if predicate(result):
                target_manager.set(cache_key, result, ttl=ttl)
            else:
                logger.debug(
                    "Decorador @cached: omitido almacenamiento para '%s' (resultado no cacheable).",
                    func.__name__,
                )
            return result

        return wrapper

    return decorator
