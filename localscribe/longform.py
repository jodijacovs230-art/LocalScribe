"""Full-duration media chunking and resumable checkpoint helpers."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any
import json

from .models import Segment
from .settings import ACCURACY_JOB_KEYS

# A 10-minute 16 kHz mono PCM chunk is about 19 MB. There is deliberately no
# maximum input size, media duration, or number of chunks.
CHUNK_SECONDS = 600.0
CHUNK_OVERLAP_SECONDS = 1.0
CHECKPOINT_SCHEMA = 1


@dataclass(frozen=True)
class AudioChunk:
    index: int
    start: float
    end: float
    extract_start: float
    extract_end: float


def build_chunks(duration: float, chunk_seconds: float = CHUNK_SECONDS, overlap: float = CHUNK_OVERLAP_SECONDS) -> list[AudioChunk]:
    """Cover the complete duration, including the exact final fraction of a chunk."""
    if chunk_seconds <= 0:
        raise ValueError("Chunk duration must be positive.")
    duration = max(0.0, float(duration))
    if duration == 0:
        # Unknown-duration inputs are extracted to EOF in one pass.
        return [AudioChunk(0, 0.0, 0.0, 0.0, 0.0)]
    chunks = []
    for index, start in enumerate(range(0, int(duration * 1_000_000), int(chunk_seconds * 1_000_000))):
        core_start = start / 1_000_000
        if core_start >= duration:
            break
        core_end = min(duration, core_start + chunk_seconds)
        chunks.append(AudioChunk(
            index=index,
            start=core_start,
            end=core_end,
            extract_start=max(0.0, core_start - (overlap if index else 0.0)),
            extract_end=min(duration, core_end + overlap),
        ))
    # The integer-step loop above is safe for ordinary media, while this guard
    # also covers sub-microsecond final fragments without dropping them.
    if not chunks or chunks[-1].end < duration:
        start = chunks[-1].end if chunks else 0.0
        chunks.append(AudioChunk(len(chunks), start, duration, max(0.0, start - overlap), duration))
    return chunks


def job_fingerprint_options(job: dict[str, Any]) -> dict[str, Any]:
    """Options that must match when resuming a partially completed job."""
    return {key: job.get(key) for key in ACCURACY_JOB_KEYS if key in job}


def make_job_id(source: Path, model: str, language: str, task: str, initial_prompt: str, options: dict[str, Any] | None = None) -> str:
    """Identify resumable work by media content metadata and Whisper options."""
    source = source.expanduser().resolve()
    stat = source.stat()
    identity = {
        "source": str(source), "size": stat.st_size, "modified_ns": stat.st_mtime_ns,
        "model": model, "language": language, "task": task, "prompt": initial_prompt.strip(),
        "chunk_seconds": CHUNK_SECONDS, "schema": CHECKPOINT_SCHEMA,
        "accuracy_and_speakers": options or {},
    }
    serialized = json.dumps(identity, ensure_ascii=False, sort_keys=True)
    return sha256(serialized.encode("utf-8")).hexdigest()[:20]


def checkpoint_file(data_dir: Path, job_id: str) -> Path:
    return data_dir / "checkpoints" / f"{job_id}.json"


def load_checkpoint(path: Path, job_id: str) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if data.get("schema_version") != CHECKPOINT_SCHEMA or data.get("job_id") != job_id:
        raise ValueError("This checkpoint belongs to a different transcription job.")
    if not 0 <= int(data.get("next_chunk", 0)) <= int(data.get("total_chunks", 0)):
        raise ValueError("The transcription checkpoint has an invalid chunk position.")
    return data


def save_checkpoint(
    path: Path, job_id: str, duration: float, chunks: list[AudioChunk],
    next_chunk: int, segments: list[Segment], detected_language: str,
    chunk_seconds: float = CHUNK_SECONDS,
    speaker_state: dict[str, Any] | None = None,
    transcript_id: str = "",
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": CHECKPOINT_SCHEMA,
        "job_id": job_id,
        "duration": duration,
        "total_chunks": len(chunks),
        "chunk_seconds": chunk_seconds,
        "next_chunk": next_chunk,
        "detected_language": detected_language,
        "segments": [segment.to_dict() for segment in segments],
    }
    if speaker_state is not None:
        payload["speaker_state"] = speaker_state
    if transcript_id:
        # Lets a retried finalization reuse the same output identity.
        payload["transcript_id"] = transcript_id
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def checkpoint_segments(checkpoint: dict[str, Any]) -> list[Segment]:
    return [Segment.from_dict(item, index) for index, item in enumerate(checkpoint.get("segments", []))]
