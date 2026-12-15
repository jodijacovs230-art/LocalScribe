import json
from pathlib import Path

from openpyxl import Workbook
import pytest

from localscribe.comparison import ComparisonResult, compare_segments, load_excel_segments, normalize_text
from localscribe.models import Segment


def cue(index, start, text):
    return Segment(index, start, start + 2, text)


def test_identical_transcript_is_perfect():
    generated = [cue(1, 0, "Hello, world!"), cue(2, 3, "Second cue")]
    reference = [cue(1, 0, "hello world"), cue(2, 3, "Second cue")]
    result = compare_segments(generated, reference)
    assert result.metrics["similarity"] == 100
    assert result.metrics["wer"] == 0
    assert result.metrics["matched"] == 2
    assert all(row.status == "Exact" for row in result.rows)


def test_timing_text_and_missing_cues_are_reported():
    generated = [cue(1, 0.25, "Hello world"), cue(2, 5, "A slightly changed line"), cue(3, 12, "Extra generated cue")]
    reference = [cue(1, 0, "Hello world"), cue(2, 5, "A slightly different line"), cue(3, 20, "Reference only")]
    result = compare_segments(generated, reference)
    statuses = {row.status for row in result.rows}
    assert "Timing shift" in statuses
    assert "Minor edit" in statuses or "Changed" in statuses
    assert "Missing in transcript" in statuses
    assert "Missing in reference" in statuses
    assert result.metrics["wer"] > 0


def test_large_workbook_uses_banded_alignment_without_losing_matches():
    generated = [cue(index + 1, index * 3.0, f"Cue number {index + 1} with identical text") for index in range(500)]
    reference = [cue(segment.id, segment.start, segment.text) for segment in generated]
    result = compare_segments(generated, reference)
    assert result.metrics["matched"] == 500
    assert result.metrics["similarity"] == 100


@pytest.mark.skipif(
    not (Path(__file__).parent.parent / "examples" / "Askin_Gucu_Ep01.xlsx").is_file(),
    reason="Optional private reference workbook is not included in the repository.",
)
def test_attached_askin_workbook_schema():
    path = Path(__file__).parent.parent / "examples" / "Askin_Gucu_Ep01.xlsx"
    segments = load_excel_segments(path)
    assert len(segments) == 2971
    assert segments[0].start == 32.08
    assert segments[0].end == 35.08
    assert segments[0].text.startswith("My dears")
    assert segments[-1].end >= segments[-1].start


def test_normalization_handles_unicode_and_punctuation():
    assert normalize_text("  Merhaba, DÜNYA! ") == "merhaba dünya"


def test_character_names_survive_comparison_and_excel_import(tmp_path):
    generated = [Segment(1, 0, 2, "Hello", speaker="Speaker 1")]
    reference = [Segment(1, 0, 2, "Hello", speaker="Speaker 1")]
    result = compare_segments(generated, reference)
    assert result.rows[0].transcript_speaker == "Speaker 1"
    assert result.rows[0].reference_speaker == "Speaker 1"

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["#", "Start", "End", "Character name", "Text"])
    sheet.append([1, "00:00:00,000", "00:00:02,000", "Speaker 1", "Hello"])
    path = tmp_path / "speakers.xlsx"
    workbook.save(path)
    workbook.close()
    loaded = load_excel_segments(path)
    assert loaded[0].speaker == "Speaker 1"
    assert loaded[0].text == "Hello"


def test_saved_comparison_ignores_fields_from_later_versions(tmp_path):
    path = tmp_path / "comparison.json"
    path.write_text(json.dumps({
        "transcript_name": "Transcript", "reference_name": "Reference",
        "rows": [{
            "status": "Exact", "transcript_id": 1, "reference_id": 1,
            "transcript_text": "Hello", "reference_text": "Hello",
            "transcript_speaker": "Speaker 1", "reference_speaker": "Speaker 1",
            "end_delta": 0.0, "duration_delta": 0.0,
        }],
        "metrics": {},
    }), encoding="utf-8")
    result = ComparisonResult.load(path)
    assert result.rows[0].transcript_speaker == "Speaker 1"
    assert not hasattr(result.rows[0], "end_delta")
