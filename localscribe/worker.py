"""Isolated full-duration transcription worker. Run: python -m localscribe.worker job.json"""
from __future__ import annotations

from pathlib import Path
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import traceback
import wave
from uuid import uuid4

from .comparison import compare_transcript, load_excel_segments
from .exporters import ExportIssues, export_comparison_xlsx, export_transcript_xlsx
from .longform import (
    CHUNK_SECONDS, build_chunks, checkpoint_file, checkpoint_segments,
    job_fingerprint_options, load_checkpoint, make_job_id, save_checkpoint,
)
from .models import Transcript, Segment, format_timecode
from .protocol import CANCELLED_EXIT_CODE, EVENT_PREFIX
from .settings import ACCURACY_JOB_KEYS, AppSettings, parse_temperature_fallback
from .speakers import LocalSpeakerEncoder, SpeakerClusterState, SpeakerOptions

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class JobCancelled(Exception):
    """Raised at a safe point after the GUI requested cancellation."""


def emit(event: str, **payload) -> None:
    print(EVENT_PREFIX + json.dumps({"event": event, **payload}), flush=True)


def check_cancelled(job: dict) -> None:
    cancel_file = job.get("cancel_file")
    if cancel_file and Path(cancel_file).exists():
        raise JobCancelled()


def run_command(command: list[str]) -> subprocess.CompletedProcess:
    # No timeout is applied: media probing/extraction is allowed to run to EOF.
    return subprocess.run(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", check=False,
        creationflags=CREATE_NO_WINDOW,
    )


def probe_duration(source: Path) -> float:
    result = run_command([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(source),
    ])
    try:
        duration = float(result.stdout.strip()) if result.returncode == 0 else 0.0
        return duration if duration > 0 else 0.0
    except ValueError:
        return 0.0


def apply_process_priority(profile: str) -> None:
    try:
        if os.name == "nt" and profile in {"balanced", "strict", "custom"}:
            ctypes_module = __import__("ctypes")
            handle = ctypes_module.windll.kernel32.GetCurrentProcess()
            ctypes_module.windll.kernel32.SetPriorityClass(handle, 0x00004000)
        elif os.name != "nt" and profile == "strict":
            os.nice(5)
    except (OSError, AttributeError):
        pass


def cuda_support(torch) -> tuple[bool, str]:
    """Whether CUDA is present *and* this PyTorch build has kernels for the GPU."""
    if not torch.cuda.is_available():
        return False, "GPU acceleration was requested but CUDA is unavailable; using CPU instead."
    major, minor = torch.cuda.get_device_capability(0)
    capability = major * 10 + minor
    for arch in torch.cuda.get_arch_list():
        kind, _, number = arch.partition("_")
        if not number.isdigit():
            continue
        built = int(number)
        # SASS runs on the same major version with an equal/higher minor; PTX runs on newer GPUs.
        if (kind == "sm" and built // 10 == major and built <= capability) or (kind == "compute" and built <= capability):
            return True, ""
    return False, (
        f"This PyTorch build has no kernels for {torch.cuda.get_device_name(0)} (sm_{major}{minor}); using CPU instead. "
        "Re-run setup_localscribe.ps1 to install a compatible build."
    )


def safe_name(value: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value).strip(" .")
    return (cleaned or "Transcript")[:120]


def duration_label(seconds: float) -> str:
    return format_timecode(seconds, ".")[:-4]


def extract_chunk(ffmpeg: str, source: Path, audio_path: Path, chunk, known_duration: bool) -> None:
    command = [ffmpeg, "-nostdin", "-v", "error", "-y"]
    if known_duration:
        # Fast input seeking plus PCM re-encoding keeps chunk timestamps accurate.
        command.extend(["-ss", f"{chunk.extract_start:.6f}"])
    command.extend(["-i", str(source)])
    if known_duration:
        command.extend(["-t", f"{chunk.extract_end - chunk.extract_start:.6f}"])
    command.extend(["-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio_path)])
    extraction = run_command(command)
    if extraction.returncode != 0 or not audio_path.exists():
        detail = extraction.stderr.strip().splitlines()
        raise RuntimeError("FFmpeg could not extract an audio track. " + (detail[-1] if detail else "Check that the file contains audio."))


def wav_duration(audio_path: Path) -> float:
    with wave.open(str(audio_path), "rb") as wav:
        return wav.getnframes() / float(wav.getframerate())


def _normalized_words(text: str) -> list[str]:
    return [re.sub(r"[^\w]", "", word.casefold()) for word in text.split()]


def _merge_boundary_text(previous: str, current: str) -> str | None:
    """Join overlapping transcript wording while retaining original punctuation."""
    previous_words, current_words = previous.split(), current.split()
    previous_norm, current_norm = _normalized_words(previous), _normalized_words(current)
    if not previous_norm or not current_norm:
        return None
    if previous_norm == current_norm:
        return previous if len(previous) >= len(current) else current
    short, long = (previous_norm, current_norm) if len(previous_norm) <= len(current_norm) else (current_norm, previous_norm)
    if len(short) >= 3 and any(long[index:index + len(short)] == short for index in range(len(long) - len(short) + 1)):
        return current if len(current_words) >= len(previous_words) else previous
    # A suffix from one cue repeated as the next cue's prefix is characteristic
    # of chunk-overlap decoding. Three or more words are required to avoid
    # collapsing ordinary adjacent dialogue that happens to share a word.
    for size in range(min(len(previous_words), len(current_words)), 2, -1):
        if previous_norm[-size:] == current_norm[:size]:
            return previous + " " + " ".join(current_words[size:])
        if current_norm[-size:] == previous_norm[:size]:
            return current + " " + " ".join(previous_words[size:])
    return None


def deduplicate_boundary_segments(segments: list[Segment]) -> list[Segment]:
    """Merge duplicate/partial cues created by the one-second chunk overlap."""
    result: list[Segment] = []
    for segment in sorted(segments, key=lambda item: (item.start, item.end)):
        if result:
            previous = result[-1]
            ranges_overlap = min(previous.end, segment.end) - max(previous.start, segment.start) > 0
            merged_text = _merge_boundary_text(previous.text, segment.text) if ranges_overlap else None
            if merged_text is not None:
                previous.start = min(previous.start, segment.start)
                previous.end = max(previous.end, segment.end)
                previous.text = merged_text
                if previous.speaker != segment.speaker:
                    if not previous.speaker:
                        previous.speaker = segment.speaker
                        previous.speaker_confidence = segment.speaker_confidence
                    elif segment.speaker:
                        previous.speaker = ""
                        previous.speaker_confidence = None
                elif segment.speaker_confidence is not None:
                    previous.speaker_confidence = max(previous.speaker_confidence or 0.0, segment.speaker_confidence)
                continue
        result.append(segment)
    for index, segment in enumerate(result, start=1):
        segment.id = index
    return result


def transcribe_job(job: dict) -> dict:
    source = Path(job["source_path"]).expanduser().resolve()
    if not source.is_file():
        raise ValueError("The selected audio/video file could not be found.")
    reference_path = str(job.get("reference_path") or "")
    if reference_path and not Path(reference_path).is_file():
        raise ValueError("The selected reference Excel workbook could not be found.")

    settings_data = job.get("settings", {})
    settings = AppSettings(**{key: value for key, value in settings_data.items() if key in AppSettings.__dataclass_fields__})
    model_name = str(job.get("model") or settings.model)
    language = job.get("language") or settings.language
    prompt = str(job.get("initial_prompt") or settings.initial_prompt).strip()
    allowed, reason = settings.check_model(model_name)
    if not allowed:
        raise ValueError(reason)
    option_values = {key: getattr(settings, key) for key in ACCURACY_JOB_KEYS}
    option_values.update({key: job[key] for key in ACCURACY_JOB_KEYS if key in job})
    speaker_options = SpeakerOptions.from_mapping(option_values)
    speaker_state = SpeakerClusterState()
    speaker_encoder = None
    speaker_engine = ""
    apply_process_priority(settings.guardrail)
    os.environ["OMP_NUM_THREADS"] = str(settings.cpu_threads)
    os.environ["MKL_NUM_THREADS"] = str(settings.cpu_threads)

    import shutil
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg was not found on PATH. Install FFmpeg, restart LocalScribe, and try again.")

    data_dir = Path(job["data_dir"])
    library_dir, exports_dir = data_dir / "library", data_dir / "exports"
    models_dir = Path(job.get("model_cache_dir") or data_dir / "models")
    for directory in (library_dir, exports_dir, models_dir):
        directory.mkdir(parents=True, exist_ok=True)

    job_id = str(job.get("job_id") or make_job_id(
        source, model_name, language, job.get("task", "transcribe"), prompt,
        job_fingerprint_options(job),
    ))
    checkpoint_path = checkpoint_file(data_dir, job_id)
    check_cancelled(job)
    duration = probe_duration(source)
    chunk_seconds = float(job.get("chunk_seconds", CHUNK_SECONDS))
    chunks = build_chunks(duration, chunk_seconds=chunk_seconds)
    start_index = 0
    segments: list[Segment] = []
    detected_language = ""
    # Fixed for the life of the job (persisted in the checkpoint) so a retried
    # finalization overwrites its own output instead of creating a duplicate.
    transcript_id = uuid4().hex[:12]
    if checkpoint_path.exists():
        checkpoint = load_checkpoint(checkpoint_path, job_id)
        transcript_id = str(checkpoint.get("transcript_id") or transcript_id)
        start_index = int(checkpoint["next_chunk"])
        segments = checkpoint_segments(checkpoint)
        detected_language = str(checkpoint.get("detected_language", ""))
        if speaker_options.enabled:
            speaker_state = SpeakerClusterState.from_dict(checkpoint.get("speaker_state"))
        saved_duration = float(checkpoint.get("duration", 0.0))
        if saved_duration > 0:
            duration = saved_duration
            chunk_seconds = float(checkpoint.get("chunk_seconds", chunk_seconds))
            chunks = build_chunks(duration, chunk_seconds=chunk_seconds)
        if int(checkpoint["next_chunk"]) >= int(checkpoint["total_chunks"]):
            # The last chunk finished before a crash; skip directly to export.
            start_index = len(chunks)
        if start_index > len(chunks):
            raise ValueError("The saved checkpoint is longer than the media. Start over with this file.")
        emit("progress", percent=18, message=f"Resuming at {duration_label(chunks[start_index].start) if start_index < len(chunks) else duration_label(duration)} · {len(segments)} cues already saved")
    else:
        emit("progress", percent=5, message="Reading media · full duration enabled · no file-size limit")

    model = None
    device = "cpu"
    if start_index < len(chunks):
        emit("progress", percent=12, message=f"Loading Whisper {model_name}… (first use may download the model)")
        try:
            import torch
            import whisper
        except ImportError as error:
            raise RuntimeError("OpenAI Whisper is not installed. Run: python -m pip install -U openai-whisper") from error
        torch.set_num_threads(settings.cpu_threads)
        try:
            torch.set_num_interop_threads(max(1, min(2, settings.cpu_threads)))
        except RuntimeError:
            pass
        device = "cpu"
        if settings.use_gpu:
            usable, reason = cuda_support(torch)
            if usable:
                device = "cuda"
            else:
                emit("notice", message=reason)
        model = whisper.load_model(model_name, device=device, download_root=str(models_dir))
        if speaker_options.enabled:
            emit("progress", percent=14, message="Loading local speaker identification · first use may download the encoder…")
            try:
                speaker_encoder = LocalSpeakerEncoder(models_dir / "speaker-ecapa-voxceleb")
                speaker_engine = "SpeechBrain ECAPA-TDNN · local"
            except Exception as error:
                speaker_engine = "Unavailable · uncertain Character name cells left blank"
                emit("notice", message=f"Speaker identification is unavailable ({error}). Transcription will continue with blank Character name cells.")

    options = {
        "task": job.get("task", "transcribe"),
        "language": None if language == "auto" else language,
        "fp16": device == "cuda",
        "verbose": False,
        "temperature": parse_temperature_fallback(option_values["temperature_fallback"]),
        "beam_size": int(option_values["beam_size"]),
        "best_of": int(option_values["best_of"]),
        "condition_on_previous_text": bool(option_values["condition_on_previous_text"]),
        "word_timestamps": bool(option_values["word_timestamps"]),
        "compression_ratio_threshold": float(option_values["compression_ratio_threshold"]),
        "logprob_threshold": float(option_values["logprob_threshold"]),
        "no_speech_threshold": float(option_values["no_speech_threshold"]),
    }
    if prompt:
        options["initial_prompt"] = prompt

    # Temporary audio lives in the GUI-managed job folder, which the GUI removes
    # even if this process is force-stopped. Standalone runs use a temp folder.
    work_dir = job.get("work_dir")
    temporary_context = tempfile.TemporaryDirectory(prefix="localscribe-chunks-", dir=work_dir or None)
    with temporary_context as temporary_directory:
        audio_path = Path(temporary_directory) / "current-chunk.wav"
        for index in range(start_index, len(chunks)):
            check_cancelled(job)
            chunk = chunks[index]
            known_duration = duration > 0 and chunk.end > 0
            if known_duration:
                processed_percent = 18 + int(72 * chunk.start / duration)
                message = f"Preparing {duration_label(chunk.start)} / {duration_label(duration)} · chunk {index + 1} of {len(chunks)}"
            else:
                processed_percent = 20
                message = "Extracting audio through end-of-file…"
            emit("progress", percent=processed_percent, message=message)
            extract_chunk(ffmpeg, source, audio_path, chunk, known_duration)
            if not known_duration:
                duration = wav_duration(audio_path)
            check_cancelled(job)

            chunk_options = dict(options)
            if language == "auto" and detected_language:
                chunk_options["language"] = detected_language
            emit("progress", percent=min(90, processed_percent + 3), message=f"Transcribing {duration_label(chunk.start)} / {duration_label(duration)} · {device.upper()} · chunk {index + 1}/{len(chunks)}")
            result = model.transcribe(str(audio_path), **chunk_options)
            detected_language = str(result.get("language") or detected_language or language)
            new_segments: list[Segment] = []
            for item_index, item in enumerate(result.get("segments", [])):
                if not str(item.get("text", "")).strip():
                    continue
                absolute_start = float(item.get("start", 0.0)) + chunk.extract_start
                absolute_end = float(item.get("end", 0.0)) + chunk.extract_start
                if known_duration:
                    is_last = index == len(chunks) - 1
                    # Whisper may merge overlap speech with speech after the boundary.
                    # Keep every cue that overlaps this core chunk; the final merge
                    # removes duplicates without discarding the boundary's later words.
                    if absolute_end <= chunk.start + 0.01:
                        continue
                    if absolute_start >= chunk.end and not is_last:
                        continue
                    absolute_end = min(absolute_end, duration)
                segment = Segment.from_dict(item, item_index)
                segment.start = max(0.0, absolute_start)
                segment.end = max(segment.start, absolute_end)
                new_segments.append(segment)

            if speaker_encoder and new_segments:
                emit("progress", percent=min(91, processed_percent + 4), message=f"Identifying speakers · {duration_label(chunk.start)} / {duration_label(duration)} · up to 20, unknown left blank")
                try:
                    speaker_encoder.attribute_wav(
                        audio_path, new_segments, chunk.extract_start,
                        speaker_state, speaker_options,
                    )
                except Exception as error:
                    speaker_encoder = None
                    speaker_engine = "Unavailable · uncertain Character name cells left blank"
                    emit("notice", message=f"Speaker identification stopped ({error}). Remaining Character name cells will be blank.")
            segments.extend(new_segments)

            # Only completed chunks enter the checkpoint. Killing the current chunk
            # therefore resumes cleanly at this position on the next attempt.
            save_checkpoint(
                checkpoint_path, job_id, duration, chunks, index + 1, segments,
                detected_language, chunk_seconds,
                speaker_state.to_dict() if speaker_options.enabled else None,
                transcript_id=transcript_id,
            )
            if known_duration:
                percent = min(92, 18 + int(72 * chunk.end / duration))
                message = f"Saved {duration_label(chunk.end)} / {duration_label(duration)} · {len(segments)} cues · chunk {index + 1}/{len(chunks)}"
            else:
                percent = 90
                message = "Reached end-of-file · saving transcript…"
            emit("progress", percent=percent, message=message)

    check_cancelled(job)
    emit("progress", percent=94, message="Formatting the complete full-duration transcript…")
    segments = deduplicate_boundary_segments(segments)
    transcript = Transcript(
        id=transcript_id,
        title=source.stem,
        source_path=str(source),
        reference_path=reference_path,
        duration=duration or (segments[-1].end if segments else 0.0),
        language=detected_language if detected_language != "auto" else language,
        model=model_name,
        speaker_engine=speaker_engine or ("SpeechBrain ECAPA-TDNN · local" if any(segment.speaker for segment in segments) else ""),
        segments=segments,
    )
    basename = f"{safe_name(transcript.title)}_{transcript.id}"
    json_path = library_dir / f"{basename}.json"
    excel_path = exports_dir / f"{basename}_transcript.xlsx"
    # Stage 1 (required): commit the authoritative transcript JSON.
    transcript.save(json_path)
    emit("committed", transcript_path=str(json_path))
    warnings: list[str] = []

    # Stage 2 (optional): Excel transcript. Failure must not hide the transcript.
    issues = ExportIssues()
    excel_output = ""
    try:
        export_transcript_xlsx(transcript, excel_path, issues)
        excel_output = str(excel_path)
        transcript.excel_path = excel_output
        transcript.save(json_path)
        warnings.extend(f"Excel transcript: {message}" for message in issues.messages())
    except Exception as error:
        warnings.append(f"The transcript was saved, but the Excel export failed: {error}")

    # Stage 3 (optional): reference comparison.
    comparison_path = ""
    comparison_json_path = ""
    if reference_path:
        emit("progress", percent=97, message="Comparing the complete transcript against the reference workbook…")
        try:
            reference = load_excel_segments(reference_path)
            comparison = compare_transcript(transcript, reference, Path(reference_path).name)
            comparison_json_path = str(data_dir / "comparisons" / f"{basename}_comparison.json")
            comparison.save(comparison_json_path)
            candidate = str(exports_dir / f"{basename}_comparison.xlsx")
            comparison_issues = ExportIssues()
            try:
                export_comparison_xlsx(comparison, candidate, comparison_issues)
                comparison_path = candidate
                warnings.extend(f"Comparison workbook: {message}" for message in comparison_issues.messages())
            except Exception as error:
                warnings.append(f"The comparison was computed, but its Excel report could not be written: {error}")
        except Exception as error:
            comparison_json_path = ""
            warnings.append(
                f"The transcript was saved, but the comparison with “{Path(reference_path).name}” failed: {error}. "
                "You can retry from Compare with Excel."
            )
    checkpoint_path.unlink(missing_ok=True)
    emit("progress", percent=100, message=f"Complete · {duration_label(transcript.duration)} processed · {len(segments)} cues")
    return {
        "transcript_path": str(json_path),
        "excel_path": excel_output,
        "warnings": warnings,
        "comparison_path": comparison_path,
        "comparison_json_path": comparison_json_path,
        "segment_count": len(segments),
        "duration": transcript.duration,
        "chunks_processed": len(chunks),
        "resumed_from_chunk": start_index,
        "speaker_count": len({segment.speaker for segment in segments if segment.speaker}),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("job_file")
    args = parser.parse_args()
    try:
        job = json.loads(Path(args.job_file).read_text(encoding="utf-8-sig"))
        result = transcribe_job(job)
        emit("result", **result)
        return 0
    except JobCancelled:
        emit("notice", message="Cancelled · completed chunks remain saved for resuming.")
        return CANCELLED_EXIT_CODE
    except Exception as error:
        traceback.print_exc()
        emit("error", message=str(error))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
