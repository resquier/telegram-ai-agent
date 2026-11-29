from __future__ import annotations

import asyncio
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from telegram_bot.core.config import Settings
from telegram_bot.core.services import transcriber
from telegram_bot.core.services.transcriber import Transcriber, TranscriptionError

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

# Подставная «модель»: печатает частоту и число каналов полученного WAV.
_WAV_PROBE = (
    "import sys, wave; w = wave.open(sys.argv[1]); print('ok', w.getframerate(), w.getnchannels())"
)


def _ogg_clip() -> bytes:
    """Секунда тона в OGG/Opus — как голосовое из Telegram."""
    return subprocess.run(
        [
            *("ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1"),
            *("-c:a", "libopus", "-f", "ogg", "pipe:1"),
        ],
        check=True,
        capture_output=True,
    ).stdout


def _transcriber(cmd: str) -> Transcriber:
    return Transcriber(
        Settings(_env_file=None, telegram_bot_token="1:x", local_transcribe_cmd=cmd)  # type: ignore[call-arg]
    )


def _py(code: str) -> str:
    return f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"


async def test_local_cmd_gets_16k_mono_wav() -> None:
    text = await _transcriber(_py(_WAV_PROBE) + " {wav}").transcribe(_ogg_clip())
    assert text == "ok 16000 1"


async def test_local_cmd_without_placeholder_appends_wav() -> None:
    text = await _transcriber(_py(_WAV_PROBE)).transcribe(_ogg_clip())
    assert text == "ok 16000 1"


async def test_local_cmd_json_output_uses_text_field() -> None:
    # Так отвечает `handy --transcribe-file ... --json`.
    code = "import json; print(json.dumps({'model': 'm', 'text': 'Привет, мир.'}))"
    text = await _transcriber(_py(code) + " {wav}").transcribe(_ogg_clip())
    assert text == "Привет, мир."


async def test_local_cmd_nonzero_exit_raises() -> None:
    cmd = _py("import sys; sys.stderr.write('boom'); sys.exit(3)") + " {wav}"
    with pytest.raises(TranscriptionError, match="boom"):
        await _transcriber(cmd).transcribe(_ogg_clip())


async def test_local_cmd_missing_binary_raises() -> None:
    with pytest.raises(TranscriptionError, match="/nonexistent/stt"):
        await _transcriber("/nonexistent/stt {wav}").transcribe(_ogg_clip())


async def test_local_cmd_timeout_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transcriber, "_LOCAL_TIMEOUT_SEC", 1)
    started = time.monotonic()
    cmd = _py("import time; time.sleep(30)") + " {wav}"
    with pytest.raises(TranscriptionError, match="timed out"):
        await _transcriber(cmd).transcribe(_ogg_clip())
    assert time.monotonic() - started < 5


async def test_local_cmd_timeout_kills_wrapper_children(monkeypatch: pytest.MonkeyPatch) -> None:
    # Обёртка: sh не делает exec, sleep — внук, который держит пайпы.
    monkeypatch.setattr(transcriber, "_LOCAL_TIMEOUT_SEC", 1)
    started = time.monotonic()
    with pytest.raises(TranscriptionError, match="timed out"):
        await _transcriber("sh -c 'sleep 31.7; echo late' {wav}").transcribe(_ogg_clip())
    assert time.monotonic() - started < 5
    alive = subprocess.run(["pgrep", "-f", "sleep 31.7"], capture_output=True, text=True)
    assert alive.stdout == ""


async def test_local_cmd_runs_one_at_a_time(tmp_path: Path) -> None:
    # Второй запуск при живом первом падает: lock-файл уже существует.
    lock = tmp_path / "busy"
    code = (
        "import os, sys, time; p = sys.argv[1]; fd = os.open(p, os.O_CREAT | os.O_EXCL); "
        "time.sleep(0.3); os.close(fd); os.remove(p); print('done')"
    )
    stt = _transcriber(f"{_py(code)} {shlex.quote(str(lock))}")
    clip = _ogg_clip()
    assert await asyncio.gather(stt.transcribe(clip), stt.transcribe(clip)) == ["done", "done"]


async def test_local_cmd_json_without_text_is_empty() -> None:
    code = "import json; print(json.dumps({'model': 'm', 'text': None}))"
    assert await _transcriber(_py(code) + " {wav}").transcribe(_ogg_clip()) == ""
