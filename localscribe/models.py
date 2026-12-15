"""Core data models and timestamp helpers for LocalScribe."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
import json

TRANSCRIPT_SCHEMA = 2


def new_cue_uid() -> str:
    """Stable cue identity that survives renumbering, deletion, and reordering."""
    return uuid4().hex[:12]


def format_timecode(seconds: float | int | None, decimal: str = ",") -> str:
    """Return a subtitle-style HH:MM:SS,mmm timestamp."""
    if seconds is None:
        return ""
    milliseconds = max(0, int(round(float(seconds) * 1000)))
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    secs, milliseconds = divmod(milliseconds, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{decimal}{milliseconds:03d}"


def parse_timecode(value: Any) -> float:
    """Parse seconds, HH:MM:SS,mmm, MM:SS, or Excel time values."""
    if value is None or value == "":
        return 0.0
    if isinstance(value, datetime):
        value = value.time()
    if hasattr(value, "hour") and hasattr(value, "minute") and hasattr(value, "second"):
        return (
            float(value.hour) * 3600
            + float(value.minute) * 60
            + float(value.second)
            + float(getattr(value, "microsecond", 0)) / 1_000_000
        )
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("−", "-")
    if not text:
        return 0.0
    if ":" not in text:
        return float(text)
    parts = text.split(":")
    if len(parts) == 2:
        hours, minutes, seconds = 0, int(parts[0]), parts[1]
    elif len(parts) == 3:
        hours, minutes, seconds = int(parts[0]), int(parts[1]), parts[2]
    else:
        raise ValueError(f"Unsupported timestamp: {value!r}")
    seconds_value = float(seconds.replace(",", "."))
    sign = -1 if str(hours).startswith("-") else 1
    return sign * (abs(int(hours)) * 3600 + minutes * 60 + seconds_value)


@dataclass
class Segment:
    id: int
    start: float
    end: float
    text: str
    speaker: str = ""
    confidence: float | None = None
    speaker_confidence: float | None = None
    # `id` is the display number (renumbered on save); `uid` is the stable identity.
    uid: str = field(default_factory=new_cue_uid)

    @classmethod
    def from_dict(cls, data: dict[str, Any], index: int = 0) -> "Segment":
        return cls(
            id=int(data.get("id", index + 1)),
            start=float(data.get("start", 0.0)),
            end=float(data.get("end", data.get("start", 0.0))),
            text=str(data.get("text", "")).strip(),
            speaker=str(data.get("speaker", "")),
            confidence=data.get("confidence"),
            speaker_confidence=data.get("speaker_confidence"),
            uid=str(data.get("uid") or new_cue_uid()),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Transcript:
    title: str
    segments: list[Segment]
    source_path: str = ""
    reference_path: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().astimezone().isoformat())
    duration: float = 0.0
    language: str = ""
    model: str = ""
    speaker_engine: str = ""
    id: str = field(default_factory=lambda: uuid4().hex[:12])
    json_path: str = ""
    excel_path: str = ""
    # Incremented on every committed edit; derived reports record the revision they used.
    revision: int = 0

    @property
    def text(self) -> str:
        return "\n".join(segment.text for segment in self.segments if segment.text)

    @property
    def display_date(self) -> str:
        try:
            return datetime.fromisoformat(self.created_at).strftime("%b %d, %Y, %I:%M %p")
        except (ValueError, TypeError):
            return self.created_at

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": TRANSCRIPT_SCHEMA,
            "id": self.id,
            "revision": self.revision,
            "title": self.title,
            "source_path": self.source_path,
            "reference_path": self.reference_path,
            "created_at": self.created_at,
            "duration": self.duration,
            "language": self.language,
            "model": self.model,
            "speaker_engine": self.speaker_engine,
            "text": self.text,
            "segments": [segment.to_dict() for segment in self.segments],
            "excel_path": self.excel_path,
        }

    def save(self, path: str | Path) -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.json_path = str(destination)
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(destination)
        return destination

    @classmethod
    def load(cls, path: str | Path) -> "Transcript":
        source = Path(path)
        data = json.loads(source.read_text(encoding="utf-8"))
        segments = [Segment.from_dict(item, index) for index, item in enumerate(data.get("segments", []))]
        return cls(
            id=str(data.get("id", uuid4().hex[:12])),
            title=str(data.get("title") or source.stem),
            source_path=str(data.get("source_path", "")),
            reference_path=str(data.get("reference_path", "")),
            created_at=str(data.get("created_at", datetime.now().astimezone().isoformat())),
            duration=float(data.get("duration", segments[-1].end if segments else 0.0)),
            language=str(data.get("language", "")),
            model=str(data.get("model", "")),
            speaker_engine=str(data.get("speaker_engine", "")),
            segments=segments,
            json_path=str(source),
            excel_path=str(data.get("excel_path", "")),
            revision=int(data.get("revision", 0) or 0),
        )
