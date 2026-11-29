import asyncio
from pathlib import Path
from types import SimpleNamespace

from telegram_bot.core.services.tail_runner import TailRunner

SID = "ccabbeb3-dc4b-41a2-945c-96ef6da91345"


def test_running_tail_follows_transcript_moved_to_worktree(tmp_path: Path) -> None:
    """EnterWorktree mid-tail moves the jsonl; the tail must keep reading it."""
    old = tmp_path / "-proj" / f"{SID}.jsonl"
    old.parent.mkdir()
    old.write_text('{"a": 1}\n')
    state = SimpleNamespace(session_name="s", session_id=SID, offset=0, provider="claude")
    runner = TailRunner(
        channel_key=None,
        state=state,
        output_path=old,
        on_event=lambda e: None,
        cancel_event=asyncio.Event(),
        save_state=lambda: None,
        tmux_alive=lambda s: True,
        existence_deadline=0.0,
    )
    assert [line for line, _ in runner._read_new_lines()] == ['{"a": 1}']

    new = tmp_path / "-proj--claude-worktrees-task" / f"{SID}.jsonl"
    new.parent.mkdir()
    new.write_text('{"a": 1}\n{"b": 2}\n')
    old.unlink()

    assert runner._read_new_lines() == []  # vanished: re-point, read next poll
    assert [line for line, _ in runner._read_new_lines()] == ['{"b": 2}']
