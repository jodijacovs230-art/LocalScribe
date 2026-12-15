import json

from localscribe.models import Segment, Transcript, format_timecode, parse_timecode


def test_timecode_format_and_parse():
    assert format_timecode(3661.234) == "01:01:01,234"
    assert format_timecode(59.9996) == "00:01:00,000"
    assert parse_timecode("01:01:01,234") == 3661.234
    assert parse_timecode("01:02.5") == 62.5
    assert parse_timecode(12.5) == 12.5


def test_transcript_roundtrip_and_raw_whisper_import(tmp_path):
    transcript = Transcript(
        title="Interview", language="en", model="tiny", speaker_engine="SpeechBrain ECAPA-TDNN · local",
        segments=[Segment(1, 0, 1.25, " Hello ", speaker="Speaker 1", speaker_confidence=0.82)],
    )
    path = tmp_path / "transcript.json"
    transcript.save(path)
    loaded = Transcript.load(path)
    assert loaded.title == "Interview"
    assert loaded.text == "Hello"
    assert loaded.segments[0].end == 1.25
    assert loaded.segments[0].speaker == "Speaker 1"
    assert loaded.segments[0].speaker_confidence == 0.82
    assert loaded.speaker_engine == "SpeechBrain ECAPA-TDNN · local"

    raw = tmp_path / "raw.json"
    raw.write_text(json.dumps({"text": "Raw", "segments": [{"id": 0, "start": 2, "end": 3, "text": " Raw "}], "language": "en"}), encoding="utf-8")
    imported = Transcript.load(raw)
    assert imported.title == "raw"
    assert imported.language == "en"
    assert imported.duration == 3
