"""Под macOS нет /proc, хотя очистка процессов стоит на пути запуска и остановки сессий."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from telegram_bot.core.services import process_cleanup, tmux_spawn


def _fake_tmux(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
    # Панель «есть», чтобы прошёл весь путь очистки; настоящий tmux не вызывается.
    stdout = "123\n" if "display-message" in args else ""
    return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")


@pytest.fixture(autouse=True)
def _no_procfs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(process_cleanup, "_PROC", tmp_path / "no-proc")
    monkeypatch.setattr(subprocess, "run", _fake_tmux)


def test_cleanup_without_procfs_does_not_raise() -> None:
    assert process_cleanup.cleanup_tmux_runtime(session_name="cc-x") == 0


def test_spawn_without_procfs_starts_session(tmp_path: Path) -> None:
    assert tmux_spawn.spawn_tmux_sync(
        name="cc-x", session_dir=tmp_path / "s", cwd=str(tmp_path), startup_cmd=["claude"]
    )
