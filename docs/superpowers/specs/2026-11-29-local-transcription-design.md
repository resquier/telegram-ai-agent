# Local voice transcription

## Intent

Voice messages are transcribed by Deepgram, so every voice note leaves the
machine. Operators who already run a local speech-to-text engine (Handy with
whisper large-v3 on macOS, whisper.cpp on Linux) want the bot to use it instead.

## Goals

- Transcribe voice messages with a local command when `LOCAL_TRANSCRIBE_CMD` is set.
- Keep Deepgram as the behaviour when the variable is empty.

## Non-goals

- No cloud fallback when the local command fails: the point is that audio stays local.
- No engine-specific integration (Handy HTTP API, Python bindings, model management).

## Constraints

- Telegram voice is OGG/Opus. Handy's `--transcribe-file` and whisper.cpp read
  WAV only, so the bot converts with `ffmpeg` to 16 kHz mono PCM first.
- The command prints the transcript to stdout: plain text (whisper.cpp with
  `-nt -np`) or a JSON object with a `text` field (Handy with `--json`; its plain
  output adds a `model=...` line and a `text:` prefix).

## Approaches

1. **Generic command with a `{wav}` placeholder** (picked). Same amount of code as
   a Handy-only path, and works with any CLI engine.
2. Handy-only integration parsing `--json`. Ties a public runtime to one macOS app.
3. whisper.cpp or mlx-whisper as a Python dependency. Heavier, platform-bound,
   and duplicates a model the operator already has.

## Design

- `Settings.local_transcribe_cmd: str = ""` (`LOCAL_TRANSCRIBE_CMD`).
- `Transcriber.transcribe(audio_data)`: when the command is set, write the bytes
  to a temp dir, run `ffmpeg -i in.ogg -ar 16000 -ac 1 out.wav`, then run the
  command split with `shlex`, `{wav}` replaced by the WAV path. Stripped stdout is
  the transcript, or its `text` field when stdout parses as a JSON object. Non-zero exit, missing binary, or more than 120 s raises
  `TranscriptionError`, which the existing handlers already turn into the
  "could not transcribe" reply.
- Docs: `.env.example`, both READMEs, bot-setup and configuration references in
  `.claude/skills` and `.codex/skills`.
- One test: a fake command instead of Handy, skipped when `ffmpeg` is absent.

## Left to the builder

Log wording, temp-dir handling, exact doc phrasing.
