"""Small reusable Qt widgets."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

MEDIA_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mpg", ".mpeg", ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma"}


def card(soft: bool = False) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("SoftCard" if soft else "Card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    return frame, layout


def page_title(title: str, subtitle: str) -> QWidget:
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(5)
    heading = QLabel(title)
    heading.setObjectName("Title")
    description = QLabel(subtitle)
    description.setObjectName("Subtitle")
    description.setWordWrap(True)
    layout.addWidget(heading)
    layout.addWidget(description)
    return widget


def metric_card(value: str, label: str) -> tuple[QFrame, QLabel]:
    frame, layout = card(soft=True)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(4)
    value_label = QLabel(value)
    value_label.setObjectName("Metric")
    description = QLabel(label)
    description.setObjectName("Muted")
    description.setWordWrap(True)
    layout.addWidget(value_label)
    layout.addWidget(description)
    return frame, value_label


class DropZone(QFrame):
    file_selected = Signal(str)

    def __init__(self, kind: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.kind = kind
        self.path = ""
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setMinimumHeight(124)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 16, 16, 16)
        layout.setSpacing(14)
        icon = QLabel("↥" if kind == "media" else "▦")
        icon.setObjectName("DropIcon")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setFixedSize(42, 42)
        layout.addWidget(icon)
        text_layout = QVBoxLayout()
        text_layout.setSpacing(4)
        self.title_label = QLabel()
        self.title_label.setStyleSheet("font-weight: 600;")
        self.detail_label = QLabel()
        self.detail_label.setObjectName("Muted")
        self.detail_label.setWordWrap(True)
        text_layout.addWidget(self.title_label)
        text_layout.addWidget(self.detail_label)
        layout.addLayout(text_layout, 1)
        self.browse_button = QPushButton("Choose media" if kind == "media" else "Choose Excel")
        self.browse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_button.clicked.connect(self.browse)
        layout.addWidget(self.browse_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.clear_button = QPushButton("×")
        self.clear_button.setToolTip("Clear selection")
        self.clear_button.setFixedSize(32, 32)
        self.clear_button.clicked.connect(self.clear)
        self.clear_button.hide()
        layout.addWidget(self.clear_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.clear()

    @property
    def extensions(self) -> set[str]:
        return MEDIA_EXTENSIONS if self.kind == "media" else {".xlsx", ".xlsm", ".xltx", ".xltm"}

    def browse(self) -> None:
        if self.kind == "media":
            caption = "Choose a video or audio file"
            file_filter = "Media files (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.mp3 *.wav *.m4a *.aac *.flac *.ogg);;All files (*)"
        else:
            caption = "Choose a reference Excel workbook"
            file_filter = "Excel workbooks (*.xlsx *.xlsm *.xltx *.xltm);;All files (*)"
        selected, _ = QFileDialog.getOpenFileName(self, caption, "", file_filter)
        if selected:
            self.set_path(selected)
            self.file_selected.emit(selected)

    def set_path(self, path: str) -> None:
        source = Path(path)
        if not source.is_file():
            return
        if source.suffix.casefold() not in self.extensions:
            return
        self.path = str(source)
        size = source.stat().st_size
        size_text = f"{size / 1024**2:.1f} MB" if size >= 1024**2 else f"{max(1, size // 1024)} KB"
        self.title_label.setText(source.name)
        self.title_label.setToolTip(str(source))
        self.detail_label.setText(f"{size_text}  ·  Ready locally" if self.kind == "media" else f"{size_text}  ·  Used for cue-by-cue comparison")
        self.browse_button.setText("Change")
        self.clear_button.show()
        self.setProperty("selected", True)
        self.style().unpolish(self)
        self.style().polish(self)

    def clear(self) -> None:
        self.path = ""
        self.title_label.setText("Drop your video or audio here" if self.kind == "media" else "Drop your reference workbook here")
        self.detail_label.setText("MP4, MOV, MKV, WEBM, MP3, WAV, M4A and more" if self.kind == "media" else "Optional · Start + Text required · Character name supported")
        self.browse_button.setText("Choose media" if self.kind == "media" else "Choose Excel")
        self.clear_button.hide()
        self.setProperty("selected", False)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            paths = [Path(url.toLocalFile()) for url in event.mimeData().urls()]
            if any(path.suffix.casefold() in self.extensions for path in paths):
                event.acceptProposedAction()
                return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if Path(path).suffix.casefold() in self.extensions:
                self.set_path(path)
                if self.path:
                    self.file_selected.emit(self.path)
                    event.acceptProposedAction()
                    return
        event.ignore()
