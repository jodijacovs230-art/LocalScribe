import json

from openpyxl import load_workbook

from localscribe.comparison import compare_transcript
from localscribe.exporters import export_comparison_xlsx, export_srt, export_transcript_xlsx, export_txt
from localscribe.models import Segment, Transcript


def sample_transcript():
    return Transcript(
        title="Sample", language="en", model="tiny", duration=4.2,
        speaker_engine="SpeechBrain ECAPA-TDNN · local",
        segments=[
            Segment(1, 0, 1.2, "Hello world", speaker="Speaker 1"),
            Segment(2, 2.0, 4.2, "Second cue"),
        ],
    )


def test_excel_export_matches_reference_columns(tmp_path):
    transcript = sample_transcript()
    path = tmp_path / "sample.xlsx"
    export_transcript_xlsx(transcript, path)
    workbook = load_workbook(path, data_only=True)
    sheet = workbook["Transcript"]
    assert [cell.value for cell in sheet[1]] == ["#", "Start", "End", "Character name", "Text"]
    assert list(next(sheet.iter_rows(min_row=2, max_row=2, values_only=True))) == [
        1, "00:00:00,000", "00:00:01,200", "Speaker 1", "Hello world",
    ]
    assert sheet.cell(3, 4).value is None
    assert sheet.cell(3, 5).value == "Second cue"
    assert sheet.max_row == 3
    assert sheet.freeze_panes == "A2"
    assert sheet.tables["TranscriptCues"].ref == "A1:E3"
    assert workbook["Details"]["B8"].value == "Local · Whisper + FFmpeg"
    assert workbook["Details"]["B9"].value == 1
    assert workbook["Details"]["B10"].value == "SpeechBrain ECAPA-TDNN · local"
    workbook.close()


def test_subtitle_and_text_exports(tmp_path):
    transcript = sample_transcript()
    srt = export_srt(transcript, tmp_path / "sample.srt")
    content = srt.read_text(encoding="utf-8-sig")
    assert "00:00:00,000 --> 00:00:01,200" in content
    assert "1\n00:00" in content
    vtt = export_srt(transcript, tmp_path / "sample.vtt", vtt=True)
    assert vtt.read_text(encoding="utf-8").startswith("WEBVTT")
    txt = export_txt(transcript, tmp_path / "sample.txt")
    assert "[00:00:00.000] Speaker 1: Hello world" in txt.read_text(encoding="utf-8-sig")


def test_comparison_report_contains_summary_and_detail(tmp_path):
    transcript = sample_transcript()
    result = compare_transcript(transcript, transcript.segments, "reference.xlsx")
    path = export_comparison_xlsx(result, tmp_path / "comparison.xlsx")
    workbook = load_workbook(path, data_only=True)
    assert workbook.sheetnames == ["Summary", "Comparison"]
    assert workbook["Summary"]["B5"].value == 1
    assert workbook["Comparison"].max_row == 3
    assert workbook["Comparison"]["A2"].value == "Exact"
    assert workbook["Comparison"]["G2"].value == "Speaker 1"
    assert workbook["Comparison"]["H2"].value == "Hello world"
    assert workbook["Comparison"]["L2"].value == "Speaker 1"
    assert workbook["Comparison"]["M2"].value == "Hello world"
    assert workbook["Comparison"].auto_filter.ref == "A1:M3"
    workbook.close()
