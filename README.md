# LocalScribe

LocalScribe is a private Windows desktop transcription app built with **Python, OpenAI Whisper, FFmpeg, and Qt**. It accepts video or audio, creates an editable timestamped transcript, exports Excel workbooks, and compares the result with a subtitle/reference workbook.

**Current version: 1.1.0.** Media and transcripts are processed locally; LocalScribe does not upload them.

## Features

- Video/audio transcription with Tiny, Base, Small, Medium, Turbo, and Large v3 Whisper models.
- Full-duration processing with no application-imposed file-size, duration, or chunk-count limit.
- Resumable 10-minute chunks and checkpointed speaker state.
- Searchable/editable transcript with precise start/end timecodes.
- Optional local speaker attribution with numbered labels and conservative unknown handling.
- Excel, SRT, WebVTT, TXT, and JSON export.
- Excel reference comparison with text similarity, word error rate, missing/extra cues, and timing deltas.
- Light/dark themes, CUDA auto-detection with CPU fallback, and configurable workload guardrails.

## Install on Windows

### Requirements

- 64-bit Windows 10/11.
- **64-bit Python 3.10, 3.11, or 3.12**; Python 3.11 is recommended. Enable **Add python.exe to PATH** during installation.
- FFmpeg and FFprobe on `PATH`.
- Enough disk space for Python dependencies and selected Whisper models; large models require several GB.
- Internet for dependency installation and the first download of each Whisper/speaker model. Subsequent transcription is local and can run offline.

Install FFmpeg if needed:

```powershell
winget install --id Gyan.FFmpeg -e
```

Open a new terminal afterward so `ffmpeg` and `ffprobe` are on `PATH`.

### Automatic setup

1. Clone or download this repository:

   ```powershell
   git clone https://github.com/jodijacovs230-art/LocalScribe.git
   cd LocalScribe
   ```

   If Git is not installed, use **Code → Download ZIP** on GitHub, extract it, and open PowerShell in the extracted folder.

2. Run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup_localscribe.ps1
   ```

   Setup creates `.venv`, installs LocalScribe and its pinned dependencies, and runs `pip check`.

3. Start the app:

   ```powershell
   .\run_localscribe.cmd
   ```

### Manual setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\run_localscribe.cmd
```

The launcher automatically uses `.venv` when present. You can also run `localscribe` from the virtual environment or use `python -m localscribe` from the source folder.

### Optional desktop shortcut

After setup, create a shortcut that uses the project's virtual environment:

```powershell
powershell -ExecutionPolicy Bypass -File .\create_shortcut.ps1
```

### Preview the interface

The demo generates local sample Excel/JSON files and does not download a Whisper model:

```powershell
.\.venv\Scripts\python.exe -m localscribe --demo --view transcript
```

## Workflow

1. On **New transcription**, drop or choose a video/audio file. Supported inputs include MP4, MOV, MKV, AVI, WEBM, MP3, WAV, M4A, AAC, FLAC, and OGG.
2. Optionally choose an **Excel reference**. `Start` and `Text` columns are required; `End` is recommended. Common aliases and an optional `Character name`/`Speaker` column are recognized.
3. Select a Whisper model, spoken language, optional names/custom vocabulary, and whether to translate speech into English.
4. Open **Accuracy & speaker identification** to tune beam search, fallback temperatures, context, word timestamps, quality thresholds, and local speaker attribution.
5. **Reset to defaults** restores every transcription option without clearing the selected media/reference files.
6. Click **Transcribe**. FFmpeg extracts temporary 16 kHz mono audio chunks; Whisper runs in an isolated local process until the complete file has been processed.
7. Review the completed cue table. Search, edit timestamps, character names, and text, then click **Save changes**.
8. Export **XLSX**, **SRT**, **VTT**, **TXT**, or **JSON**. XLSX export also happens automatically after every successful job.
9. Open **Compare with Excel** to generate the side-by-side comparison workbook.

## Full-duration and large-video processing

- The entire source is processed to end-of-file; no transcription timeout is applied.
- Media is decoded sequentially in 10-minute chunks, so LocalScribe does not create one giant temporary WAV file.
- One-second extraction overlap protects speech at chunk boundaries. Overlapping/partial cues are merged after transcription.
- Progress displays processed duration, total duration, current chunk, and saved cue count.
- Every completed chunk is checkpointed. Starting the same source with the same accuracy/speaker options offers **Resume** or **Start over**.
- Only one chunk is extracted at a time. Long videos require proportionate processing time and should remain powered on until completion.

## Excel output

The transcript's first sheet uses these columns:

| # | Start | End | Character name | Text |
|---|-------|-----|----------------|------|
| 1 | 00:00:00,000 | 00:00:01,200 | Speaker 1 | Hello world |

Speaker labels follow **order of appearance**, from **Speaker 1** through at most **Speaker 20**. A separate local SpeechBrain ECAPA-TDNN encoder compares voice embeddings; Whisper itself only recognizes words. Short, silent, ambiguous, or otherwise uncertain cues have a **blank Character name** rather than a guessed label. Speaker identification is optional and runs on CPU.

The **Details** sheet records source, model, language, creation date, speaker count, and speaker engine/policy. Comparison workbooks contain:

- **Summary:** text match, word error rate, matched/missing/extra cues, and average timing delta.
- **Comparison:** color-coded status, text similarity, timing delta, and side-by-side transcript/reference cues with character names.

Small comparisons use global monotonic alignment; large comparisons use a banded aligner to avoid quadratic processing. Word error rate can exceed 100% when many extra words are present.

## Settings and system protection

- **Light** and **Dark** themes.
- Default model/language and optional CUDA GPU acceleration with CPU fallback.
- Accuracy, speaker-identification, theme, and workload preferences are saved locally.
- One transcription job at a time; cancellation terminates the worker process.
- **Relaxed:** up to 8 CPU threads, all models, 85% memory guideline.
- **Balanced:** up to 4 CPU threads, up to Medium, 75% memory guideline.
- **Strict:** up to 2 CPU threads, up to Small, 55% memory guideline.
- **Custom:** user-selected CPU threads and memory guideline.
- **Off:** removes model-size precautions and uses all logical processors; not recommended.

Guardrails check estimated model memory before loading and limit worker CPU threads. Memory percentages are loading guidelines, not hard operating-system memory caps.

## Local files and privacy

Source checkouts use the portable `data/` folder. An installed package uses `%LOCALAPPDATA%\LocalScribe` on Windows (or the platform's per-user data directory elsewhere), avoiding writes to Python's installation folder.

- `library/` — editable JSON transcripts.
- `exports/` — automatic Excel transcripts and comparison reports.
- `comparisons/` — reopenable comparison results.
- `checkpoints/` — resumable completed chunks for interrupted jobs.
- `models/` — Whisper and local speaker-encoder model cache.
- `settings.json` — theme, engine, accuracy, speaker, and guardrail preferences.

Set `LOCALSCRIBE_DATA_DIR` or pass `--data-dir` to use another location. The repository excludes `data/`, cached models, exports, settings, previews, and user-supplied Excel reference workbooks.

## Development and verification

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m build
```

The suite covers timestamps, JSON round trips, Excel/subtitle/text output, comparison and alignment, character-name import/export, accuracy/reset behavior, speaker limits and uncertainty, resource settings, UI editing/themes, 100-hour chunk planning, checkpoint restoration, and speaker-aware boundary merging.

An optional extended test uses a local `examples/Askin_Gucu_Ep01.xlsx`; it is skipped when that private reference workbook is absent. See `examples/README.md`.

Useful preview commands:

```powershell
python -m localscribe --view home --screenshot preview/home.png
python -m localscribe --demo --view transcript --screenshot preview/transcript.png
python -m localscribe --view settings --theme dark --screenshot preview/settings-dark.png
```

## Scope and attribution notes

Speaker labels are conservative acoustic clusters, not verified identities; review the Character name column where needed. Descript-style text-based media cutting, filler-word removal, and cloud collaboration are outside this version.

The official [WhisperAI transcription overview](https://whisperai.com/ai-transcription) and [Descript audio-to-text overview](https://www.descript.com/tools/audio-text) informed searchable/editable cues, custom vocabulary prompts, precise timestamps, recent-file history, speaker attribution, subtitle exports, and local review before export.
