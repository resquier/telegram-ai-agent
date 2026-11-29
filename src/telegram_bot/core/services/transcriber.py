"""Распознавание голосовых: Deepgram или локальная команда (Handy, whisper.cpp)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shlex
import signal
import tempfile
from pathlib import Path

from deepgram import AsyncDeepgramClient

from telegram_bot.core.config import Settings

logger = logging.getLogger(__name__)

_TRANSCRIPTION_TIMEOUT_SEC = 30
# ffmpeg и локальная модель вместе: длинное голосовое на CPU идёт дольше облака.
_LOCAL_TIMEOUT_SEC = 120


class TranscriptionError(Exception):
    """Raised when transcription fails."""


class Transcriber:
    def __init__(self, settings: Settings) -> None:
        self._local_cmd = shlex.split(settings.local_transcribe_cmd)
        # ponytail: один локальный запуск за раз — модель тяжёлая, параллельные копии
        # на одном GPU/CPU только мешают друг другу. Семафор на N, если понадобится.
        self._local_lock = asyncio.Lock()
        self._enabled = bool(settings.deepgram_api_key)
        self._client = (
            AsyncDeepgramClient(api_key=settings.deepgram_api_key) if self._enabled else None
        )
        if self._local_cmd:
            logger.info("Voice transcription: local command %s", self._local_cmd[0])

    async def transcribe(self, audio_data: bytes) -> str:
        """Transcribe audio bytes via the local command or Deepgram Nova-3.

        Returns transcript text (may be empty for non-speech audio).
        Raises TranscriptionError on any failure or if nothing is configured.
        """
        if self._local_cmd:
            # Без отката в облако: локальный режим нужен, чтобы голос не уходил наружу.
            return await self._transcribe_local(audio_data)
        if not self._enabled or self._client is None:
            raise TranscriptionError("Deepgram API key not configured")
        try:
            response = await asyncio.wait_for(
                self._client.listen.v1.media.transcribe_file(
                    request=audio_data,
                    model="nova-3",
                    language="ru",
                    smart_format=True,
                ),
                timeout=_TRANSCRIPTION_TIMEOUT_SEC,
            )
        except TimeoutError:
            logger.warning("Deepgram transcription timed out after %ds", _TRANSCRIPTION_TIMEOUT_SEC)
            raise TranscriptionError("Deepgram transcription timed out") from None
        except Exception as exc:
            logger.warning("Deepgram API error: %s", exc)
            raise TranscriptionError(f"Deepgram API error: {exc}") from exc

        channels = response.results.channels
        if not channels or not channels[0].alternatives:
            logger.info("Transcription done, empty response (silence or corrupted audio)")
            return ""

        transcript: str = channels[0].alternatives[0].transcript
        logger.info("Transcription done, length=%d chars", len(transcript))
        return transcript

    async def _transcribe_local(self, audio_data: bytes) -> str:
        """OGG → WAV 16 кГц моно через ffmpeg → локальная команда; её stdout и есть текст."""
        with tempfile.TemporaryDirectory(prefix="voice-") as tmp:
            ogg = str(Path(tmp, "voice.ogg"))
            wav = str(Path(tmp, "voice.wav"))
            Path(ogg).write_bytes(audio_data)
            args = [arg.replace("{wav}", wav) for arg in self._local_cmd]
            if not any("{wav}" in arg for arg in self._local_cmd):
                args.append(wav)
            ffmpeg = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", ogg]
            ffmpeg += ["-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav]
            # Таймаут считается после очереди, иначе ожидание соседа съест время.
            async with self._local_lock:
                try:
                    async with asyncio.timeout(_LOCAL_TIMEOUT_SEC):
                        await _run(ffmpeg)
                        stdout = await _run(args)
                except TimeoutError:
                    logger.warning("Local transcription timed out after %ds", _LOCAL_TIMEOUT_SEC)
                    raise TranscriptionError("Local transcription timed out") from None
        transcript = _stdout_text(stdout.decode(errors="replace").strip())
        logger.info("Local transcription done, length=%d chars", len(transcript))
        return transcript


def _stdout_text(out: str) -> str:
    """Текст из вывода команды: поле text из JSON-объекта (handy --json), иначе весь вывод."""
    try:
        data = json.loads(out)
    except ValueError:
        return out
    if isinstance(data, dict):
        # Нет текста (тишина, {"text": null}) — пусто, не сырой JSON в промпт.
        return str(data.get("text") or "").strip()
    return out


async def _run(args: list[str]) -> bytes:
    """Запускает процесс и возвращает stdout; при отмене (таймаут) убивает всю группу процесса."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # Своя группа процессов: при таймауте убиваем и внуков обёртки (sh -c, скрипт),
            # иначе они держат пайпы и proc.wait() ждёт их до конца.
            start_new_session=True,
        )
    except OSError as exc:
        logger.warning("Cannot start %s: %s", args[0], exc)
        raise TranscriptionError(f"Cannot start {args[0]}: {exc}") from exc
    try:
        stdout, stderr = await proc.communicate()
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()
        raise
    if proc.returncode != 0:
        tail = stderr.decode(errors="replace").strip()[-300:]
        logger.warning("%s exited with %s: %s", args[0], proc.returncode, tail)
        raise TranscriptionError(f"{args[0]} exited with {proc.returncode}: {tail}")
    return stdout
