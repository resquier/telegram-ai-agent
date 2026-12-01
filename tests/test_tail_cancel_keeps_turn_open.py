import asyncio
import contextlib
import json
from pathlib import Path
from types import SimpleNamespace

from telegram_bot.core.services.claude import StreamEvent
from telegram_bot.core.services.tail_runner import TailRunner


def test_cancelled_tail_does_not_close_a_running_turn(tmp_path: Path) -> None:
    """При выключении бота задачу слежения отменяют посреди хода.

    Claude при этом работает дальше, ход дочитает следующий процесс бота.
    Закрыть ход заглушкой «Claude finished the turn without a text response» нельзя.
    """
    transcript = tmp_path / "s.jsonl"
    transcript.write_text(json.dumps({"type": "user", "message": {"content": "question"}}) + "\n")
    events: list[StreamEvent] = []
    runner = TailRunner(
        channel_key=None,
        state=SimpleNamespace(session_name="s", session_id="s", offset=0, provider="claude"),
        output_path=transcript,
        on_event=events.append,
        cancel_event=asyncio.Event(),
        save_state=lambda: None,
        tmux_alive=lambda s: True,
        existence_deadline=0.0,
    )

    async def scenario() -> None:
        task = asyncio.create_task(runner.run())
        while not events:
            await asyncio.sleep(0.01)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(scenario(), timeout=5))

    assert [event.type for event in events] == ["turn_start"]
