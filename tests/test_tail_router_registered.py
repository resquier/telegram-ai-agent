from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from telegram_bot.__main__ import register_routers
from telegram_bot.core.handlers import tail
from telegram_bot.core.tui.modal_alert import render_modal_alert

CHAT_ID = -1001234567890
THREAD_ID = 42
EPOCH = "ad26e02f"


async def test_modal_alert_digit_button_sends_key_to_tmux(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, keyboard = render_modal_alert(
        prompt="hi", pane="", session_id=EPOCH, chat_id=CHAT_ID, thread_id=THREAD_ID
    )
    data = next(b.callback_data for row in keyboard.inline_keyboard for b in row if b.text == "1")

    sent: list[list[str]] = []
    monkeypatch.setattr(tail.subprocess, "run", lambda cmd, **_: sent.append(cmd))
    monkeypatch.setattr(tail, "_SEND_KEYS_SETTLE_SEC", 0)
    monkeypatch.setattr(tail, "_rerender", AsyncMock())
    monkeypatch.setattr(CallbackQuery, "answer", AsyncMock())

    tmux = MagicMock()
    tmux.is_active.return_value = True
    tmux.get_expected_epoch.return_value = EPOCH
    tmux.get_session_name.return_value = "cc-test"
    tmux.ensure_recovery_tail = AsyncMock()

    dp = Dispatcher()
    register_routers(dp)
    update = Update(
        update_id=1,
        callback_query=CallbackQuery(
            id="1",
            from_user=User(id=1, is_bot=False, first_name="owner"),
            chat_instance="ci",
            data=data,
            message=Message(
                message_id=2,
                date=datetime.now(UTC),
                chat=Chat(id=CHAT_ID, type="supergroup", is_forum=True),
                message_thread_id=THREAD_ID,
                text="alert",
            ),
        ),
    )

    result = await dp.feed_update(Bot(token="42:TEST"), update, tmux_manager=tmux)

    assert result is not UNHANDLED
    assert sent == [["tmux", "send-keys", "-t", "=cc-test:", "1"]]
    names = [router.name for router in dp.sub_routers]
    assert names.index("tail") < names.index("text")
