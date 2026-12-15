"""Excel, subtitle, text, and JSON export functions."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable
import json

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from .models import Transcript, format_timecode

if TYPE_CHECKING:
    from .comparison import ComparisonResult

BLUE = "1677FF"
DARK = "172033"
PALE = "EAF2FF"
GRID = Side(style="thin", color="DDE4EE")

# Excel's hard per-cell character limit.
EXCEL_CELL_LIMIT = 32_767
OVERLONG_MARKER = " [… truncated for Excel; the full text is kept in the LocalScribe transcript]"
REPLACEMENT_CHARACTER = "\uFFFD"


@dataclass
class ExportIssues:
    """Content changes forced by the Excel format. The JSON transcript stays authoritative."""

    control_character_cells: int = 0
    truncated_cells: int = 0

    def __bool__(self) -> bool:
        return bool(self.control_character_cells or self.truncated_cells)

    def messages(self) -> list[str]:
        messages = []
        if self.control_character_cells:
            messages.append(
                f"{self.control_character_cells} cell(s) contained control characters Excel cannot store; "
                f"they were replaced with “{REPLACEMENT_CHARACTER}”."
            )
        if self.truncated_cells:
            messages.append(
                f"{self.truncated_cells} cell(s) exceeded Excel's {EXCEL_CELL_LIMIT:,}-character limit and are "
                "visibly marked as truncated."
            )
        return messages


class WorkbookLockedError(OSError):
    """The destination workbook is open or locked by another program."""


def excel_text(value: Any, issues: ExportIssues | None = None) -> str:
    """Make text storable in an XLSX cell without silent loss."""
    text = "" if value is None else str(value)
    text, replaced = ILLEGAL_CHARACTERS_RE.subn(REPLACEMENT_CHARACTER, text)
    if replaced and issues is not None:
        issues.control_character_cells += 1
    if len(text) > EXCEL_CELL_LIMIT:
        text = text[:EXCEL_CELL_LIMIT - len(OVERLONG_MARKER)] + OVERLONG_MARKER
        if issues is not None:
            issues.truncated_cells += 1
    return text


def _append_row(sheet, values: Iterable[Any], issues: ExportIssues | None) -> None:
    """Append a row; every string is stored as a literal text cell, never a formula."""
    row = sheet.max_row + 1 if sheet.max_row > 1 or sheet.cell(1, 1).value is not None else 1
    for column, value in enumerate(values, start=1):
        cell = sheet.cell(row=row, column=column)
        if isinstance(value, str):
            text = excel_text(value, issues)
            if text:
                cell.value = text
                # openpyxl treats a leading "=" as a formula; force a string cell.
                cell.data_type = "s"
        elif value is not None:
            cell.value = value


def _atomic_workbook_save(workbook: Workbook, path: str | Path) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.stem + ".tmp.xlsx")
    try:
        workbook.save(temporary)
        temporary.replace(destination)
    except PermissionError as error:
        temporary.unlink(missing_ok=True)
        raise WorkbookLockedError(
            f"Could not write “{destination.name}”. It may be open in Excel or another program. "
            "Close it and try again; your transcript itself is saved."
        ) from error
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return destination


def export_transcript_xlsx(transcript: Transcript, path: str | Path, issues: ExportIssues | None = None) -> Path:
    issues = issues if issues is not None else ExportIssues()
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Transcript"
    _append_row(sheet, ["#", "Start", "End", "Character name", "Text"], issues)
    for index, segment in enumerate(transcript.segments, start=1):
        _append_row(sheet, [
            index, format_timecode(segment.start), format_timecode(segment.end),
            segment.speaker or "", segment.text,
        ], issues)
    _style_cue_sheet(sheet, len(transcript.segments))

    details = workbook.create_sheet("Details")
    _append_row(details, ["Property", "Value"], issues)
    speaker_count = len({segment.speaker for segment in transcript.segments if segment.speaker})
    details_rows = [
        ("Title", transcript.title), ("Created", transcript.display_date),
        ("Source", transcript.source_path), ("Language", transcript.language or "Auto"),
        ("Whisper model", transcript.model), ("Segments", len(transcript.segments)),
        ("Processing", "Local · Whisper + FFmpeg"),
        ("Detected speakers", speaker_count),
        ("Speaker engine", transcript.speaker_engine or "Off · Character name cells are blank"),
        ("Speaker policy", "Order of appearance · maximum 20 · uncertain cues left blank"),
    ]
    for row in details_rows:
        _append_row(details, list(row), issues)
    _style_header(details, 1, 2)
    details.column_dimensions["A"].width = 24
    details.column_dimensions["B"].width = 85
    details.freeze_panes = "A2"
    for row in range(2, details.max_row + 1):
        details.cell(row, 2).alignment = Alignment(wrap_text=True, vertical="top")
        details.row_dimensions[row].height = 30
    details.page_setup.fitToWidth = 1
    details.page_setup.fitToHeight = 1
    details.sheet_properties.pageSetUpPr.fitToPage = True
    details.print_area = f"A1:B{details.max_row}"
    return _atomic_workbook_save(workbook, path)


def _style_header(sheet, row: int, columns: int) -> None:
    for cell in sheet[row][:columns]:
        cell.fill = PatternFill("solid", fgColor=BLUE)
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(vertical="center")
    sheet.row_dimensions[row].height = 24


def _style_cue_sheet(sheet, row_count: int) -> None:
    _style_header(sheet, 1, 5)
    widths = {"A": 8, "B": 18, "C": 18, "D": 22, "E": 100}
    for column, width in widths.items():
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:E{max(1, row_count + 1)}"
    sheet.sheet_view.showGridLines = False
    for row in range(2, row_count + 2):
        if row % 2 == 0:
            for cell in sheet[row]:
                cell.fill = PatternFill("solid", fgColor="F5F8FC")
        sheet.cell(row, 1).alignment = Alignment(horizontal="center", vertical="top")
        for column in (2, 3):
            sheet.cell(row, column).alignment = Alignment(horizontal="center", vertical="top")
        sheet.cell(row, 4).alignment = Alignment(vertical="top")
        sheet.cell(row, 5).alignment = Alignment(wrap_text=True, vertical="top")
        sheet.row_dimensions[row].height = 32
    if row_count:
        table = Table(displayName="TranscriptCues", ref=f"A1:E{row_count + 1}")
        table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True, showFirstColumn=False, showLastColumn=False)
        sheet.add_table(table)
    sheet.print_title_rows = "1:1"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.sheet_properties.pageSetUpPr.fitToPage = True


def export_srt(transcript: Transcript, path: str | Path, vtt: bool = False) -> Path:
    lines: list[str] = ["WEBVTT", ""] if vtt else []
    decimal = "." if vtt else ","
    for index, segment in enumerate(transcript.segments, start=1):
        if not vtt:
            lines.append(str(index))
        text = f"{segment.speaker}: {segment.text}" if segment.speaker else segment.text
        lines.extend([
            f"{format_timecode(segment.start, decimal)} --> {format_timecode(segment.end, decimal)}",
            text,
            "",
        ])
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n".join(lines), encoding="utf-8-sig" if not vtt else "utf-8")
    return destination


def export_txt(transcript: Transcript, path: str | Path, timestamps: bool = True) -> Path:
    lines = []
    for segment in transcript.segments:
        prefix = f"[{format_timecode(segment.start, '.')}] " if timestamps else ""
        speaker = f"{segment.speaker}: " if segment.speaker else ""
        lines.append(f"{prefix}{speaker}{segment.text}")
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("\n\n".join(lines), encoding="utf-8-sig")
    return destination


def export_comparison_xlsx(comparison: "ComparisonResult", path: str | Path, issues: ExportIssues | None = None) -> Path:
    issues = issues if issues is not None else ExportIssues()
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Summary"
    summary_rows = [
        ["LocalScribe comparison report", ""],
        ["Transcript", comparison.transcript_name],
        ["Reference", comparison.reference_name],
        ["Created", comparison.created_at],
        ["Cue text match", comparison.metrics["similarity"] / 100],
        ["Word error rate", comparison.metrics["wer"] / 100],
        ["Matched cues", comparison.metrics["matched"]],
        ["Missing in transcript", comparison.metrics["missing_in_transcript"]],
        ["Extra in transcript", comparison.metrics["extra_in_transcript"]],
        ["Average timing delta (s)", comparison.metrics["average_timing_delta"]],
        ["Word error rate basis", "All words in time order, independent of cue boundaries"],
    ]
    for values in summary_rows:
        _append_row(summary, values, issues)
    summary["A1"].font = Font(size=16, bold=True, color="FFFFFF")
    summary.merge_cells("A1:B1")
    for cell in summary[1]:
        cell.fill = PatternFill("solid", fgColor=BLUE)
    for row in range(2, len(summary_rows) + 1):
        summary.cell(row, 1).font = Font(bold=True, color=DARK)
        if row in (5, 6):
            summary.cell(row, 2).number_format = "0.0%"
        summary.cell(row, 1).fill = PatternFill("solid", fgColor=PALE)
    summary.column_dimensions["A"].width = 30
    summary.column_dimensions["B"].width = 65
    summary.page_setup.fitToWidth = 1
    summary.page_setup.fitToHeight = 1
    summary.sheet_properties.pageSetUpPr.fitToPage = True
    summary.print_area = f"A1:B{len(summary_rows)}"

    sheet = workbook.create_sheet("Comparison")
    headers = [
        "Status", "Cue text match", "Timing Δ (s)", "Transcript #", "Transcript start", "Transcript end",
        "Transcript character", "Transcript text", "Reference #", "Reference start", "Reference end",
        "Reference character", "Reference text",
    ]
    _append_row(sheet, headers, issues)
    for row in comparison.rows:
        _append_row(sheet, [
            row.status, row.similarity / 100 if row.similarity else 0,
            row.timing_delta if row.timing_delta is not None else "",
            row.transcript_id or "", format_timecode(row.transcript_start) if row.transcript_start is not None else "",
            format_timecode(row.transcript_end) if row.transcript_end is not None else "",
            row.transcript_speaker, row.transcript_text,
            row.reference_id or "", format_timecode(row.reference_start) if row.reference_start is not None else "",
            format_timecode(row.reference_end) if row.reference_end is not None else "",
            row.reference_speaker, row.reference_text,
        ], issues)
    _style_header(sheet, 1, len(headers))
    sheet.freeze_panes = "D2"
    sheet.auto_filter.ref = f"A1:M{sheet.max_row}"
    sheet.sheet_view.showGridLines = False
    widths = [22, 13, 14, 13, 19, 19, 20, 60, 12, 18, 18, 20, 60]
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    status_colors = {"Exact": "DDF5E5", "Timing shift": "E4F0FF", "Minor edit": "FFF2CC", "Changed": "FCE4D6", "Missing in transcript": "F8D7DA", "Missing in reference": "F8D7DA"}
    sheet.print_title_rows = "1:1"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    for row_index, result in enumerate(comparison.rows, start=2):
        sheet.cell(row_index, 1).fill = PatternFill("solid", fgColor=status_colors.get(result.status, "FFFFFF"))
        sheet.cell(row_index, 2).number_format = "0.0%"
        sheet.cell(row_index, 3).number_format = "+0.000;-0.000;0.000"
        for column in (8, 13):
            sheet.cell(row_index, column).alignment = Alignment(wrap_text=True, vertical="top")
        sheet.row_dimensions[row_index].height = 36
    return _atomic_workbook_save(workbook, path)
