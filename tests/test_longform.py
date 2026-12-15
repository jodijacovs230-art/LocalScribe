from pathlib import Path

import pytest

from localscribe.longform import (
    build_chunks, checkpoint_segments, job_fingerprint_options, load_checkpoint, make_job_id, save_checkpoint,
)
from localscribe.models import Segment
from localscribe.worker import deduplicate_boundary_segments


def test_chunks_cover_exact_full_duration_without_gaps():
    chunks = build_chunks(1212.345, chunk_seconds=600, overlap=1)
    assert len(chunks) == 3
    assert chunks[0].start == 0
    assert chunks[-1].end == 1212.345
    assert all(chunks[index].end == chunks[index + 1].start for index in range(2))
    assert chunks[1].extract_start == 599
    assert chunks[1].extract_end == 1201
    assert chunks[-1].extract_end == 1212.345


def test_very_long_media_has_no_chunk_or_duration_cap():
    chunks = build_chunks(100 * 3600)
    assert len(chunks) == 600
    assert chunks[-1].end == 360000


def test_unknown_duration_uses_end_of_file_mode():
    chunks = build_chunks(0)
    assert len(chunks) == 1
    assert chunks[0].end == 0


def test_job_identity_tracks_source_and_whisper_options(tmp_path):
    source = tmp_path / "movie.mp4"
    source.write_bytes(b"media")
    options = {"beam_size": 5, "speaker_detection": True, "speaker_profile": "balanced"}
    first = make_job_id(source, "small", "auto", "transcribe", "Names", options)
    assert first == make_job_id(source, "small", "auto", "transcribe", "Names", options)
    assert first != make_job_id(source, "small", "auto", "transcribe", "Names", {**options, "beam_size": 7})
    assert first != make_job_id(source, "small", "auto", "transcribe", "Names", {**options, "speaker_profile": "cautious"})
    assert first != make_job_id(source, "medium", "auto", "transcribe", "Names", options)
    assert first != make_job_id(source, "small", "auto", "translate", "Names", options)
    source.write_bytes(b"changed media")
    assert first != make_job_id(source, "small", "auto", "transcribe", "Names", options)
    fingerprint = job_fingerprint_options({**options, "ignored_later_option": 123})
    assert fingerprint == options


def test_checkpoint_roundtrip(tmp_path):
    path = tmp_path / "checkpoints" / "job.json"
    chunks = build_chunks(1200)
    segments = [Segment(1, 0, 1.5, "Saved cue", speaker="Speaker 1", speaker_confidence=0.8)]
    speaker_state = {"centroids": [[1.0, 0.0]], "counts": [2]}
    save_checkpoint(path, "job", 1200, chunks, 1, segments, "en", speaker_state=speaker_state)
    loaded = load_checkpoint(path, "job")
    assert loaded["next_chunk"] == 1
    assert loaded["total_chunks"] == 2
    assert checkpoint_segments(loaded)[0].text == "Saved cue"
    assert checkpoint_segments(loaded)[0].speaker == "Speaker 1"
    assert loaded["speaker_state"] == speaker_state
    with pytest.raises(ValueError):
        load_checkpoint(path, "different")


def test_only_overlap_duplicates_are_removed():
    segments = [
        Segment(1, 599.8, 601.0, "Boundary words"),
        Segment(2, 600.1, 601.1, "Boundary words"),
        Segment(3, 605.0, 606.0, "Boundary words"),
    ]
    result = deduplicate_boundary_segments(segments)
    assert len(result) == 2
    assert result[0].end == 601.1
    assert [segment.id for segment in result] == [1, 2]


def test_longer_boundary_transcript_replaces_partial_duplicate():
    segments = [
        Segment(1, 0, 2.8, "Hello, my name is Bibi"),
        Segment(2, 1.0, 5.0, "Hello, my name is Bibi. I'm the mascot for Bionic"),
    ]
    result = deduplicate_boundary_segments(segments)
    assert len(result) == 1
    assert result[0].text.endswith("Bionic")
    assert result[0].start == 0
    assert result[0].end == 5


def test_boundary_merge_never_guesses_between_conflicting_speakers():
    segments = [
        Segment(1, 599.8, 601.0, "Same boundary cue", speaker="Speaker 1"),
        Segment(2, 600.1, 601.1, "Same boundary cue", speaker="Speaker 2"),
    ]
    result = deduplicate_boundary_segments(segments)
    assert len(result) == 1
    assert result[0].speaker == ""
    assert result[0].speaker_confidence is None
