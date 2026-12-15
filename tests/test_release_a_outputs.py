"""Release A regressions: split-invariant WER, revision-stamped comparisons, safe Excel text."""
import random
import time
from pathlib import Path

import pytest
from openpyxl import load_workbook

from localscribe.comparison import (
    ComparisonResult, compare_segments, compare_transcript, word_edit_distance, word_error_rate,
)
from localscribe.exporters import (
    EXCEL_CELL_LIMIT, OVERLONG_MARKER, REPLACEMENT_CHARACTER, ExportIssues, WorkbookLockedError,
    export_comparison_xlsx, export_transcript_xlsx,
)
from localscribe.models import Segment, Transcript


def reference_distance(a: list[str], b: list[str]) -> int:
    """Plain dynamic-programming Levenshtein distance used as the oracle."""
    previous = list(range(len(b) + 1))
    for i, word_a in enumerate(a, start=1):
        current = [i]
        for j, word_b in enumerate(b, start=1):
            current.append(min(current[-1] + 1, previous[j] + 1, previous[j - 1] + (word_a != word_b)))
        previous = current
    return previous[-1]


# ----------------------------------------------------------------- P1-02 WER
def test_wer_is_independent_of_cue_boundaries():
    generated = [Segment(1, 0, 1, "hello"), Segment(2, 1, 2, "world")]
    reference = [Segment(1, 0, 2, "hello world")]
    result = compare_segments(generated, reference)
    assert result.metrics["wer"] == 0.0
    assert result.metrics["word_errors"] == 0
    assert result.metrics["reference_words"] == 2


def test_wer_counts_substitution_insertion_and_deletion():
    reference = [Segment(1, 0, 3, "the quick brown fox")]
    assert word_error_rate([Segment(1, 0, 3, "the quick red fox")], reference)[:2] == (25.0, 1)
    assert word_error_rate([Segment(1, 0, 3, "the very quick brown fox")], reference)[:2] == (25.0, 1)
    assert word_error_rate([Segment(1, 0, 3, "the brown fox")], reference)[:2] == (25.0, 1)
    assert word_error_rate([Segment(1, 0, 3, "")], reference)[:2] == (100.0, 4)


def test_wer_empty_reference_behavior_is_defined():
    assert word_error_rate([], []) == (0.0, 0, 0)
    assert word_error_rate([Segment(1, 0, 1, "extra words")], []) == (100.0, 2, 0)


@pytest.mark.parametrize("seed", range(40))
def test_bit_parallel_distance_matches_dynamic_programming(seed):
    rng = random.Random(seed)
    vocabulary = ["a", "b", "c", "d", "e", "the", "and"]
    a = [rng.choice(vocabulary) for _ in range(rng.randint(0, 150))]
    b = [rng.choice(vocabulary) for _ in range(rng.randint(0, 150))]  # crosses 64-bit word boundaries
    assert word_edit_distance(a, b) == reference_distance(a, b)


def test_episode_length_wer_is_bounded():
    rng = random.Random(7)
    vocabulary = [f"w{index}" for index in range(3000)]
    reference_words = [rng.choice(vocabulary) for _ in range(25_000)]
    hypothesis_words = [word if rng.random() > 0.1 else rng.choice(vocabulary) for word in reference_words]
    started = time.perf_counter()
    distance = word_edit_distance(hypothesis_words, reference_words)
    assert time.perf_counter() - started < 20
    assert 0 < distance <= len(reference_words)


def test_comparison_records_transcript_revision():
    transcript = Transcript(title="T", segments=[Segment(1, 0, 1, "hello")])
    result = compare_transcript(transcript, [Segment(1, 0, 1, "hello")])
    assert result.transcript_id == transcript.id
    assert result.is_current_for(transcript)
    transcript.revision += 1
    assert not result.is_current_for(transcript)


def test_legacy_comparison_is_unverified(tmp_path):
    path = tmp_path / "legacy.json"
    path.write_text('{"transcript_name": "T", "reference_name": "R", "rows": []}', encoding="utf-8")
    legacy = ComparisonResult.load(path)
    assert legacy.transcript_revision is None
    assert not legacy.is_current_for(Transcript(title="T", segments=[]))


def test_revision_and_cue_uid_round_trip(tmp_path):
    transcript = Transcript(title="T", segments=[Segment(1, 0, 1, "hello")], revision=3)
    uid = transcript.segments[0].uid
    loaded = Transcript.load(transcript.save(tmp_path / "t.json"))
    assert loaded.revision == 3
    assert loaded.segments[0].uid == uid


# ------------------------------------------------------- P1-03 Excel export
def hostile_transcript() -> Transcript:
    return Transcript(title="=HYPERLINK(\"http://x\")", segments=[
        Segment(1, 0, 1, "=SUM(A1:A9)", speaker="+Speaker"),
        Segment(2, 1, 2, "vertical\x0btab and bell\x07"),
        Segment(3, 2, 3, "x" * 40_000),
    ])


def test_transcript_workbook_keeps_formula_like_text_literal_and_flags_losses(tmp_path):
    issues = ExportIssues()
    path = export_transcript_xlsx(hostile_transcript(), tmp_path / "t.xlsx", issues)
    workbook = load_workbook(path)
    sheet = workbook["Transcript"]
    assert sheet["E2"].value == "=SUM(A1:A9)" and sheet["E2"].data_type == "s"
    assert sheet["D2"].value == "+Speaker" and sheet["D2"].data_type == "s"
    assert sheet["E3"].value == f"vertical{REPLACEMENT_CHARACTER}tab and bell{REPLACEMENT_CHARACTER}"
    long_cell = sheet["E4"].value
    assert len(long_cell) == EXCEL_CELL_LIMIT and long_cell.endswith(OVERLONG_MARKER)
    assert workbook["Details"]["B2"].data_type == "s"
    workbook.close()
    assert issues.control_character_cells == 1
    assert issues.truncated_cells == 1
    assert len(issues.messages()) == 2


def test_comparison_workbook_keeps_formula_like_text_literal(tmp_path):
    transcript = hostile_transcript()
    comparison = compare_transcript(transcript, transcript.segments, "=ref.xlsx")
    issues = ExportIssues()
    path = export_comparison_xlsx(comparison, tmp_path / "c.xlsx", issues)
    workbook = load_workbook(path)
    assert workbook["Summary"]["B3"].value == "=ref.xlsx"
    assert workbook["Summary"]["B3"].data_type == "s"
    assert workbook["Comparison"]["H2"].value == "=SUM(A1:A9)"
    assert workbook["Comparison"]["H2"].data_type == "s"
    workbook.close()
    assert issues  # control characters and overlong text reported, not silently changed


# ------------------------------------------------- P1-04 model provenance
def fake_model_files(monkeypatch):
    import hashlib
    from localscribe import speakers
    contents = {remote: f"content of {remote}".encode() for remote, _ in speakers.SPEAKER_MODEL_FILES.values()}
    manifest = {local: (remote, hashlib.sha256(contents[remote]).hexdigest())
                for local, (remote, _) in speakers.SPEAKER_MODEL_FILES.items()}
    monkeypatch.setattr(speakers, "SPEAKER_MODEL_FILES", manifest)
    return speakers, contents


def test_verified_speaker_files_are_used_offline(tmp_path, monkeypatch):
    speakers, contents = fake_model_files(monkeypatch)
    downloads = []

    def download(remote, staging):
        downloads.append(remote)
        (staging / remote).write_bytes(contents[remote])
        return staging / remote

    speakers.ensure_verified_speaker_model(tmp_path, download)
    assert sorted(downloads) == sorted(contents)
    assert (tmp_path / "label_encoder.ckpt").read_bytes() == contents["label_encoder.txt"]
    assert (tmp_path / "custom.py").read_bytes() == b""
    downloads.clear()
    speakers.ensure_verified_speaker_model(tmp_path, download)
    assert downloads == []  # verified local copies need no network


def test_tampered_speaker_file_is_replaced_and_bad_download_rejected(tmp_path, monkeypatch):
    speakers, contents = fake_model_files(monkeypatch)
    good = lambda remote, staging: (staging / remote).write_bytes(contents[remote]) and staging / remote
    speakers.ensure_verified_speaker_model(tmp_path, good)
    (tmp_path / "hyperparams.yaml").write_text("!!python/object/apply:os.system ['calc']")
    speakers.ensure_verified_speaker_model(tmp_path, good)
    assert (tmp_path / "hyperparams.yaml").read_bytes() == contents["hyperparams.yaml"]

    (tmp_path / "classifier.ckpt").write_bytes(b"tampered")
    evil = lambda remote, staging: (staging / remote).write_bytes(b"malicious") and staging / remote
    with pytest.raises(speakers.SpeakerModelIntegrityError):
        speakers.ensure_verified_speaker_model(tmp_path, evil)
    assert (tmp_path / "classifier.ckpt").read_bytes() == b"tampered"  # nothing unverified was installed


def test_locked_workbook_raises_actionable_error_and_cleans_up(tmp_path, monkeypatch):
    def locked(self, target):
        raise PermissionError(13, "The process cannot access the file")

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(WorkbookLockedError, match="open in Excel"):
        export_transcript_xlsx(hostile_transcript(), tmp_path / "t.xlsx")
    assert not list(tmp_path.glob("*.tmp.xlsx"))
