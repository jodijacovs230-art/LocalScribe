"""Timestamp-aware, monotonic transcript/reference comparison."""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import asdict, dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable
import json
import re
import unicodedata

from openpyxl import load_workbook

from .models import Segment, Transcript, parse_timecode


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def text_similarity(left: str, right: str) -> float:
    left_normalized, right_normalized = normalize_text(left), normalize_text(right)
    if not left_normalized and not right_normalized:
        return 1.0
    if not left_normalized or not right_normalized:
        return 0.0
    if left_normalized == right_normalized:
        return 1.0
    return SequenceMatcher(None, left_normalized, right_normalized).ratio()


def word_edit_distance(hypothesis: list[str], reference: list[str]) -> int:
    """Exact word-level Levenshtein distance (substitutions + insertions + deletions).

    Uses Myers/Hyyro bit-parallel dynamic programming with Python integers as
    arbitrary-width bit vectors: O(len(hypothesis) * len(reference) / word size).
    This keeps whole-episode WER exact without a quadratic pure-Python loop.
    """
    m = len(reference)
    if not m:
        return len(hypothesis)
    if not hypothesis:
        return m
    peq: dict[str, int] = {}
    for index, word in enumerate(reference):
        peq[word] = peq.get(word, 0) | (1 << index)
    mask = (1 << m) - 1
    high = 1 << (m - 1)
    pv, mv, score = mask, 0, m
    for word in hypothesis:
        eq = peq.get(word, 0)
        xv = eq | mv
        xh = ((((eq & pv) + pv) & mask) ^ pv) | eq
        ph = mv | (~(xh | pv) & mask)
        mh = pv & xh
        if ph & high:
            score += 1
        elif mh & high:
            score -= 1
        # Global distance: the top DP row increases by one per hypothesis word.
        ph = ((ph << 1) | 1) & mask
        mh = (mh << 1) & mask
        pv = mh | (~(xv | ph) & mask)
        mv = ph & xv
    return score


def _ordered_words(segments: list[Segment]) -> list[str]:
    ordered = sorted(segments, key=lambda segment: (segment.start, segment.end))
    return [word for segment in ordered for word in normalize_text(segment.text).split()]


def word_error_rate(generated: list[Segment], reference: list[Segment]) -> tuple[float, int, int]:
    """Standard WER over the full ordered word sequence, independent of cue boundaries.

    Returns (wer_percent, word_errors, reference_words). With an empty reference,
    WER is 0% when the transcript is also empty and 100% otherwise.
    """
    hypothesis_words, reference_words = _ordered_words(generated), _ordered_words(reference)
    errors = word_edit_distance(hypothesis_words, reference_words)
    if not reference_words:
        return (0.0 if not hypothesis_words else 100.0), errors, 0
    return round(100 * errors / len(reference_words), 1), errors, len(reference_words)


def _timing_similarity(left: Segment, right: Segment) -> float:
    delta = abs(left.start - right.start)
    overlap = max(0.0, min(left.end, right.end) - max(left.start, right.start))
    union = max(left.end, right.end) - min(left.start, right.start)
    overlap_score = overlap / union if union > 0 else 0.0
    start_score = max(0.0, 1.0 - delta / 12.0)
    return max(start_score * 0.8, overlap_score)


def _quality(left: Segment, right: Segment) -> tuple[float, float, float]:
    text = text_similarity(left.text, right.text)
    timing = _timing_similarity(left, right)
    return text * 0.75 + timing * 0.25, text, timing


def _acceptable(quality: float, text: float, timing: float) -> bool:
    # Strong timing or wording evidence can align a cue; a weak combination of
    # both should remain missing/extra rather than creating a false match.
    return timing >= 0.80 or text >= 0.55 or (text >= 0.45 and quality >= 0.32)


def _align_small(generated: list[Segment], reference: list[Segment]) -> list[tuple[int | None, int | None]]:
    """Global monotonic alignment for small/medium transcripts."""
    n, m = len(generated), len(reference)
    gap = -0.12
    previous = [j * gap for j in range(m + 1)]
    back = [bytearray(m + 1) for _ in range(n + 1)]
    for j in range(1, m + 1):
        back[0][j] = 2
    for i in range(1, n + 1):
        current = [i * gap] + [0.0] * m
        back[i][0] = 1
        for j in range(1, m + 1):
            quality, _, _ = _quality(generated[i - 1], reference[j - 1])
            scores = (previous[j - 1] + quality - 0.30, previous[j] + gap, current[j - 1] + gap)
            move = max(range(3), key=scores.__getitem__)
            current[j] = scores[move]
            back[i][j] = move
        previous = current
    pairs: list[tuple[int | None, int | None]] = []
    i, j = n, m
    while i or j:
        move = back[i][j]
        if i and j and move == 0:
            quality, text, timing = _quality(generated[i - 1], reference[j - 1])
            if _acceptable(quality, text, timing):
                pairs.append((i - 1, j - 1))
            else:
                pairs.extend(((i - 1, None), (None, j - 1)))
            i, j = i - 1, j - 1
        elif i and (not j or move == 1):
            pairs.append((i - 1, None))
            i -= 1
        else:
            pairs.append((None, j - 1))
            j -= 1
    return list(reversed(pairs))


def _align_large(generated: list[Segment], reference: list[Segment]) -> list[tuple[int | None, int | None]]:
    """Banded alignment that avoids quadratic work on television-length files."""
    pairs: list[tuple[int | None, int | None]] = []
    reference_starts = [segment.start for segment in reference]
    last_reference = -1
    used: set[int] = set()
    n, m = len(generated), len(reference)
    for index, segment in enumerate(generated):
        expected = round(index * m / max(1, n))
        candidates = set(range(max(last_reference + 1, expected - 12), min(m, expected + 13)))
        nearby = bisect_left(reference_starts, segment.start)
        candidates.update(range(max(last_reference + 1, nearby - 25), min(m, nearby + 26)))
        best: tuple[float, int] | None = None
        for candidate in sorted(candidates):
            if candidate in used:
                continue
            quality, text, timing = _quality(segment, reference[candidate])
            if _acceptable(quality, text, timing) and (best is None or quality > best[0]):
                best = quality, candidate
        if best is None:
            pairs.append((index, None))
        else:
            reference_index = best[1]
            for missing in range(last_reference + 1, reference_index):
                if missing not in used:
                    pairs.append((None, missing))
                    used.add(missing)
            pairs.append((index, reference_index))
            used.add(reference_index)
            last_reference = reference_index
    for index in range(m):
        if index not in used:
            pairs.append((None, index))
    pairs.sort(key=lambda pair: (
        generated[pair[0]].start if pair[0] is not None else reference[pair[1]].start,
        pair[0] is None,
    ))
    return pairs


@dataclass
class ComparisonRow:
    status: str
    similarity: float = 0.0
    timing_delta: float | None = None
    transcript_id: int | None = None
    transcript_start: float | None = None
    transcript_end: float | None = None
    transcript_text: str = ""
    transcript_speaker: str = ""
    reference_id: int | None = None
    reference_start: float | None = None
    reference_end: float | None = None
    reference_text: str = ""
    reference_speaker: str = ""


@dataclass
class ComparisonResult:
    transcript_name: str
    reference_name: str
    rows: list[ComparisonRow]
    metrics: dict[str, float | int] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now().astimezone().isoformat())
    # Identity/revision of the transcript this report was computed from. None means
    # the report predates revision tracking and cannot be verified as current.
    transcript_id: str = ""
    transcript_revision: int | None = None

    def is_current_for(self, transcript: Transcript) -> bool:
        if self.transcript_revision is None:
            return False
        if self.transcript_id and self.transcript_id != transcript.id:
            return False
        return self.transcript_revision == transcript.revision

    def save(self, path: str | Path) -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(destination)
        return destination

    @classmethod
    def load(cls, path: str | Path) -> "ComparisonResult":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            transcript_name=data["transcript_name"], reference_name=data["reference_name"],
            rows=[ComparisonRow(**{
                key: value for key, value in row.items() if key in ComparisonRow.__dataclass_fields__
            }) for row in data.get("rows", [])],
            metrics=data.get("metrics", {}), created_at=data.get("created_at", ""),
            transcript_id=str(data.get("transcript_id", "") or ""),
            transcript_revision=data.get("transcript_revision"),
        )


def compare_segments(generated: list[Segment], reference: list[Segment], transcript_name: str = "Transcript", reference_name: str = "Reference") -> ComparisonResult:
    pairs = _align_small(generated, reference) if len(generated) * len(reference) <= 200_000 else _align_large(generated, reference)
    rows: list[ComparisonRow] = []
    similarities: list[float] = []
    timing_deltas: list[float] = []
    matched = exact_text = 0
    for generated_index, reference_index in pairs:
        current = generated[generated_index] if generated_index is not None else None
        expected = reference[reference_index] if reference_index is not None else None
        if current and expected:
            similarity = text_similarity(current.text, expected.text)
            delta = current.start - expected.start
            same_text = normalize_text(current.text) == normalize_text(expected.text)
            if same_text and abs(delta) <= 0.08:
                status = "Exact"
            elif same_text:
                status = "Timing shift"
            elif similarity >= 0.85:
                status = "Minor edit"
            else:
                status = "Changed"
            matched += 1
            exact_text += int(same_text)
            similarities.append(similarity)
            timing_deltas.append(abs(delta))
            rows.append(ComparisonRow(
                status=status, similarity=similarity * 100, timing_delta=delta,
                transcript_id=current.id, transcript_start=current.start, transcript_end=current.end,
                transcript_text=current.text, transcript_speaker=current.speaker,
                reference_id=expected.id, reference_start=expected.start, reference_end=expected.end,
                reference_text=expected.text, reference_speaker=expected.speaker,
            ))
        elif current:
            similarities.append(0.0)
            rows.append(ComparisonRow(
                status="Missing in reference", transcript_id=current.id,
                transcript_start=current.start, transcript_end=current.end, transcript_text=current.text,
                transcript_speaker=current.speaker,
            ))
        elif expected:
            similarities.append(0.0)
            rows.append(ComparisonRow(
                status="Missing in transcript", reference_id=expected.id,
                reference_start=expected.start, reference_end=expected.end, reference_text=expected.text,
                reference_speaker=expected.speaker,
            ))
    wer, word_errors, reference_word_count = word_error_rate(generated, reference)
    metrics = {
        # Cue-level text agreement: depends on how cues are split/aligned.
        "similarity": round(100 * sum(similarities) / max(1, len(generated), len(reference)), 1),
        # Recognition accuracy: standard WER over the whole ordered word sequence.
        "wer": wer,
        "word_errors": word_errors,
        "reference_words": reference_word_count,
        "matched": matched,
        "exact": exact_text,
        "missing_in_transcript": sum(row.status == "Missing in transcript" for row in rows),
        "extra_in_transcript": sum(row.status == "Missing in reference" for row in rows),
        "changed": sum(row.status in {"Changed", "Minor edit"} for row in rows),
        "average_timing_delta": round(sum(timing_deltas) / len(timing_deltas), 3) if timing_deltas else 0.0,
    }
    return ComparisonResult(transcript_name, reference_name, rows, metrics)


def compare_transcript(transcript: Transcript, reference: list[Segment], reference_name: str = "Reference") -> ComparisonResult:
    result = compare_segments(transcript.segments, reference, transcript.title, reference_name)
    result.transcript_id = transcript.id
    result.transcript_revision = transcript.revision
    return result


def load_excel_segments(path: str | Path) -> list[Segment]:
    """Load Start/End/Text and optional Character name columns, including common aliases."""
    source = Path(path)
    workbook = load_workbook(source, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=False)
            header_map: dict[str, int] = {}
            header_found = False
            first_rows = []
            for row_index, row in enumerate(rows, start=1):
                first_rows.append(row)
                values = [str(cell.value).strip().casefold() if cell.value is not None else "" for cell in row]
                aliases = {
                    "start": {"start", "start time", "start_time", "in", "from", "timecode"},
                    "end": {"end", "end time", "end_time", "out", "to"},
                    "text": {"text", "transcript", "subtitle", "caption", "dialogue", "line"},
                    "speaker": {"character name", "character_name", "character", "speaker", "speaker name", "actor"},
                }
                candidate: dict[str, int] = {}
                for field_name, names in aliases.items():
                    for column, value in enumerate(values):
                        if value in names:
                            candidate[field_name] = column
                if "start" in candidate and "text" in candidate:
                    header_map = candidate
                    header_found = True
                    data_start = row_index + 1
                    break
                if row_index >= 15:
                    break
            if not header_found:
                continue
            segments: list[Segment] = []
            for row in sheet.iter_rows(min_row=data_start, values_only=True):
                start_value = row[header_map["start"]] if header_map["start"] < len(row) else None
                text_value = row[header_map["text"]] if header_map["text"] < len(row) else None
                if start_value is None and text_value is None:
                    continue
                if text_value is None or not str(text_value).strip():
                    continue
                start = parse_timecode(start_value)
                end_value = row[header_map["end"]] if "end" in header_map and header_map["end"] < len(row) else start_value
                end = parse_timecode(end_value)
                speaker_value = row[header_map["speaker"]] if "speaker" in header_map and header_map["speaker"] < len(row) else ""
                segments.append(Segment(
                    len(segments) + 1, start, max(start, end), str(text_value).strip(),
                    speaker=str(speaker_value or "").strip(),
                ))
            if segments:
                return segments
        raise ValueError("No cues found. The workbook needs Start and Text columns; End is recommended.")
    finally:
        workbook.close()
