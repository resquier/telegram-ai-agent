import json

from telegram_bot.core.tui.transcript import ClaudeTranscriptParser

# Служебные записи Claude Code: на них Claude не отвечает, значит, ход они не открывают
# и не закрывают. Иначе бот шлёт «Claude finished the turn without a text response».


def _user(content: object, **extra: object) -> str:
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}, **extra})


def _text_reply(text: str) -> str:
    return json.dumps(
        {
            "type": "assistant",
            "requestId": "req_1",
            "message": {"content": [{"type": "text", "text": text}], "stop_reason": "end_turn"},
        }
    )


def test_compact_summary_does_not_open_a_turn() -> None:
    parser = ClaudeTranscriptParser()
    summary = _user("This session is being continued...", isCompactSummary=True)

    assert parser.parse(summary)[0] == []
    assert parser.current_turn_id is None
    assert parser.is_turn_boundary(summary) is False

    events, _ = parser.parse(_user("next question"))
    assert [event.type for event in events] == ["turn_start"]


def test_compact_boundary_outside_a_turn_does_not_open_one() -> None:
    parser = ClaudeTranscriptParser()
    boundary = json.dumps(
        {"type": "system", "subtype": "compact_boundary", "compactMetadata": {"preTokens": 9}}
    )

    assert parser.parse(boundary)[0] == []
    assert parser.current_turn_id is None


def test_meta_record_mid_turn_keeps_the_turn() -> None:
    """Тело скилла Claude Code пишет посреди хода от имени пользователя, помечая isMeta."""
    parser = ClaudeTranscriptParser()
    parser.parse(_user("question"))
    turn = parser.current_turn_id
    skill = _user([{"type": "text", "text": "Base directory for this skill: ..."}], isMeta=True)

    assert parser.parse(skill)[0] == []
    assert parser.is_turn_boundary(skill) is False

    parser.parse(_text_reply("answer"))
    finals = [e for e in parser.flush_pending_terminal() if e.type == "result_message"]
    assert [(e.content, e.turn_id) for e in finals] == [("answer", turn)]
