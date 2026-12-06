"""
Asistente de voz local (Push-To-Talk) para SteamAgent.

Mejoras implementadas:
- Ciclo de vida completo ``start()`` / ``stop()`` liberando micrófono, teclado y audio.
- Worker dedicado con ``queue.Queue`` para no bloquear el listener global de teclado.
- Multi-backend STT: Groq Whisper API (ultra rápido), ``faster-whisper`` o ``openai-whisper``.
- Limpieza de Markdown y TTS progresivo por frases con ``edge-tts``.
- Interrupción inmediata (*barge-in*) al pulsar la tecla PTT o Escape mientras habla.
- Feedback sonoro suave al iniciar/terminar grabación y callbacks de estado para la GUI.
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import queue
import tempfile
import threading
import time
import wave
from collections.abc import Callable
from typing import Any

import edge_tts
import numpy as np
import pygame
import requests
import sounddevice as sd
from pynput import keyboard

from src.agent.brain import SteamAgent
from src.config.settings import Settings
from src.config.settings import settings as default_settings
from src.memory.game_memory import GameMemoryStore
from src.memory.resolver import GameContextResolver, ResolvedGameContext
from src.utils.text import split_into_tts_chunks

logger = logging.getLogger(__name__)

StatusCallback = Callable[[str, str], None]
TranscriptCallback = Callable[[str, str], None]
AudioLevelCallback = Callable[[float], None]
GameDetectedCallback = Callable[[ResolvedGameContext], None]


def _resolve_pynput_key(hotkey_name: str) -> Any:
    """Convierte un nombre de tecla (ej. 'f9', 'f8', 'scroll_lock') en tecla pynput."""
    name = (hotkey_name or "f9").strip().lower()
    if hasattr(keyboard.Key, name):
        return getattr(keyboard.Key, name)
    if len(name) == 1:
        return keyboard.KeyCode.from_char(name)
    logger.warning("Tecla '%s' no reconocida; usando F9 por defecto.", hotkey_name)
    return keyboard.Key.f9


def _float32_to_wav_bytes(audio_np: np.ndarray, samplerate: int) -> bytes:
    """Convierte un array float32 [-1, 1] a bytes WAV PCM16 en memoria."""
    clipped = np.clip(audio_np, -1.0, 1.0)
    pcm16 = (clipped * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(samplerate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


class SteamVoiceBot:
    """Bot de voz local Push-To-Talk con STT multi-backend y TTS progresivo."""

    def __init__(
        self,
        *,
        agent: SteamAgent | None = None,
        cfg: Settings | None = None,
        game_memory: GameMemoryStore | None = None,
        game_resolver: GameContextResolver | None = None,
        on_status_change: StatusCallback | None = None,
        on_transcript: TranscriptCallback | None = None,
        on_audio_level: AudioLevelCallback | None = None,
        on_game_detected: GameDetectedCallback | None = None,
    ) -> None:
        self.cfg = cfg or default_settings
        self.game_memory = game_memory or (
            GameMemoryStore() if self.cfg.memory_enabled else None
        )
        self.game_resolver = game_resolver or GameContextResolver()
        self.agent = agent or SteamAgent(
            profile="voice",
            cfg=self.cfg,
            game_memory=self.game_memory,
        )
        self.on_status_change = on_status_change
        self.on_transcript = on_transcript
        self.on_audio_level = on_audio_level
        self.on_game_detected = on_game_detected

        self.samplerate = 16000
        self.hotkey_name = self.cfg.voice_hotkey
        self.hotkey = _resolve_pynput_key(self.hotkey_name)
        self.tts_voice = self.cfg.voice_tts_voice
        self.tts_rate = self.cfg.voice_tts_rate
        self.beep_enabled = self.cfg.voice_beep_enabled

        self._is_recording = False
        self._last_level_emit = 0.0
        self._audio_lock = threading.Lock()
        self._audio_chunks: list[np.ndarray] = []
        self._audio_queue: queue.Queue[np.ndarray | None] = queue.Queue()

        self._stop_event = threading.Event()
        self._cancel_speech_event = threading.Event()
        self._listener: keyboard.Listener | None = None
        self._stream: sd.InputStream | None = None
        self._worker_thread: threading.Thread | None = None

        # Inicializar backend STT
        self.stt_backend, self._stt_model = self._init_stt_backend()

        # Inicializar reproductor de audio
        if not pygame.mixer.get_init():
            pygame.mixer.init()

    # ------------------------------------------------------------------
    # Inicialización de STT (Groq API → faster-whisper → openai-whisper)
    # ------------------------------------------------------------------
    def _init_stt_backend(self) -> tuple[str, Any]:
        pref = self.cfg.voice_stt_provider.lower()
        model_size = self.cfg.voice_whisper_model

        if pref in ("groq", "auto") and self.cfg.groq_api_key:
            logger.info("STT configurado: Groq Whisper API (whisper-large-v3-turbo)")
            return "groq", None

        if pref in ("faster_whisper", "auto"):
            try:
                from faster_whisper import WhisperModel  # type: ignore[import-not-found]

                logger.info("Cargando faster-whisper (%s)...", model_size)
                model = WhisperModel(model_size, device="cpu", compute_type="int8")
                return "faster_whisper", model
            except ImportError:
                if pref == "faster_whisper":
                    logger.warning(
                        "faster-whisper no está instalado; usando openai-whisper como fallback."
                    )

        import whisper

        logger.info("Cargando openai-whisper (%s)...", model_size)
        model = whisper.load_model(model_size)
        return "whisper", model

    # ------------------------------------------------------------------
    # Utilidades de estado y feedback sonoro
    # ------------------------------------------------------------------
    def _emit_status(self, state: str, detail: str = "") -> None:
        logger.debug("Estado de voz → %s (%s)", state, detail)
        if self.on_status_change:
            try:
                self.on_status_change(state, detail)
            except Exception as e:
                logger.debug("Error en callback on_status_change: %s", e)

    def _emit_transcript(
        self, role: str, text: str, game_key: str | None = None
    ) -> None:
        if self.on_transcript:
            try:
                import inspect

                sig = inspect.signature(self.on_transcript)
                if len(sig.parameters) >= 3:
                    self.on_transcript(role, text, game_key)  # type: ignore[call-arg]
                else:
                    self.on_transcript(role, text)
            except Exception as e:
                logger.debug("Error en callback on_transcript: %s", e)

    def _emit_game_detected(self, resolved: ResolvedGameContext) -> None:
        if self.on_game_detected:
            try:
                self.on_game_detected(resolved)
            except Exception as e:
                logger.debug("Error en callback on_game_detected: %s", e)

    def _emit_audio_level(self, level: float) -> None:
        if self.on_audio_level:
            try:
                self.on_audio_level(max(0.0, min(1.0, float(level))))
            except Exception as e:
                logger.debug("Error en callback on_audio_level: %s", e)

    def _play_beep(self, freq_hz: float = 660.0, duration_s: float = 0.08) -> None:
        """Reproduce un tono corto y suave para feedback PTT sin mirar la pantalla."""
        if not self.beep_enabled:
            return
        try:
            sr = 22050
            t = np.linspace(0, duration_s, int(sr * duration_s), False)
            envelope = np.linspace(1.0, 0.0, t.size)
            tone = (0.15 * np.sin(2 * np.pi * freq_hz * t) * envelope).astype(np.float32)
            sd.play(tone, sr, blocking=False)
        except Exception:
            pass

    def interrupt_speech(self) -> None:
        """Interrumpe inmediatamente la reproducción TTS actual (*barge-in*)."""
        self._cancel_speech_event.set()
        try:
            if pygame.mixer.get_init() and pygame.mixer.music.get_busy():
                pygame.mixer.music.stop()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Callbacks de audio y teclado (no bloqueantes)
    # ------------------------------------------------------------------
    def _audio_callback(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        if status:
            logger.warning("Audio input status: %s", status)
        if self._is_recording:
            with self._audio_lock:
                self._audio_chunks.append(indata.copy())
            if self.on_audio_level is not None:
                now = time.monotonic()
                if now - self._last_level_emit >= 0.04:
                    self._last_level_emit = now
                    rms = float(np.sqrt(np.mean(np.square(indata, dtype=np.float32))))
                    # Normalizar nivel de voz típico (RMS ~0.008..0.15 → 0.0..1.0)
                    level = max(0.0, min(1.0, (rms - 0.008) / 0.14))
                    self._emit_audio_level(level)

    def on_press(self, key: Any) -> None:
        """Se activa al pulsar una tecla (corre en el hilo de pynput, no bloquea)."""
        if key == keyboard.Key.esc:
            self.interrupt_speech()
            return

        if key == self.hotkey and not self._is_recording:
            # Si el agente estaba hablando, lo interrumpimos de inmediato
            self.interrupt_speech()
            with self._audio_lock:
                self._audio_chunks = []
            self._is_recording = True
            self._play_beep(freq_hz=740.0, duration_s=0.07)
            self._emit_status("RECORDING", f"Grabando... suelta [{self.hotkey_name.upper()}]")

    def on_release(self, key: Any) -> None:
        """Se activa al soltar la tecla PTT: encola el audio y libera el hilo al instante."""
        if key == self.hotkey and self._is_recording:
            self._is_recording = False
            self._emit_audio_level(0.0)
            self._play_beep(freq_hz=480.0, duration_s=0.07)

            with self._audio_lock:
                if not self._audio_chunks:
                    self._emit_status("IDLE", "Esperando comando de voz")
                    return
                audio_np = np.concatenate(self._audio_chunks, axis=0).flatten()
                self._audio_chunks = []

            # Ignorar pulsaciones accidentales muy cortas (< 0.25 s)
            if audio_np.size < int(self.samplerate * 0.25):
                self._emit_status("IDLE", "Grabación demasiado corta")
                return

            self._emit_status("TRANSCRIBING", "Procesando audio...")
            self._audio_queue.put(audio_np)

    # ------------------------------------------------------------------
    # Pipeline STT → LLM → TTS (en hilo worker dedicado)
    # ------------------------------------------------------------------
    def _transcribe_audio(self, audio_np: np.ndarray) -> str:
        if self.stt_backend == "groq":
            wav_bytes = _float32_to_wav_bytes(audio_np, self.samplerate)
            resp = requests.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {self.cfg.groq_api_key}"},
                files={"file": ("audio.wav", wav_bytes, "audio/wav")},
                data={
                    "model": "whisper-large-v3-turbo",
                    "language": "es",
                    "response_format": "json",
                },
                timeout=20,
            )
            resp.raise_for_status()
            return str(resp.json().get("text", "")).strip()

        if self.stt_backend == "faster_whisper":
            segments, _ = self._stt_model.transcribe(audio_np, language="es")
            return " ".join(seg.text.strip() for seg in segments).strip()

        result = self._stt_model.transcribe(audio_np, fp16=False, language="es")
        return str(result.get("text", "")).strip()

    async def _synthesize_chunk_to_file(self, chunk: str) -> str:
        """Sintetiza un fragmento con edge-tts a un archivo temporal .mp3."""
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmp:
            temp_audio_name = tmp.name
        rate = self.cfg.voice_tts_rate or self.tts_rate or "+15%"
        communicate = edge_tts.Communicate(chunk, self.tts_voice, rate=rate)
        await communicate.save(temp_audio_name)
        return temp_audio_name

    @staticmethod
    def _safe_remove_temp_file(path: str | None) -> None:
        if not path or not os.path.exists(path):
            return
        for _ in range(3):
            try:
                os.remove(path)
                return
            except PermissionError:
                time.sleep(0.05)

    async def _speak_text(self, text: str) -> None:
        """Sintetiza y reproduce el texto acelerado con prefetch del siguiente fragmento."""
        chunks = split_into_tts_chunks(text, max_chars=300)
        if not chunks:
            return

        self._cancel_speech_event.clear()
        self._emit_status("SPEAKING", "Respondiendo por voz...")

        pending_task: asyncio.Task[str] | None = asyncio.create_task(
            self._synthesize_chunk_to_file(chunks[0])
        )

        for idx in range(len(chunks)):
            if self._stop_event.is_set() or self._cancel_speech_event.is_set():
                if pending_task is not None:
                    pending_task.cancel()
                break

            temp_audio_name: str | None = None
            next_task: asyncio.Task[str] | None = None
            try:
                assert pending_task is not None
                temp_audio_name = await pending_task
                pending_task = None

                if self._stop_event.is_set() or self._cancel_speech_event.is_set():
                    break

                # Prefetch del siguiente fragmento en paralelo mientras suena el actual
                if idx + 1 < len(chunks):
                    next_task = asyncio.create_task(
                        self._synthesize_chunk_to_file(chunks[idx + 1])
                    )

                pygame.mixer.music.load(temp_audio_name)
                pygame.mixer.music.play()

                while pygame.mixer.music.get_busy():
                    if self._stop_event.is_set() or self._cancel_speech_event.is_set():
                        pygame.mixer.music.stop()
                        break
                    await asyncio.sleep(0.03)

                pending_task = next_task
                next_task = None
            finally:
                try:
                    pygame.mixer.music.unload()
                except Exception:
                    pass
                self._safe_remove_temp_file(temp_audio_name)
                if next_task is not None and not next_task.done():
                    next_task.cancel()

        # Limpiar si quedó alguna tarea cancelada con archivo ya creado
        if pending_task is not None:
            if pending_task.done() and not pending_task.cancelled():
                try:
                    self._safe_remove_temp_file(pending_task.result())
                except Exception:
                    pass
            else:
                pending_task.cancel()

    def _worker_loop(self) -> None:
        """Bucle del hilo worker que procesa audios secuencialmente."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            while not self._stop_event.is_set():
                try:
                    audio_np = self._audio_queue.get(timeout=0.3)
                except queue.Empty:
                    continue

                if audio_np is None:
                    break

                try:
                    text = self._transcribe_audio(audio_np)
                    logger.info("Transcripción STT: %s", text)
                    if not text:
                        self._emit_status("IDLE", "No se detectó voz clara")
                        continue

                    # Detección bajo demanda del juego activo (0% CPU en reposo)
                    resolved = self.game_resolver.resolve_active_game()
                    if self.game_memory is not None:
                        _, created = self.game_memory.ensure_game(
                            resolved.game_key,
                            resolved.display_name,
                            app_id=resolved.app_id,
                        )
                        if created and resolved.is_in_game:
                            self.game_resolver.seed_game_from_steam(
                                self.game_memory,
                                resolved.game_key,
                                app_id=resolved.app_id,
                                display_name=resolved.display_name,
                            )
                    self._emit_game_detected(resolved)

                    self._emit_transcript("user", text, resolved.game_key)
                    self._emit_status("THINKING", "Consultando a SteamAgent...")

                    response = self.agent.chat(
                        text,
                        response_mode="voice",
                        game_key=resolved.game_key,
                        game_name=resolved.display_name,
                        app_id=resolved.app_id,
                        source="voice",
                    )
                    logger.info("Respuesta Agente: %s", response)
                    self._emit_transcript("assistant", response, resolved.game_key)

                    loop.run_until_complete(self._speak_text(response))
                    self._emit_status(
                        "IDLE",
                        f"Listo — mantén [{self.hotkey_name.upper()}] para hablar",
                    )
                except Exception as e:
                    logger.error("Error procesando turno de voz: %s", e, exc_info=True)
                    self._emit_status("ERROR", f"Error de voz: {e}")
        finally:
            loop.close()

    # ------------------------------------------------------------------
    # Ciclo de vida start / stop
    # ------------------------------------------------------------------
    def start(self) -> None:
        """Inicia el worker, el micrófono y el listener global hasta que se llame a ``stop()``."""
        self._stop_event.clear()
        self._worker_thread = threading.Thread(
            target=self._worker_loop, name="steam-voice-worker", daemon=True
        )
        self._worker_thread.start()

        logger.info(
            "Iniciando asistente de voz (STT=%s, tecla=%s)",
            self.stt_backend,
            self.hotkey_name.upper(),
        )
        self._emit_status(
            "IDLE",
            f"Activo ({self.stt_backend}) — mantén [{self.hotkey_name.upper()}] para hablar",
        )

        self._stream = sd.InputStream(
            samplerate=self.samplerate,
            channels=1,
            dtype="float32",
            callback=self._audio_callback,
        )
        self._listener = keyboard.Listener(
            on_press=self.on_press,
            on_release=self.on_release,
        )

        try:
            self._stream.start()
            self._listener.start()
            while not self._stop_event.is_set() and self._listener.is_alive():
                self._stop_event.wait(timeout=0.25)
        finally:
            self._cleanup_resources()

    def stop(self) -> None:
        """Detiene de forma limpia el listener, micrófono, reproducción y worker."""
        if self._stop_event.is_set():
            return
        logger.info("Deteniendo SteamVoiceBot...")
        self._is_recording = False
        self._emit_audio_level(0.0)
        self._stop_event.set()
        self.interrupt_speech()
        self._audio_queue.put(None)

        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass

        self._cleanup_resources()

        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=3.0)

        self._emit_status("STOPPED", "Asistente de voz detenido")

    def _cleanup_resources(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None
