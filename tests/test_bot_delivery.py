"""Доставка в Telegram: режим вывода из очереди и подключение сторожей при старте."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Dispatcher
from aiogram.exceptions import TelegramForbiddenError

from telegram_bot import __main__ as bot_main
from telegram_bot.core.config import Settings
from telegram_bot.core.handlers import recovery, streaming
from telegram_bot.core.services import providers, tmux_recovery
from telegram_bot.core.services import tmux_manager as tmux_manager_module
from telegram_bot.core.services.claude import StreamEvent
from telegram_bot.core.services.tmux_manager import TmuxManager
from telegram_bot.core.services.tmux_state import TmuxSessionState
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
        telegram_proxy="http://127.0.0.1:1",
        local_transcribe_cmd="",
        deepgram_api_key="",
    )
    calls: list[str] = []
    started: dict[str, object] = {}
    # Список разрешённых переменных общий на процесс: правим копии.
    monkeypatch.setattr(providers, "_AGENT_APP_ENV", set(providers._AGENT_APP_ENV))
    monkeypatch.setattr(providers, "_CODEX_ENV_ALLOWLIST", set(providers._CODEX_ENV_ALLOWLIST))
    monkeypatch.setattr(bot_main, "get_settings", lambda: settings)
    monkeypatch.setattr(bot_main, "setup_bot_commands", AsyncMock())
    # Миграция tmux-сервера убивает настоящие сессии бота, в тесте ей не место.
    monkeypatch.setattr(
        bot_main, "_ensure_dedicated_tmux_tmpdir", lambda *_: calls.append("tmux-dir")
    )
    # Роутеры уже прицеплены к Dispatcher другого теста, второй раз их не подключить.
    monkeypatch.setattr(bot_main, "register_routers", lambda dp: None)
    monkeypatch.setattr(
        TmuxManager, "resume_tails", AsyncMock(side_effect=lambda *_: calls.append("resume"))
    )
    monkeypatch.setattr(TmuxManager, "start_modal_watchdog", lambda _: calls.append("modal"))
    monkeypatch.setattr(
        TmuxManager, "start_transcript_watchdog", lambda _: calls.append("transcript")
    )

    async def poll(dp: Dispatcher, bot, **_: object) -> None:
        calls.append("poll")
        started.update(dp=dp, bot=bot)

    monkeypatch.setattr(Dispatcher, "start_polling", poll)

    await bot_main._start()

    assert calls == ["tmux-dir", "resume", "modal", "transcript", "poll"]
    dp = started["dp"]
    assert started["bot"].session.proxy == "http://127.0.0.1:1"
    # Голосовые в пачках и пересылках идут через тот же распознаватель, что и одиночные.
    assert dp["forward_batcher"]._transcriber is dp["transcriber"]
    env = providers.agent_process_env(base_env={"SSH_AUTH_SOCK": "/s", "TELEGRAM_BOT_TOKEN": "x"})
    assert env["SSH_AUTH_SOCK"] == "/s"  # без него ssh из топиков не работает
    assert "TELEGRAM_BOT_TOKEN" not in env


def _recovery(tmp_path: Path, mode: str):
    bot = _bot()
    tmux = MagicMock()
    buffers: dict = {}
    tmux.get_buffer.side_effect = buffers.get
    tmux.set_buffer = AsyncMock(side_effect=lambda key, buf, **_: buffers.__setitem__(key, buf))
    tmux.close_buffer = AsyncMock()
    tmux.activate_next_buffer = AsyncMock()
    tmux.discard_next_buffer = AsyncMock()
    tmux.get_session_snapshot.return_value = ("sid", "claude", None)
    sessions = MagicMock()
    factory = recovery.make_recovery_on_event(bot, sessions, tmux, _topic_config(tmp_path, mode))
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


def _state(name: str, session_id: str) -> TmuxSessionState:
    return TmuxSessionState(
        session_name=name,
        session_dir="",
        session_id=session_id,
        mode="free",
        cwd="/tmp",
        mcp_config="",
        chat_id=CHANNEL[0],
    )


async def test_recovery_keeps_delivering_after_forbidden(tmp_path: Path) -> None:
    """Хвост живёт часами: после одной ошибки прав доставка должна продолжиться."""
    on_event, bot, _, _ = _recovery(tmp_path, "minimal")
    bot.send_message.side_effect = [
        TelegramForbiddenError(method=MagicMock(), message="no rights"),
        SimpleNamespace(message_id=6, text=""),
    ]

    await on_event(StreamEvent("text", "первый"))
    await on_event(StreamEvent("text", "второй"))

    assert bot.send_message.await_args.args == (-100, "второй")


async def test_watchdog_alerts_once_per_dialog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Перерисовка открытого диалога не должна слать новый запрос каждые несколько секунд."""
    manager = TmuxManager(sessions_dir=tmp_path)
    manager._sessions[CHANNEL] = _state("cc-test", "sid")
    panes = iter(["dialog 1s", "dialog 2s", "idle", "dialog again"])
    alerts: list[str] = []

    async def capture(_name: str) -> str:
        return next(panes)

    async def alert(channel_key, _state, pane: str, **_: object) -> None:
        alerts.append(pane)
        manager._modal_alerted_channels.add(channel_key)

    monkeypatch.setattr(tmux_manager_module, "capture_pane", capture)
    monkeypatch.setattr(tmux_manager_module, "is_modal_present", lambda p: "dialog" in p)
    monkeypatch.setattr(manager, "_send_modal_idle_alert", alert)

    for _ in range(4):
        await manager._check_channel_modal(CHANNEL)

    assert alerts == ["dialog 1s", "dialog again"]


async def test_resume_tails_skips_broken_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Кривая запись в state.json не должна ронять запуск бота по кругу."""
    manager = TmuxManager(sessions_dir=tmp_path)
    manager._sessions[CHANNEL] = _state("cc-bad", "not-a-uuid")
    manager._sessions[(-100, 8)] = _state("cc-good", "ccabbeb3-dc4b-41a2-945c-96ef6da91345")
    started: list[str] = []

    async def tail(_manager, _key, state, *_: object) -> None:
        started.append(state.session_name)

    monkeypatch.setattr(manager, "_tmux_alive", lambda _: True)
    monkeypatch.setattr(tmux_recovery, "run_recovery_tail", tail)

    await manager.resume_tails(lambda _: AsyncMock())
    await asyncio.sleep(0)

    assert started == ["cc-good"]


def test_topic_without_stream_mode_is_minimal(tmp_path: Path) -> None:
    path = tmp_path / "topic_config.json"
    path.write_text(json.dumps({"topics": {"7": {"name": "t", "type": "project"}}}))
    config = TopicConfig(str(path), str(tmp_path))
    assert config.get_topic(7).stream_mode == "minimal"
    assert config.get_topic(8).stream_mode == "minimal"


@pytest.mark.parametrize(
    ("blocks", "response", "expected"),
    [
        (["Готово"], "Готово", ["Готово"]),
        (["Сейчас посмотрю", "Готово"], "Готово", ["Готово"]),
        (["Сейчас посмотрю"], "", ["Сейчас посмотрю"]),  # оборвалось без итога
    ],
)
async def test_reply_without_tmux_comes_once(
    blocks: list[str], response: str, expected: list[str]
) -> None:
    """Без tmux в чат идёт только итог: последний текстовый блок не должен задваиваться."""

    async def send_stream(_key, _prompt, on_event, **_: object) -> str:
        for block in blocks:
            await on_event(StreamEvent("text", block))
            await on_event(StreamEvent("status", "Running: ls"))
        return response

    message = MagicMock()
    message.answer = AsyncMock(return_value=SimpleNamespace(message_id=1, text=""))
    sessions = MagicMock()
    sessions.send_stream = send_stream

    await streaming.send_streaming_response(message, sessions, CHANNEL, "hi")

    sent = [c.args[0] for c in message.answer.await_args_list]
    assert [text for text in sent if text in blocks] == expected
