"""Диалог доверия к новой папке: бот должен выбрать «доверяю», не выходя из Claude."""

from __future__ import annotations

import subprocess

import pytest

from telegram_bot.core.tui import capture

PTR = "\u276f"  # указатель выбранной строки в Claude Code
# Claude Code 2.1.332: по умолчанию выбран выход.
NO_SELECTED = f" Quick safety check\n\n {PTR} No, exit\n   Yes, I trust this folder\n"
YES_SELECTED = f" Quick safety check\n\n   No, exit\n {PTR} Yes, I trust this folder\n"
# Прежний вариант: согласие выбрано сразу.
OLD_DIALOG = f" {PTR} 1. Yes, I trust this folder\n   2. No, exit\n"
PROMPT = f"{PTR} \n"


@pytest.mark.parametrize(
    ("first_screen", "expected_keys"),
    [(NO_SELECTED, ["Down", "Enter"]), (OLD_DIALOG, ["Enter"])],
)
async def test_trust_dialog_is_accepted(
    monkeypatch: pytest.MonkeyPatch, first_screen: str, expected_keys: list[str]
) -> None:
    screen = [first_screen]
    keys: list[str] = []

    def send(args: list[str], **_: object) -> None:
        keys.append(args[-1])
        if args[-1] == "Down":
            screen[0] = YES_SELECTED
        elif screen[0] == NO_SELECTED:
            raise subprocess.CalledProcessError(1, args)  # Claude вышел, сессии нет
        else:
            screen[0] = PROMPT

    monkeypatch.setattr(capture.subprocess, "run", send)
    monkeypatch.setattr(capture, "_capture_pane", lambda _: screen[0])
    monkeypatch.setattr(capture, "_POLL_INTERVAL_SEC", 0)

    assert await capture.await_prompt_ready("cc-x", timeout=5)
    assert keys == expected_keys
