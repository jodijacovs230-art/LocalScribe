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
- Excel reference comparison with cue text match, standard word error rate, missing/extra cues, and timing deltas.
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

   Setup creates `.venv`, installs a tested PyTorch build plus the locked dependencies in `requirements-lock.txt`, runs `pip check`, and smoke-tests the inference stack. Your global Python is not changed; delete `.venv` to roll back.

   PyTorch selection (`-Device auto` by default):

   | Hardware | Build installed |
   |---|---|
   | NVIDIA GPU, compute capability 5.0–9.0 (e.g. GTX 10xx, RTX 20/30/40) | `torch 2.14.1+cu126` (needs NVIDIA driver 525+) |
   | No NVIDIA GPU, or anything else | `torch 2.14.1+cpu` |

   Force a choice with `-Device cuda` or `-Device cpu`. PyTorch 2.14 is the last release with prebuilt kernels for Maxwell/Pascal/Volta GPUs; newer CUDA 13 builds start at Turing (sm_75) and need driver 580+. Earlier LocalScribe versions pinned `torch 2.5.1`, which is affected by [CVE-2025-32434](https://github.com/pytorch/pytorch/security/advisories/GHSA-53q9-r3pm-6pq6).

3. Start the app:

   ```powershell
   .\run_localscribe.cmd
   ```

### Manual setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install torch==2.14.1+cu126 torchaudio==2.11.0+cu126 --index-url https://download.pytorch.org/whl/cu126
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe -m pip install --no-deps .
.\run_localscribe.cmd
```

Use `cpu` instead of `cu126` (in both the versions and the index URL) on machines without a supported NVIDIA GPU.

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
7. Review the completed cue table. Search, edit timestamps, character names, and text, then click **Save changes**. Remove cues with **Delete cue**; a cue with empty text is not saved (it is never silently deleted).
8. Export **XLSX**, **SRT**, **VTT**, **TXT**, or **JSON**. XLSX export also happens automatically after every successful job.
9. Open **Compare with Excel** to generate the side-by-side comparison workbook.

### Editing safety

- The saved JSON transcript is the single authoritative document. Each cue has a stable ID, so deleting or reordering cues never shifts speaker or other metadata onto a neighboring cue.
- If you have unsaved edits, LocalScribe asks **Save / Discard / Cancel** before leaving the transcript, opening another one, exporting, comparing, or closing. Exports therefore always contain what you see.
- Every save creates a new transcript revision. A comparison made before your latest edits is marked **out of date** with a **Re-run comparison** button, and is re-run before being exported.
- A finished transcription never replaces a transcript that has unsaved edits; it is added to Recent files instead.

## Full-duration and large-video processing

- The entire source is processed to end-of-file; no transcription timeout is applied.
- Media is decoded sequentially in 10-minute chunks, so LocalScribe does not create one giant temporary WAV file.
- One-second extraction overlap protects speech at chunk boundaries. Overlapping/partial cues are merged after transcription.
- Progress displays processed duration, total duration, current chunk, and saved cue count.
- Every completed chunk is checkpointed. Starting the same source with the same accuracy/speaker options offers **Resume** or **Start over**.
- Once recognition finishes, the transcript JSON is committed first. Excel export and the optional reference comparison run afterwards; if either fails (for example a locked workbook or an unreadable reference), you still get the transcript plus a warning, and comparison can be retried from **Compare with Excel**. An unreadable reference workbook is rejected before transcription starts.
- Retrying an interrupted finalization reuses the same transcript identity, so it never creates duplicate library entries.
- **Cancel** asks the worker to stop at the next safe point and force-stops it after 1.5 seconds. On Windows the worker and its child processes (FFmpeg) run in a Job Object, so cancelling or closing LocalScribe also stops them. Temporary chunk audio lives in a per-job folder under `data/jobs/` that is always removed; folders left by a crash are cleaned up at the next start.
- Only one LocalScribe window can use a data folder at a time.
- Only one chunk is extracted at a time. Long videos require proportionate processing time and should remain powered on until completion.

## Excel output

The transcript's first sheet uses these columns:

| # | Start | End | Character name | Text |
|---|-------|-----|----------------|------|
| 1 | 00:00:00,000 | 00:00:01,200 | Speaker 1 | Hello world |

Speaker labels follow **order of appearance**, from **Speaker 1** through at most **Speaker 20**. A separate local SpeechBrain ECAPA-TDNN encoder compares voice embeddings; Whisper itself only recognizes words. Short, silent, ambiguous, or otherwise uncertain cues have a **blank Character name** rather than a guessed label. Speaker identification is optional and runs on CPU.

The **Details** sheet records source, model, language, creation date, speaker count, and speaker engine/policy. Comparison workbooks contain:

- **Summary:** cue text match, word error rate, matched/missing/extra cues, and average timing delta.
- **Comparison:** color-coded status, cue text match, timing delta, and side-by-side transcript/reference cues with character names.

**Word error rate** is standard WER: word-level edit distance (substitutions + insertions + deletions) between *all* transcript words and *all* reference words in time order, divided by the number of reference words. It does not depend on how the text is split into cues, so `hello` + `world` versus `hello world` is 0%. It can exceed 100% when many extra words are present; with an empty reference it is 0% if the transcript is also empty and 100% otherwise. It is computed exactly with a bit-parallel algorithm, so episode-length files stay fast.

**Cue text match** is the average per-cue similarity after aligning cues, so it *does* reflect cue splitting and alignment. Small comparisons use global monotonic alignment; large comparisons use a candidate-window aligner to avoid quadratic processing.

All text is written to Excel as literal text, so dialogue beginning with `=`, `+`, `-`, or `@` is never interpreted as a formula. Characters Excel cannot store (such as vertical tabs) are replaced with `�`, and cells over Excel's 32,767-character limit are visibly marked as truncated. LocalScribe warns you whenever either happens; the JSON transcript always keeps the original text. If the target workbook is open in Excel, you get a clear "close it and try again" message and nothing is lost.

## Settings and system protection

- **Light** and **Dark** themes.
- Default model/language and optional CUDA GPU acceleration with CPU fallback.
- Accuracy, speaker-identification, theme, and workload preferences are saved locally.
- One transcription job at a time; cancellation stops the worker and its child processes.
- If CUDA is enabled but the installed PyTorch build has no kernels for your GPU, LocalScribe uses the CPU and tells you why.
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
- `jobs/` — temporary per-job folders (job file and chunk audio); removed automatically.
- `models/` — Whisper and local speaker-encoder model cache.
- `localscribe.lock` — prevents two LocalScribe windows from using the same data folder.
- `settings.json` — theme, engine, accuracy, speaker, and guardrail preferences.

Set `LOCALSCRIBE_DATA_DIR` or pass `--data-dir` to use another location. The repository excludes `data/`, cached models, exports, settings, previews, and user-supplied Excel reference workbooks.

### Model provenance

Whisper checkpoints are verified by the `openai-whisper` package's built-in SHA-256 check. The speaker encoder is pinned to Hugging Face commit `0f99f2d` of `speechbrain/spkrec-ecapa-voxceleb`, and every file is verified against a SHA-256 manifest in `localscribe/speakers.py` **before** anything is loaded (`hyperparams.yaml` is HyperPyYAML, which instantiates Python objects; the checkpoints go through `torch.load`). Verified local files load fully offline. Missing or mismatched files are downloaded from the pinned commit and verified before replacing anything; a file that fails verification is never loaded, and transcription continues with blank Character name cells. An empty local `custom.py` stops SpeechBrain from fetching an optional remote Python module.

## Development and verification

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m build
```

The suite covers timestamps, JSON round trips, Excel/subtitle/text output, comparison and alignment, character-name import/export, accuracy/reset behavior, speaker limits and uncertainty, resource settings, UI editing/themes, 100-hour chunk planning, checkpoint restoration, and speaker-aware boundary merging. `tests/test_release_a_outputs.py` and `tests/test_release_a_workflow.py` cover edit/export consistency, delete-and-save-twice, stale comparisons, split-invariant WER against a reference implementation, literal and loss-aware Excel cells, locked workbooks, speaker-model verification, worker start failure, cooperative and forced cancellation of the whole process tree on Windows, partial success after a bad reference, and idempotent finalization.

After changing `torch`, `torchaudio`, `speechbrain`, or `openai-whisper`, re-run these smoke tests in the new environment before updating `requirements-lock.txt`: `torch.cuda.get_arch_list()` contains your GPU's `sm_XY`; Whisper loads a cached model and transcribes a short WAV on both CUDA and CPU; `LocalSpeakerEncoder` loads with networking disabled; and the full pytest suite passes.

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
