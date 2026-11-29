# Local Voice Transcription Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Transcribe voice messages with a local CLI command when `LOCAL_TRANSCRIBE_CMD` is set, Deepgram otherwise.

**Architecture:** `Transcriber.transcribe()` gets a local branch: OGG bytes → temp file → `ffmpeg` → 16 kHz mono WAV → user command with `{wav}` → stdout is the transcript. Callers do not change.

**Tech Stack:** Python 3 asyncio subprocesses, `shlex`, `tempfile`, pydantic-settings, pytest.

**Spec:** `docs/superpowers/specs/2026-11-29-local-transcription-design.md`

## Global Constraints

- Env var `LOCAL_TRANSCRIBE_CMD`, default empty; empty keeps Deepgram behaviour unchanged.
- No fallback to Deepgram when the local command fails.
- Whole local transcription (ffmpeg + command) is limited to 120 s.
- ffmpeg args: `-nostdin -loglevel error -y -i <in.ogg> -ar 16000 -ac 1 -c:a pcm_s16le <out.wav>`.
- Comments and docstrings in Russian with «ё» (owner rule); log messages in English (repo practice).

## Review Focus

- Command hangs → killed at 120 s, `TranscriptionError`, no orphan process (test with `sleep`).
- Command missing from PATH / typo → `TranscriptionError`, not an unhandled `FileNotFoundError` (test).
- Command exits non-zero → `TranscriptionError` whose message carries the stderr tail (test).
- Command without `{wav}` → WAV path appended as the last argument (test).
- Path with spaces in the command → works when quoted, because of `shlex.split` (doc line in `.env.example`).

---

### Task 1: Local command branch in Transcriber

**Files:**
- Modify: `src/telegram_bot/core/config.py` (next to `deepgram_api_key`)
- Modify: `src/telegram_bot/core/services/transcriber.py`
- Modify: `.env.example`, `README.md`, `README.ru.md`, `.claude/skills/bot-setup/SKILL.md`, `.codex/skills/bot-setup/SKILL.md`, `.claude/skills/project-knowledge/references/configuration.md`, `.codex/skills/project-knowledge/references/configuration.md`
- Test: `tests/test_local_transcriber.py`

**Interfaces:**
- Produces: `Settings.local_transcribe_cmd: str = ""`; `Transcriber.transcribe(audio_data: bytes) -> str` unchanged signature, raises `TranscriptionError` on every local failure.

- [ ] **Step 1: Write the failing tests** in `tests/test_local_transcriber.py`, module-level `pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, ...)`. Helper builds a 1 s OGG/Opus clip with `ffmpeg -f lavfi -i sine=frequency=440:duration=1 -c:a libopus -f ogg pipe:1`, and `Settings(_env_file=None, telegram_bot_token="1:x", local_transcribe_cmd=...)`.
  - `test_local_cmd_gets_16k_mono_wav`: command `{sys.executable} -c "import sys,wave; w=wave.open(sys.argv[1]); print('ok', w.getframerate(), w.getnchannels())" {wav}` → `== "ok 16000 1"`.
  - `test_local_cmd_without_placeholder_appends_wav`: same script without `{wav}` → `== "ok 16000 1"`.
  - `test_local_cmd_nonzero_exit_raises`: script writes `boom` to stderr and exits 3 → `TranscriptionError`, `"boom" in str(exc)`.
  - `test_local_cmd_missing_binary_raises`: `/nonexistent/stt {wav}` → `TranscriptionError`.
  - `test_local_cmd_timeout_raises`: monkeypatch `transcriber._LOCAL_TIMEOUT_SEC = 1`, command `sleep 30` → `TranscriptionError` in under 5 s.

- [ ] **Step 2: Run** `uv run pytest tests/test_local_transcriber.py -q` — Expected: FAIL (`local_transcribe_cmd` unknown / Deepgram path raises "not configured").

- [ ] **Step 3: Implement.** `config.py`: `local_transcribe_cmd: str = ""` with a Russian comment. `transcriber.py`: `_LOCAL_TIMEOUT_SEC = 120`; `Transcriber.__init__` stores the command; `transcribe()` returns `await self._transcribe_local(audio_data)` when set; private `async def _run(args: list[str]) -> bytes` (create_subprocess_exec with stdout/stderr PIPE; `OSError` → `TranscriptionError`; non-zero exit → `TranscriptionError` with last 300 chars of stderr; on `CancelledError`/timeout kill and wait the process). `_transcribe_local` wraps ffmpeg + command in one `asyncio.wait_for(..., _LOCAL_TIMEOUT_SEC)` inside `tempfile.TemporaryDirectory()`; returns stripped decoded stdout; logs length like the Deepgram path.

- [ ] **Step 4: Run** `uv run pytest tests/test_local_transcriber.py -q` — Expected: 5 passed.

- [ ] **Step 5: Docs.** `.env.example`: commented `LOCAL_TRANSCRIBE_CMD=` block with Handy and whisper.cpp examples, note on `{wav}`, quoting and ffmpeg. READMEs, bot-setup skills, configuration references: one line each that `LOCAL_TRANSCRIBE_CMD` replaces Deepgram and needs `ffmpeg`.

- [ ] **Step 6: Full checks** — `uv run ruff check . && uv run ruff format --check . && uv run mypy src/ mcp-servers/bot/server.py && uv run pytest -q` all green.

- [ ] **Step 7: Commit** spec, plan, code, tests, docs: `feat(voice): local transcription via LOCAL_TRANSCRIBE_CMD`.

### Task 2: Enable on the owner's machine (not in the repo)

- [ ] Append `LOCAL_TRANSCRIBE_CMD=/Applications/Handy.app/Contents/MacOS/handy --transcribe-file {wav} --json` to the bot's `.env` without reading it.
- [ ] `launchctl kickstart -k gui/$(id -u)/<service-label>`; bot log shows startup without errors.
- [ ] Owner sends a real voice message; bot log shows the local transcription, the reply has the right text.
