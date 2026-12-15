"""Application pages, kept separate from process and persistence controllers."""
from __future__ import annotations

from pathlib import Path
import importlib.util
import os
import shutil

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QProgressBar, QPushButton, QRadioButton, QScrollArea, QSlider, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .comparison import ComparisonResult
from .models import Segment, Transcript, format_timecode, parse_timecode
from .settings import AppSettings, MODEL_INFO, memory_status
from .widgets import DropZone, card, metric_card, page_title

LANGUAGES = [
    ("Auto detect", "auto"), ("English", "en"), ("Turkish", "tr"), ("Afrikaans", "af"),
    ("Arabic", "ar"), ("Dutch", "nl"), ("French", "fr"), ("German", "de"),
    ("Hindi", "hi"), ("Italian", "it"), ("Japanese", "ja"), ("Korean", "ko"),
    ("Polish", "pl"), ("Portuguese", "pt"), ("Russian", "ru"), ("Spanish", "es"),
    ("Ukrainian", "uk"), ("Chinese", "zh"),
]


def labeled_control(label: str, control: QWidget) -> QWidget:
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(7)
    caption = QLabel(label)
    caption.setObjectName("Muted")
    layout.addWidget(caption)
    layout.addWidget(control)
    return wrapper


def wrapped_row_height(table: QTableWidget, values: list[tuple[int, str]], minimum: int = 52) -> int:
    height = minimum
    for column, text in values:
        width = max(120, table.columnWidth(column) - 20)
        bounds = table.fontMetrics().boundingRect(QRect(0, 0, width, 2000), Qt.TextFlag.TextWordWrap, text)
        height = max(height, bounds.height() + 22)
    return height


def read_only_item(text: str = "") -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


class ScrollPage(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("Page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.content = QWidget()
        self.content.setObjectName("ScrollContents")
        self.layout = QVBoxLayout(self.content)
        self.layout.setContentsMargins(28, 26, 28, 28)
        self.layout.setSpacing(18)
        scroll.setWidget(self.content)
        outer.addWidget(scroll)


class HomePage(ScrollPage):
    transcribe_requested = Signal(dict)
    cancel_requested = Signal()
    recent_requested = Signal(str)

    def __init__(self, settings: AppSettings):
        super().__init__()
        self.layout.addWidget(page_title(
            "New transcription",
            "Transcribe video or audio privately on this computer, then review and compare every cue.",
        ))
        source_card, source_layout = card()
        source_header = QHBoxLayout()
        source_title = QLabel("Source files")
        source_title.setObjectName("CardTitle")
        source_header.addWidget(source_title)
        source_header.addStretch()
        local_pill = QLabel("●  100% LOCAL")
        local_pill.setObjectName("Pill")
        source_header.addWidget(local_pill)
        source_layout.addLayout(source_header)
        zones = QHBoxLayout()
        zones.setSpacing(14)
        media_column = QVBoxLayout()
        media_label = QLabel("Video or audio reference  *")
        media_label.setStyleSheet("font-weight: 600;")
        media_column.addWidget(media_label)
        self.media_zone = DropZone("media")
        media_column.addWidget(self.media_zone)
        reference_column = QVBoxLayout()
        reference_label = QLabel("Excel reference  ·  optional comparison")
        reference_label.setStyleSheet("font-weight: 600;")
        reference_column.addWidget(reference_label)
        self.reference_zone = DropZone("excel")
        reference_column.addWidget(self.reference_zone)
        zones.addLayout(media_column, 1)
        zones.addLayout(reference_column, 1)
        source_layout.addLayout(zones)
        full_length = QLabel("✓  FULL-DURATION PROCESSING  ·  No file-size limit  ·  Resumable 10-minute chunks")
        full_length.setObjectName("BluePill")
        source_layout.addWidget(full_length, 0, Qt.AlignmentFlag.AlignLeft)
        self.layout.addWidget(source_card)

        options_card, options_layout = card()
        options_header = QHBoxLayout()
        options_title = QLabel("Transcription options")
        options_title.setObjectName("CardTitle")
        options_header.addWidget(options_title)
        options_header.addStretch()
        self.reset_button = QPushButton("↺  Reset to defaults")
        self.reset_button.setToolTip("Restore every transcription, accuracy, and speaker parameter. Selected files stay in place.")
        self.reset_button.clicked.connect(self.reset_parameters)
        options_header.addWidget(self.reset_button)
        options_layout.addLayout(options_header)
        options_row = QHBoxLayout()
        options_row.setSpacing(14)
        self.model_combo = QComboBox()
        for name, info in MODEL_INFO.items():
            self.model_combo.addItem(info["label"], name)
        self.language_combo = QComboBox()
        for label, code in LANGUAGES:
            self.language_combo.addItem(label, code)
        self.vocabulary_edit = QLineEdit()
        self.vocabulary_edit.setPlaceholderText("e.g. Kusanagi, Mamuro, Section 9")
        options_row.addWidget(labeled_control("Whisper model", self.model_combo), 1)
        options_row.addWidget(labeled_control("Spoken language", self.language_combo), 1)
        options_row.addWidget(labeled_control("Names & custom vocabulary", self.vocabulary_edit), 2)
        options_layout.addLayout(options_row)
        self.translate_check = QCheckBox("Translate the speech to English instead of preserving the source language")
        options_layout.addWidget(self.translate_check)
        self.layout.addWidget(options_card)

        accuracy_card, accuracy_layout = card()
        accuracy_title = QLabel("Accuracy & speaker identification")
        accuracy_title.setObjectName("CardTitle")
        accuracy_layout.addWidget(accuracy_title)
        decoding_row = QHBoxLayout()
        decoding_row.setSpacing(14)
        self.beam_spin = QSpinBox()
        self.beam_spin.setRange(1, 10)
        self.beam_spin.setToolTip("Beam width for the initial zero-temperature pass. Higher can improve accuracy but takes longer.")
        self.best_of_spin = QSpinBox()
        self.best_of_spin.setRange(1, 10)
        self.best_of_spin.setToolTip("Candidates used by nonzero-temperature fallback passes.")
        self.temperature_edit = QLineEdit()
        self.temperature_edit.setPlaceholderText("0.0,0.2,0.4,0.6,0.8,1.0")
        decoding_row.addWidget(labeled_control("Beam size · initial pass", self.beam_spin), 1)
        decoding_row.addWidget(labeled_control("Best of · fallback", self.best_of_spin), 1)
        decoding_row.addWidget(labeled_control("Temperature fallback", self.temperature_edit), 2)
        accuracy_layout.addLayout(decoding_row)

        threshold_row = QHBoxLayout()
        threshold_row.setSpacing(14)
        self.no_speech_spin = QDoubleSpinBox()
        self.no_speech_spin.setRange(0.0, 1.0)
        self.no_speech_spin.setSingleStep(0.05)
        self.no_speech_spin.setDecimals(2)
        self.logprob_spin = QDoubleSpinBox()
        self.logprob_spin.setRange(-5.0, 0.0)
        self.logprob_spin.setSingleStep(0.1)
        self.logprob_spin.setDecimals(2)
        self.compression_spin = QDoubleSpinBox()
        self.compression_spin.setRange(1.0, 5.0)
        self.compression_spin.setSingleStep(0.1)
        self.compression_spin.setDecimals(2)
        threshold_row.addWidget(labeled_control("No-speech threshold", self.no_speech_spin), 1)
        threshold_row.addWidget(labeled_control("Log-probability threshold", self.logprob_spin), 1)
        threshold_row.addWidget(labeled_control("Compression-ratio threshold", self.compression_spin), 1)
        accuracy_layout.addLayout(threshold_row)

        checks_row = QHBoxLayout()
        self.word_timestamps_check = QCheckBox("Word-level timestamps · more precise cue timing")
        self.context_check = QCheckBox("Condition on previous text · better context, occasionally repeats")
        checks_row.addWidget(self.word_timestamps_check)
        checks_row.addWidget(self.context_check)
        checks_row.addStretch()
        accuracy_layout.addLayout(checks_row)

        self.speaker_check = QCheckBox("Identify speakers locally · Character name column, maximum 20")
        self.speaker_check.toggled.connect(self._update_speaker_controls)
        accuracy_layout.addWidget(self.speaker_check)
        speaker_row = QHBoxLayout()
        speaker_row.setSpacing(14)
        self.speaker_profile_combo = QComboBox()
        self.speaker_profile_combo.addItem("Cautious · more blank cells", "cautious")
        self.speaker_profile_combo.addItem("Balanced · recommended", "balanced")
        self.speaker_profile_combo.addItem("Flexible · fewer blank cells", "flexible")
        self.speaker_min_spin = QDoubleSpinBox()
        self.speaker_min_spin.setRange(0.4, 3.0)
        self.speaker_min_spin.setSingleStep(0.1)
        self.speaker_min_spin.setSuffix(" s")
        self.speaker_batch_spin = QSpinBox()
        self.speaker_batch_spin.setRange(1, 32)
        speaker_row.addWidget(labeled_control("Speaker matching", self.speaker_profile_combo), 2)
        speaker_row.addWidget(labeled_control("Minimum speech per cue", self.speaker_min_spin), 1)
        speaker_row.addWidget(labeled_control("Speaker batch size", self.speaker_batch_spin), 1)
        accuracy_layout.addLayout(speaker_row)
        speaker_note = QLabel("Speaker 1, Speaker 2… follow order of appearance. Short, silent, or uncertain cues stay blank. Whisper recognizes words; the separate local ECAPA-TDNN encoder compares voices.")
        speaker_note.setObjectName("Muted")
        speaker_note.setWordWrap(True)
        accuracy_layout.addWidget(speaker_note)
        self.layout.addWidget(accuracy_card)

        action_row = QHBoxLayout()
        action_row.addStretch()
        action_text = QVBoxLayout()
        action_text.setSpacing(6)
        self.transcribe_button = QPushButton("∞   Transcribe")
        self.transcribe_button.setObjectName("PrimaryButton")
        self.transcribe_button.setMinimumWidth(250)
        self.transcribe_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.transcribe_button.clicked.connect(self._request_transcription)
        action_text.addWidget(self.transcribe_button)
        privacy = QLabel("No uploads or duration cap. Audio stays on this device.")
        privacy.setObjectName("Muted")
        privacy.setAlignment(Qt.AlignmentFlag.AlignCenter)
        action_text.addWidget(privacy)
        action_row.addLayout(action_text)
        action_row.addStretch()
        self.layout.addLayout(action_row)

        self.progress_card, progress_layout = card(soft=True)
        progress_header = QHBoxLayout()
        self.progress_label = QLabel("Preparing transcription…")
        self.progress_label.setStyleSheet("font-weight: 600;")
        progress_header.addWidget(self.progress_label, 1)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setObjectName("DangerButton")
        self.cancel_button.clicked.connect(self.cancel_requested)
        progress_header.addWidget(self.cancel_button)
        progress_layout.addLayout(progress_header)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        progress_layout.addWidget(self.progress_bar)
        self.progress_card.hide()
        self.layout.addWidget(self.progress_card)

        recent_card, recent_layout = card()
        recent_header = QHBoxLayout()
        recent_title = QLabel("Recent files")
        recent_title.setObjectName("CardTitle")
        recent_header.addWidget(recent_title)
        recent_header.addStretch()
        self.open_recent_button = QPushButton("Open selected")
        self.open_recent_button.clicked.connect(self._open_selected)
        recent_header.addWidget(self.open_recent_button)
        recent_layout.addLayout(recent_header)
        self.recent_table = QTableWidget(0, 4)
        self.recent_table.setHorizontalHeaderLabels(["Name", "Created", "Duration", "Model"])
        self.recent_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.recent_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.recent_table.setAlternatingRowColors(True)
        self.recent_table.verticalHeader().hide()
        self.recent_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 4):
            self.recent_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.recent_table.setFixedHeight(176)
        self.recent_table.doubleClicked.connect(self._open_selected)
        recent_layout.addWidget(self.recent_table)
        self.layout.addWidget(recent_card)
        self.layout.addStretch()
        self.set_settings(settings)

    def set_settings(self, settings: AppSettings) -> None:
        index = self.model_combo.findData(settings.model)
        self.model_combo.setCurrentIndex(max(0, index))
        index = self.language_combo.findData(settings.language)
        self.language_combo.setCurrentIndex(max(0, index))
        self.vocabulary_edit.setText(settings.initial_prompt)
        self.beam_spin.setValue(settings.beam_size)
        self.best_of_spin.setValue(settings.best_of)
        self.temperature_edit.setText(settings.temperature_fallback)
        self.word_timestamps_check.setChecked(settings.word_timestamps)
        self.context_check.setChecked(settings.condition_on_previous_text)
        self.no_speech_spin.setValue(settings.no_speech_threshold)
        self.logprob_spin.setValue(settings.logprob_threshold)
        self.compression_spin.setValue(settings.compression_ratio_threshold)
        self.speaker_check.setChecked(settings.speaker_detection)
        self.speaker_profile_combo.setCurrentIndex(max(0, self.speaker_profile_combo.findData(settings.speaker_profile)))
        self.speaker_min_spin.setValue(settings.speaker_min_duration)
        self.speaker_batch_spin.setValue(settings.speaker_batch_size)
        self._update_speaker_controls()

    def reset_parameters(self) -> None:
        """Restore factory transcription values without clearing source files."""
        self.set_settings(AppSettings())
        self.translate_check.setChecked(False)

    def _request_transcription(self) -> None:
        self.transcribe_requested.emit({
            "source_path": self.media_zone.path,
            "reference_path": self.reference_zone.path,
            "model": self.model_combo.currentData(),
            "language": self.language_combo.currentData(),
            "task": "translate" if self.translate_check.isChecked() else "transcribe",
            "initial_prompt": self.vocabulary_edit.text().strip(),
            "beam_size": self.beam_spin.value(),
            "best_of": self.best_of_spin.value(),
            "temperature_fallback": self.temperature_edit.text().strip(),
            "word_timestamps": self.word_timestamps_check.isChecked(),
            "condition_on_previous_text": self.context_check.isChecked(),
            "no_speech_threshold": self.no_speech_spin.value(),
            "logprob_threshold": self.logprob_spin.value(),
            "compression_ratio_threshold": self.compression_spin.value(),
            "speaker_detection": self.speaker_check.isChecked(),
            "speaker_profile": self.speaker_profile_combo.currentData(),
            "speaker_min_duration": self.speaker_min_spin.value(),
            "speaker_batch_size": self.speaker_batch_spin.value(),
        })

    def _update_speaker_controls(self) -> None:
        enabled = self.speaker_check.isChecked()
        for control in (self.speaker_profile_combo, self.speaker_min_spin, self.speaker_batch_spin):
            control.setEnabled(enabled)

    def set_running(self, running: bool) -> None:
        self.transcribe_button.setEnabled(not running)
        self.progress_card.setVisible(running)
        if not running:
            self.progress_bar.setValue(0)

    def set_progress(self, percent: int, message: str) -> None:
        self.progress_bar.setValue(percent)
        self.progress_label.setText(message)

    def set_recent(self, transcripts: list[Transcript]) -> None:
        self.recent_table.setRowCount(len(transcripts[:4]))
        for row, transcript in enumerate(transcripts[:4]):
            values = [transcript.title, transcript.display_date, format_timecode(transcript.duration, ".")[:-4], transcript.model or "Whisper"]
            for column, value in enumerate(values):
                item = read_only_item(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, transcript.json_path)
                    item.setToolTip(transcript.json_path)
                self.recent_table.setItem(row, column, item)
        self.open_recent_button.setEnabled(bool(transcripts))

    def _open_selected(self) -> None:
        row = self.recent_table.currentRow()
        item = self.recent_table.item(row, 0) if row >= 0 else None
        if item:
            self.recent_requested.emit(str(item.data(Qt.ItemDataRole.UserRole)))


class TranscriptPage(ScrollPage):
    back_requested = Signal()
    save_requested = Signal(list)
    export_requested = Signal(str)
    compare_requested = Signal()
    open_media_requested = Signal()
    open_output_requested = Signal()

    def __init__(self):
        super().__init__()
        self.transcript: Transcript | None = None
        self._loading = False
        self._dirty = False
        back_row = QHBoxLayout()
        back = QPushButton("←  Recent files")
        back.setObjectName("LinkButton")
        back.clicked.connect(self.back_requested)
        back_row.addWidget(back)
        back_row.addStretch()
        self.saved_label = QLabel("●  Saved locally")
        self.saved_label.setObjectName("Pill")
        back_row.addWidget(self.saved_label)
        self.layout.addLayout(back_row)

        self.title_label = QLabel("Transcript")
        self.title_label.setObjectName("Title")
        self.title_label.setWordWrap(True)
        self.layout.addWidget(self.title_label)
        self.meta_label = QLabel()
        self.meta_label.setObjectName("Muted")
        self.layout.addWidget(self.meta_label)

        body = QHBoxLayout()
        body.setSpacing(18)
        transcript_card, transcript_layout = card()
        transcript_layout.setContentsMargins(0, 0, 0, 0)
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(16, 12, 16, 4)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search transcript and character names…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._filter)
        toolbar.addWidget(self.search_edit, 1)
        self.timestamps_check = QCheckBox("Timestamps")
        self.timestamps_check.setChecked(True)
        self.timestamps_check.toggled.connect(self._toggle_timestamps)
        toolbar.addWidget(self.timestamps_check)
        self.delete_button = QPushButton("Delete cue")
        self.delete_button.setToolTip("Remove the selected cue(s). Takes effect when you save.")
        self.delete_button.clicked.connect(self.delete_selected_cues)
        toolbar.addWidget(self.delete_button)
        self.save_button = QPushButton("Save changes")
        self.save_button.clicked.connect(self._save)
        self.save_button.setEnabled(False)
        toolbar.addWidget(self.save_button)
        transcript_layout.addLayout(toolbar)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["#", "Start", "End", "Character name", "Text"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectItems)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 44)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(1, 112)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(2, 112)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(3, 135)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setWordWrap(True)
        self.table.setMinimumHeight(490)
        self.table.itemChanged.connect(self._changed)
        transcript_layout.addWidget(self.table)
        hint = QLabel("Edit timestamps, Character name, or text. Blank Character name means uncertain. Use Delete cue to remove a cue. Save changes to update the transcript and its Excel file; you will be asked before unsaved edits are left behind.")
        hint.setObjectName("Muted")
        hint.setContentsMargins(18, 4, 18, 12)
        hint.setWordWrap(True)
        transcript_layout.addWidget(hint)
        body.addWidget(transcript_card, 1)

        side = QVBoxLayout()
        side.setSpacing(16)
        export_card, export_layout = card()
        export_title = QLabel("Export")
        export_title.setObjectName("CardTitle")
        export_layout.addWidget(export_title)
        excel_button = QPushButton("▦  Download Excel")
        excel_button.setObjectName("PrimaryButton")
        excel_button.clicked.connect(lambda: self.export_requested.emit("xlsx"))
        export_layout.addWidget(excel_button)
        for label, extension in [("Download SRT subtitles", "srt"), ("Download VTT captions", "vtt"), ("Download TXT", "txt"), ("Download JSON", "json")]:
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, fmt=extension: self.export_requested.emit(fmt))
            export_layout.addWidget(button)
        export_note = QLabel("Excel includes #, Start, End, Character name and Text. Speaker names remain separate from dialogue.")
        export_note.setObjectName("Muted")
        export_note.setWordWrap(True)
        export_layout.addWidget(export_note)
        side.addWidget(export_card)

        tools_card, tools_layout = card()
        tools_title = QLabel("Transcript tools")
        tools_title.setObjectName("CardTitle")
        tools_layout.addWidget(tools_title)
        self.compare_button = QPushButton("⇄  Compare with Excel")
        self.compare_button.clicked.connect(self.compare_requested)
        tools_layout.addWidget(self.compare_button)
        open_media = QPushButton("▷  Open source media")
        open_media.clicked.connect(self.open_media_requested)
        tools_layout.addWidget(open_media)
        open_output = QPushButton("⌁  Open output folder")
        open_output.clicked.connect(self.open_output_requested)
        tools_layout.addWidget(open_output)
        privacy_note = QLabel("Your media, voice embeddings, and transcripts never leave this computer.")
        privacy_note.setObjectName("Muted")
        privacy_note.setWordWrap(True)
        tools_layout.addWidget(privacy_note)
        side.addWidget(tools_card)
        side.addStretch()
        side_widget = QWidget()
        side_widget.setLayout(side)
        side_widget.setFixedWidth(255)
        body.addWidget(side_widget)
        self.layout.addLayout(body)
        self.layout.addStretch()

    def set_transcript(self, transcript: Transcript, keep_view: bool = False) -> None:
        search = self.search_edit.text() if keep_view else ""
        self.transcript = transcript
        self._loading = True
        self.title_label.setText(transcript.title)
        speaker_count = len({segment.speaker for segment in transcript.segments if segment.speaker})
        self.meta_label.setText(
            f"{transcript.display_date}   ·   {format_timecode(transcript.duration, '.')[:-4]}   ·   "
            f"{transcript.language.upper() or 'AUTO'}   ·   Whisper {transcript.model}   ·   {speaker_count} speakers"
        )
        self.table.setRowCount(len(transcript.segments))
        for row, segment in enumerate(transcript.segments):
            number = read_only_item(str(row + 1))
            number.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            # Rows are bound to the stable cue identity, never to the row index.
            number.setData(Qt.ItemDataRole.UserRole, segment.uid)
            self.table.setItem(row, 0, number)
            self.table.setItem(row, 1, QTableWidgetItem(format_timecode(segment.start)))
            self.table.setItem(row, 2, QTableWidgetItem(format_timecode(segment.end)))
            self.table.setItem(row, 3, QTableWidgetItem(segment.speaker))
            self.table.setItem(row, 4, QTableWidgetItem(segment.text))
            self.table.setRowHeight(row, wrapped_row_height(self.table, [(4, segment.text)]))
        self._loading = False
        self._dirty = False
        self.save_button.setEnabled(False)
        self.saved_label.setText("●  Saved locally")
        if keep_view and search:
            self.search_edit.setText(search)
            self._filter(search)
        else:
            self.search_edit.clear()

    def _filter(self, text: str) -> None:
        query = text.casefold().strip()
        for row in range(self.table.rowCount()):
            speaker = self.table.item(row, 3)
            cue = self.table.item(row, 4)
            haystack = f"{speaker.text() if speaker else ''} {cue.text() if cue else ''}".casefold()
            self.table.setRowHidden(row, bool(query and query not in haystack))

    def _toggle_timestamps(self, visible: bool) -> None:
        self.table.setColumnHidden(1, not visible)
        self.table.setColumnHidden(2, not visible)

    def _changed(self, item: QTableWidgetItem) -> None:
        if not self._loading:
            self._mark_dirty()

    def _mark_dirty(self) -> None:
        self._dirty = True
        self.save_button.setEnabled(True)
        self.saved_label.setText("●  Unsaved changes")

    def is_dirty(self) -> bool:
        return self._dirty

    def discard_changes(self) -> None:
        if self.transcript:
            self.set_transcript(self.transcript, keep_view=True)

    def delete_selected_cues(self) -> int:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        if not rows and self.table.currentRow() >= 0:
            rows = [self.table.currentRow()]
        for row in rows:
            self.table.removeRow(row)
        if rows:
            self._loading = True
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item:
                    item.setText(str(row + 1))
            self._loading = False
            self._mark_dirty()
        return len(rows)

    def edited_segments(self) -> list[Segment]:
        """Build the edited document from the table, matching rows by stable cue uid."""
        originals = {segment.uid: segment for segment in (self.transcript.segments if self.transcript else [])}
        segments = []
        for row in range(self.table.rowCount()):
            label = f"Cue {row + 1}"
            try:
                start = parse_timecode(self.table.item(row, 1).text())
                end = parse_timecode(self.table.item(row, 2).text())
            except (ValueError, TypeError):
                raise ValueError(f"{label} has an invalid timestamp. Use HH:MM:SS,mmm.") from None
            if start < 0 or end < 0:
                raise ValueError(f"{label} has a negative timestamp.")
            if end < start:
                raise ValueError(f"{label} ends before it starts.")
            text = self.table.item(row, 4).text().strip()
            if not text:
                raise ValueError(f"{label} has no text. Type the dialogue, or select it and use Delete cue.")
            uid = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            original = originals.get(uid)
            segment = Segment.from_dict(original.to_dict()) if original else Segment(0, start, end, text)
            segment.id = len(segments) + 1
            segment.start = start
            segment.end = end
            segment.speaker = self.table.item(row, 3).text().strip()
            segment.text = text
            segments.append(segment)
        return segments

    def _save(self) -> None:
        try:
            self.save_requested.emit(self.edited_segments())
        except ValueError as error:
            self.saved_label.setText(str(error))

    def mark_saved(self) -> None:
        self.save_button.setEnabled(False)
        self.saved_label.setText("●  Saved locally")


class LibraryPage(ScrollPage):
    open_requested = Signal(str)
    new_requested = Signal()

    def __init__(self):
        super().__init__()
        header = QHBoxLayout()
        header.addWidget(page_title("Recent files", "Your transcript library is stored locally in the app data folder."), 1)
        new_button = QPushButton("＋  New transcription")
        new_button.setObjectName("PrimaryButton")
        new_button.clicked.connect(self.new_requested)
        header.addWidget(new_button, 0, Qt.AlignmentFlag.AlignTop)
        self.layout.addLayout(header)
        library_card, layout = card()
        toolbar = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search your transcripts…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        toolbar.addWidget(self.search, 1)
        self.open_button = QPushButton("Open transcript")
        self.open_button.clicked.connect(self._open)
        toolbar.addWidget(self.open_button)
        layout.addLayout(toolbar)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Name", "Created", "Duration", "Language", "Model", "Cues"])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, 6):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(480)
        self.table.doubleClicked.connect(self._open)
        layout.addWidget(self.table)
        self.layout.addWidget(library_card)
        self.layout.addStretch()
        self.open_button.setEnabled(False)

    def set_transcripts(self, transcripts: list[Transcript]) -> None:
        self.table.setRowCount(len(transcripts))
        for row, transcript in enumerate(transcripts):
            values = [transcript.title, transcript.display_date, format_timecode(transcript.duration, ".")[:-4], transcript.language.upper(), transcript.model, str(len(transcript.segments))]
            for column, value in enumerate(values):
                item = read_only_item(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, transcript.json_path)
                self.table.setItem(row, column, item)
        self.open_button.setEnabled(bool(transcripts))

    def _filter(self, text: str) -> None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            self.table.setRowHidden(row, bool(text and text.casefold() not in (item.text().casefold() if item else "")))

    def _open(self) -> None:
        item = self.table.item(self.table.currentRow(), 0) if self.table.currentRow() >= 0 else None
        if item:
            self.open_requested.emit(str(item.data(Qt.ItemDataRole.UserRole)))


class ComparePage(ScrollPage):
    export_requested = Signal()
    back_requested = Signal()
    choose_reference_requested = Signal()
    rerun_requested = Signal()

    def __init__(self):
        super().__init__()
        self.comparison: ComparisonResult | None = None
        self.comparison_state = "current"
        header = QHBoxLayout()
        header.addWidget(page_title("Transcript comparison", "Review wording, missing cues, and synchronization against your reference workbook."), 1)
        self.export_button = QPushButton("▦  Export comparison")
        self.export_button.setObjectName("PrimaryButton")
        self.export_button.clicked.connect(self.export_requested)
        header.addWidget(self.export_button, 0, Qt.AlignmentFlag.AlignTop)
        self.layout.addLayout(header)
        self.names_label = QLabel()
        self.names_label.setObjectName("Muted")
        self.names_label.setWordWrap(True)
        self.layout.addWidget(self.names_label)
        metrics = QHBoxLayout()
        metrics.setSpacing(12)
        self.metric_labels = []
        for value, label in [("—", "Cue text match"), ("—", "Word error rate"), ("—", "Matched cues"), ("—", "Avg. timing delta")]:
            metric, value_label = metric_card(value, label)
            self.metric_labels.append(value_label)
            metrics.addWidget(metric, 1)
        self.layout.addLayout(metrics)
        stale_row = QHBoxLayout()
        self.stale_label = QLabel()
        self.stale_label.setObjectName("WarningPill")
        self.stale_label.setWordWrap(True)
        stale_row.addWidget(self.stale_label, 1)
        self.rerun_button = QPushButton("↻  Re-run comparison")
        self.rerun_button.clicked.connect(self.rerun_requested)
        stale_row.addWidget(self.rerun_button)
        self.stale_widget = QWidget()
        self.stale_widget.setLayout(stale_row)
        self.stale_widget.hide()
        self.layout.addWidget(self.stale_widget)
        comparison_card, layout = card()
        toolbar = QHBoxLayout()
        self.filter_combo = QComboBox()
        self.filter_combo.addItems(["All rows", "Differences only", "Exact matches", "Missing in transcript", "Missing in reference"])
        self.filter_combo.currentTextChanged.connect(self._filter)
        toolbar.addWidget(self.filter_combo)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search transcripts and character names…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        toolbar.addWidget(self.search, 1)
        self.reference_button = QPushButton("Change reference")
        self.reference_button.clicked.connect(self.choose_reference_requested)
        toolbar.addWidget(self.reference_button)
        layout.addLayout(toolbar)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Status", "Match", "Timing Δ", "Transcript cue", "Reference cue"])
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        for column in range(5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents if column < 3 else QHeaderView.ResizeMode.Stretch)
        self.table.setWordWrap(True)
        self.table.setMinimumHeight(450)
        layout.addWidget(self.table)
        self.layout.addWidget(comparison_card)
        back = QPushButton("←  Back to transcript")
        back.setObjectName("LinkButton")
        back.clicked.connect(self.back_requested)
        self.layout.addWidget(back)
        self.layout.addStretch()

    def set_comparison(self, comparison: ComparisonResult, state: str = "current") -> None:
        """`state` is "current", "outdated" (transcript edited since), or "unverified" (legacy report)."""
        self.comparison = comparison
        self.comparison_state = state
        messages = {
            "outdated": "⚠  This comparison was made before your latest transcript edits. Its rows and scores are out of date.",
            "unverified": "⚠  This comparison was saved by an older LocalScribe version and may not reflect later edits.",
        }
        self.stale_label.setText(messages.get(state, ""))
        self.stale_widget.setVisible(state in messages)
        self.names_label.setText(f"{comparison.transcript_name}   ↔   {comparison.reference_name}")
        values = [
            f"{comparison.metrics['similarity']:.1f}%", f"{comparison.metrics['wer']:.1f}%",
            str(comparison.metrics["matched"]), f"{comparison.metrics['average_timing_delta']:.3f}s",
        ]
        for label, value in zip(self.metric_labels, values):
            label.setText(value)
        self.table.setRowCount(len(comparison.rows))
        for index, row in enumerate(comparison.rows):
            status = read_only_item(row.status)
            if row.status == "Exact":
                status.setForeground(Qt.GlobalColor.darkGreen)
            self.table.setItem(index, 0, status)
            self.table.setItem(index, 1, read_only_item(f"{row.similarity:.1f}%" if row.transcript_id and row.reference_id else "—"))
            self.table.setItem(index, 2, read_only_item(f"{row.timing_delta:+.3f}s" if row.timing_delta is not None else "—"))
            transcript_text = self._cue_text(row.transcript_start, row.transcript_speaker, row.transcript_text, row.transcript_id)
            reference_text = self._cue_text(row.reference_start, row.reference_speaker, row.reference_text, row.reference_id)
            self.table.setItem(index, 3, read_only_item(transcript_text))
            self.table.setItem(index, 4, read_only_item(reference_text))
            self.table.setRowHeight(index, wrapped_row_height(self.table, [(3, transcript_text), (4, reference_text)], 58))
        self._filter()

    @staticmethod
    def _cue_text(start: float | None, speaker: str, text: str, cue_id: int | None) -> str:
        if cue_id is None:
            return "—"
        character = f" · {speaker}" if speaker else " · Character unknown"
        return f"{format_timecode(start)}{character}\n{text}"

    def _filter(self) -> None:
        mode = self.filter_combo.currentText()
        query = self.search.text().casefold().strip()
        for index, row in enumerate(self.comparison.rows if self.comparison else []):
            if mode == "Differences only":
                visible = row.status != "Exact"
            elif mode == "Exact matches":
                visible = row.status == "Exact"
            elif mode in {"Missing in transcript", "Missing in reference"}:
                visible = row.status == mode
            else:
                visible = True
            if query:
                visible = visible and any(query in value for value in (
                    row.transcript_text.casefold(), row.reference_text.casefold(),
                    row.transcript_speaker.casefold(), row.reference_speaker.casefold(),
                ))
            self.table.setRowHidden(index, not visible)


class SettingsPage(ScrollPage):
    settings_saved = Signal(object)

    def __init__(self, settings: AppSettings):
        super().__init__()
        self.layout.addWidget(page_title("Settings", "Personalize LocalScribe and keep transcription workloads within your system limits."))
        appearance, appearance_layout = card()
        appearance_title = QLabel("Appearance")
        appearance_title.setObjectName("CardTitle")
        appearance_layout.addWidget(appearance_title)
        row = QHBoxLayout()
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("Light · white theme", "light")
        self.theme_combo.addItem("Dark · low-light theme", "dark")
        row.addWidget(labeled_control("App theme", self.theme_combo), 1)
        theme_note = QLabel("Light matches the clean white reference interface. Dark reduces glare for long editing sessions.")
        theme_note.setObjectName("Muted")
        theme_note.setWordWrap(True)
        row.addWidget(theme_note, 2)
        appearance_layout.addLayout(row)
        self.layout.addWidget(appearance)

        engine, engine_layout = card()
        engine_title = QLabel("Whisper engine")
        engine_title.setObjectName("CardTitle")
        engine_layout.addWidget(engine_title)
        engine_row = QHBoxLayout()
        self.model_combo = QComboBox()
        for name, info in MODEL_INFO.items():
            self.model_combo.addItem(info["label"], name)
        self.language_combo = QComboBox()
        for label, code in LANGUAGES:
            self.language_combo.addItem(label, code)
        engine_row.addWidget(labeled_control("Default model", self.model_combo), 1)
        engine_row.addWidget(labeled_control("Default language", self.language_combo), 1)
        engine_layout.addLayout(engine_row)
        self.gpu_check = QCheckBox("Use CUDA GPU acceleration when available (CPU is always the fallback)")
        self.gpu_check.setChecked(settings.use_gpu)
        engine_layout.addWidget(self.gpu_check)
        whisper_installed = bool(importlib.util.find_spec("whisper"))
        ffmpeg_installed = bool(shutil.which("ffmpeg"))
        status = f"{'●' if whisper_installed else '○'} Whisper {'ready' if whisper_installed else 'not installed'}     {'●' if ffmpeg_installed else '○'} FFmpeg {'ready' if ffmpeg_installed else 'not found'}     Models download once, then run offline"
        dependency_label = QLabel(status)
        dependency_label.setObjectName("Muted")
        engine_layout.addWidget(dependency_label)
        self.layout.addWidget(engine)

        guardrails, guardrail_layout = card()
        guardrail_title = QLabel("System workload guardrails")
        guardrail_title.setObjectName("CardTitle")
        guardrail_layout.addWidget(guardrail_title)
        explanation = QLabel("Limit CPU threads and large model loading to reduce the chance of freezing or overloading. One transcription runs at a time.")
        explanation.setObjectName("Muted")
        explanation.setWordWrap(True)
        guardrail_layout.addWidget(explanation)
        self.profile_buttons: dict[str, QRadioButton] = {}
        descriptions = {
            "off": ("Off (not recommended)", "No model-size precautions; uses all logical processors."),
            "relaxed": ("Relaxed", f"Up to {min(8, os.cpu_count() or 1)} CPU threads · 85% memory guideline · all models."),
            "balanced": ("Balanced", f"Up to {min(4, os.cpu_count() or 1)} CPU threads · 75% memory guideline · up to Medium."),
            "strict": ("Strict", f"Up to {min(2, os.cpu_count() or 1)} CPU threads · 55% memory guideline · up to Small."),
            "custom": ("Custom", "Choose your own CPU-thread count and memory guideline."),
        }
        for profile, (title, description) in descriptions.items():
            row_layout = QHBoxLayout()
            radio = QRadioButton(title)
            radio.toggled.connect(self._update_custom_controls)
            self.profile_buttons[profile] = radio
            row_layout.addWidget(radio)
            detail = QLabel(description)
            detail.setObjectName("Muted")
            row_layout.addWidget(detail, 1)
            guardrail_layout.addLayout(row_layout)
        custom_row = QHBoxLayout()
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(1, os.cpu_count() or 1)
        self.memory_slider = QSlider(Qt.Orientation.Horizontal)
        self.memory_slider.setRange(25, 95)
        self.memory_percent = QSpinBox()
        self.memory_percent.setRange(25, 95)
        self.memory_percent.setSuffix("%")
        self.memory_slider.valueChanged.connect(self.memory_percent.setValue)
        self.memory_percent.valueChanged.connect(self.memory_slider.setValue)
        custom_row.addWidget(labeled_control("CPU threads", self.threads_spin))
        custom_row.addSpacing(20)
        custom_row.addWidget(labeled_control("Maximum memory guideline", self.memory_slider), 1)
        custom_row.addWidget(self.memory_percent)
        guardrail_layout.addLayout(custom_row)
        total, available = memory_status()
        system_label = QLabel(f"This system: {total / 1024**3:.1f} GB RAM · {available / 1024**3:.1f} GB available · {os.cpu_count() or 1} logical processors")
        system_label.setObjectName("Muted")
        guardrail_layout.addWidget(system_label)
        self.layout.addWidget(guardrails)

        save_row = QHBoxLayout()
        save_note = QLabel("Settings are stored locally. Existing transcripts are not changed.")
        save_note.setObjectName("Muted")
        save_row.addWidget(save_note, 1)
        save_button = QPushButton("Save settings")
        save_button.setObjectName("PrimaryButton")
        save_button.clicked.connect(self._save)
        save_row.addWidget(save_button)
        self.layout.addLayout(save_row)
        self.layout.addStretch()
        self.set_settings(settings)

    def set_settings(self, settings: AppSettings) -> None:
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(settings.theme)))
        self.model_combo.setCurrentIndex(max(0, self.model_combo.findData(settings.model)))
        self.language_combo.setCurrentIndex(max(0, self.language_combo.findData(settings.language)))
        self.gpu_check.setChecked(settings.use_gpu)
        self.profile_buttons[settings.guardrail].setChecked(True)
        self.threads_spin.setValue(settings.custom_threads)
        self.memory_percent.setValue(settings.memory_percent)
        self._update_custom_controls()

    def _update_custom_controls(self) -> None:
        enabled = self.profile_buttons["custom"].isChecked()
        self.threads_spin.setEnabled(enabled)
        self.memory_slider.setEnabled(enabled)
        self.memory_percent.setEnabled(enabled)

    def _save(self) -> None:
        profile = next(name for name, radio in self.profile_buttons.items() if radio.isChecked())
        settings = AppSettings(
            theme=self.theme_combo.currentData(), guardrail=profile,
            custom_threads=self.threads_spin.value(), memory_percent=self.memory_percent.value(),
            use_gpu=self.gpu_check.isChecked(), model=self.model_combo.currentData(),
            language=self.language_combo.currentData(),
        )
        self.settings_saved.emit(settings)
