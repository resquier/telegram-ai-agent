"""Доставка в Telegram: режим вывода из очереди и подключение сторожей при старте."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Dispatcher

from telegram_bot import __main__ as bot_main
from telegram_bot.core.config import Settings
from telegram_bot.core.handlers import streaming
from telegram_bot.core.services.claude import StreamEvent
from telegram_bot.core.services.tmux_manager import TmuxManager
from telegram_bot.core.services.topic_config import TopicConfig

CHANNEL = (-100, 7)


def _topic_config(tmp_path: Path, stream_mode: str) -> TopicConfig:
    path = tmp_path / "topic_config.json"
    topic = {"name": "t", "type": "project", "stream_mode": stream_mode, "exec_mode": "tmux"}
    path.write_text(json.dumps({"topics": {"7": topic}}))
    return TopicConfig(str(path), str(tmp_path))


def _bot() -> MagicMock:
    bot = MagicMock()
    bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=5, text=""))
    bot.edit_message_text = AsyncMock()
    return bot


async def test_queued_prompt_honours_topic_stream_mode(tmp_path: Path) -> None:
    """Сообщение из очереди не должно сваливаться в verbose при настройке minimal."""

    async def send_stream(_key, _prompt, on_event) -> str:
        await on_event(StreamEvent("status", "Running: ls -la"))
        await on_event(StreamEvent("text", "Готово"))
        return ""

    message = MagicMock()
    message.answer = AsyncMock(return_value=SimpleNamespace(message_id=1, text=""))
    tmux = MagicMock()
    tmux.is_active.return_value = True
    tmux.send_stream = send_stream
    tmux.get_topic_config.return_value = _topic_config(tmp_path, "minimal")
    tmux.get_session_id.return_value = None
    tmux.get_session_snapshot.return_value = None
    sessions = MagicMock()
    sessions.consume_fresh_start.return_value = False

    await bot_main.process_queue_item(
        CHANNEL,
        "hi",
        [message],
        None,
        bot=MagicMock(),
        session_manager=sessions,
        tmux_manager=tmux,
    )

    sent = [c.args[0] for c in message.answer.await_args_list]
    assert "Готово" in sent
    assert not any("Running" in text for text in sent)


async def test_startup_resumes_tails_and_starts_watchdogs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        _env_file=None,
        telegram_bot_token="42:TEST",
        project_root=str(tmp_path),
        topic_config_path=str(tmp_path / "topic_config.json"),
        session_mapping_path=str(tmp_path / "mapping.json"),
        file_cache_dir=str(tmp_path / "cache"),
        telegram_proxy="",
        local_transcribe_cmd="",
        deepgram_api_key="",
    )
    calls: list[str] = []
    monkeypatch.setattr(bot_main, "get_settings", lambda: settings)
    monkeypatch.setattr(bot_main, "setup_bot_commands", AsyncMock())
    # Роутеры уже прицеплены к Dispatcher другого теста, второй раз их не подключить.
    monkeypatch.setattr(bot_main, "register_routers", lambda dp: None)
    monkeypatch.setattr(
        TmuxManager, "resume_tails", AsyncMock(side_effect=lambda *_: calls.append("resume"))
    )
    monkeypatch.setattr(TmuxManager, "start_modal_watchdog", lambda _: calls.append("modal"))
    monkeypatch.setattr(
        TmuxManager, "start_transcript_watchdog", lambda _: calls.append("transcript")
    )
    monkeypatch.setattr(
        Dispatcher, "start_polling", AsyncMock(side_effect=lambda *_, **__: calls.append("poll"))
    )

    await bot_main._start()

    assert calls == ["resume", "modal", "transcript", "poll"]


def _recovery(tmp_path: Path, mode: str):
    bot = _bot()
    tmux = MagicMock()
    buffers: dict = {}
    tmux.get_buffer.side_effect = buffers.get
    tmux.set_buffer = AsyncMock(side_effect=buffers.__setitem__)
    tmux.get_session_snapshot.return_value = ("sid", "claude", None)
    sessions = MagicMock()
    factory = streaming.make_recovery_on_event(bot, sessions, tmux, _topic_config(tmp_path, mode))
    return factory(CHANNEL), bot, buffers, sessions


@pytest.mark.parametrize(("mode", "status_messages"), [("minimal", 0), ("verbose", 2)])
async def test_recovery_delivers_per_stream_mode(
    tmp_path: Path, mode: str, status_messages: int
) -> None:
    on_event, bot, _, sessions = _recovery(tmp_path, mode)

    await on_event(StreamEvent("status", "Running: ls"))
    await on_event(StreamEvent("status", "Running: ls"))
    await on_event(StreamEvent("text", "Готово"))

    sent = [c.args for c in bot.send_message.await_args_list]
    assert sent.count((-100, "Running: ls")) == status_messages
    assert sent[-1] == (-100, "Готово")
    assert all(c.kwargs["message_thread_id"] == 7 for c in bot.send_message.await_args_list)
    sessions.record_message.assert_called_once_with(
        5, "sid", CHANNEL, provider="claude", model=None
    )


async def test_recovery_live_mode_collects_statuses_in_one_message(tmp_path: Path) -> None:
    on_event, bot, buffers, _ = _recovery(tmp_path, "live")

    await on_event(StreamEvent("status", "Running: ls"))
    await on_event(StreamEvent("status", "Running: pwd"))

    assert bot.send_message.await_count == 1  # одна заготовка, дальше она редактируется
    await buffers[CHANNEL].close()
    assert "Running: pwd" in str(bot.edit_message_text.await_args)
