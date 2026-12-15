"""Main window and application controller."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import json
import os
import sys

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QUrl
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from .comparison import ComparisonResult, compare_transcript, load_excel_segments
from .exporters import export_comparison_xlsx, export_srt, export_transcript_xlsx, export_txt
from .longform import checkpoint_file, job_fingerprint_options, load_checkpoint, make_job_id
from .models import Transcript, format_timecode
from .pages import ComparePage, HomePage, LibraryPage, SettingsPage, TranscriptPage
from .settings import ACCURACY_JOB_KEYS, AppSettings, parse_temperature_fallback
from .theme import stylesheet
from .widgets import card

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class MainWindow(QMainWindow):
    def __init__(self, data_dir: Path):
        super().__init__()
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.data_dir / "settings.json"
        self.settings = AppSettings.load(self.settings_path)
        self.current_transcript: Transcript | None = None
        self.current_comparison: ComparisonResult | None = None
        self.current_comparison_path = ""
        self.process: QProcess | None = None
        self._stdout_buffer = ""
        self._stderr = ""
        self._worker_error = ""
        self._last_result: dict | None = None
        self._cancelled = False
        self._job_file: Path | None = None
        self.setWindowTitle("LocalScribe — Private Whisper transcription")
        self.resize(1440, 900)
        self.setMinimumSize(1180, 760)

        central = QWidget()
        central.setObjectName("AppRoot")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_topbar())
        body = QHBoxLayout()
        body.setSpacing(0)
        body.setContentsMargins(0, 0, 0, 0)
        body.addWidget(self._build_sidebar())
        self.stack = QStackedWidget()
        self.home_page = HomePage(self.settings)
        self.transcript_page = TranscriptPage()
        self.library_page = LibraryPage()
        self.compare_page = ComparePage()
        self.settings_page = SettingsPage(self.settings)
        for page in (self.home_page, self.transcript_page, self.library_page, self.compare_page, self.settings_page):
            self.stack.addWidget(page)
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)
        self.setCentralWidget(central)
        self._connect_pages()
        self.refresh_library()
        self.navigate("home")

    def _build_topbar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(62)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(24, 0, 24, 0)
        layout.setSpacing(6)
        mark = QLabel("∞")
        mark.setObjectName("BrandMark")
        layout.addWidget(mark)
        brand = QLabel("LocalScribe")
        brand.setObjectName("Brand")
        layout.addWidget(brand)
        layout.addSpacing(42)
        self.top_buttons: dict[str, QPushButton] = {}
        for name, label in [("home", "NEW TRANSCRIPTION"), ("library", "RECENT FILES"), ("compare", "COMPARE")]:
            button = QPushButton(label)
            button.setObjectName("TopButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda checked=False, page=name: self.navigate(page))
            self.top_buttons[name] = button
            layout.addWidget(button)
        layout.addStretch()
        local = QLabel("●  PRIVATE & LOCAL")
        local.setObjectName("TopLink")
        layout.addWidget(local)
        layout.addSpacing(12)
        settings = QPushButton("⚙  Settings")
        settings.setObjectName("TopButton")
        settings.clicked.connect(lambda: self.navigate("settings"))
        layout.addWidget(settings)
        return bar

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("SideBar")
        sidebar.setFixedWidth(218)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(16, 20, 16, 18)
        layout.setSpacing(8)
        local_card, local_layout = card(soft=True)
        local_layout.setContentsMargins(14, 14, 14, 14)
        local_layout.setSpacing(6)
        title = QLabel("Your private workspace")
        title.setStyleSheet("font-weight: 650;")
        title.setWordWrap(True)
        local_layout.addWidget(title)
        detail = QLabel("Whisper + FFmpeg\nFiles stay on this device")
        detail.setObjectName("Muted")
        detail.setWordWrap(True)
        local_layout.addWidget(detail)
        ready = QLabel("●  ENGINE READY")
        ready.setObjectName("Pill")
        local_layout.addWidget(ready, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(local_card)
        layout.addSpacing(18)
        shortcuts = QLabel("SHORTCUTS")
        shortcuts.setObjectName("Muted")
        shortcuts.setStyleSheet("font-size: 10px; font-weight: 700;")
        layout.addWidget(shortcuts)
        self.side_buttons: dict[str, QPushButton] = {}
        for name, label in [("home", "＋  New transcription"), ("library", "▦  Recent files"), ("compare", "⇄  Comparisons")]:
            button = QPushButton(label)
            button.setObjectName("SideButton")
            button.clicked.connect(lambda checked=False, page=name: self.navigate(page))
            self.side_buttons[name] = button
            layout.addWidget(button)
        layout.addSpacing(14)
        tools = QLabel("WORKSPACE")
        tools.setObjectName("Muted")
        tools.setStyleSheet("font-size: 10px; font-weight: 700;")
        layout.addWidget(tools)
        output = QPushButton("⌁  Open exports folder")
        output.setObjectName("SideButton")
        output.clicked.connect(self._open_exports_folder)
        layout.addWidget(output)
        settings = QPushButton("⚙  Preferences")
        settings.setObjectName("SideButton")
        settings.clicked.connect(lambda: self.navigate("settings"))
        self.side_buttons["settings"] = settings
        layout.addWidget(settings)
        layout.addStretch()
        version = QLabel("LocalScribe 1.1\nFull-length · resumable · offline capable")
        version.setObjectName("Muted")
        version.setStyleSheet("font-size: 10px;")
        layout.addWidget(version)
        return sidebar

    def _connect_pages(self) -> None:
        self.home_page.transcribe_requested.connect(self.start_transcription)
        self.home_page.cancel_requested.connect(self.cancel_transcription)
        self.home_page.recent_requested.connect(self.open_transcript)
        self.library_page.open_requested.connect(self.open_transcript)
        self.library_page.new_requested.connect(lambda: self.navigate("home"))
        self.transcript_page.back_requested.connect(lambda: self.navigate("library"))
        self.transcript_page.save_requested.connect(self.save_transcript_edits)
        self.transcript_page.export_requested.connect(self.export_current_transcript)
        self.transcript_page.compare_requested.connect(self.compare_current)
        self.transcript_page.open_media_requested.connect(self._open_source_media)
        self.transcript_page.open_output_requested.connect(self._open_current_output)
        self.compare_page.back_requested.connect(self._show_current_transcript)
        self.compare_page.export_requested.connect(self.export_current_comparison)
        self.compare_page.choose_reference_requested.connect(self._choose_new_reference)
        self.settings_page.settings_saved.connect(self.save_settings)

    def navigate(self, name: str) -> None:
        if name == "compare":
            if self.current_comparison:
                self.compare_page.set_comparison(self.current_comparison)
            elif self.current_transcript:
                self.compare_current()
                return
            else:
                QMessageBox.information(self, "No transcript yet", "Transcribe a file or open one from Recent files before comparing.")
                return
        pages = {
            "home": self.home_page, "transcript": self.transcript_page,
            "library": self.library_page, "compare": self.compare_page, "settings": self.settings_page,
        }
        self.stack.setCurrentWidget(pages[name])
        active_name = "library" if name == "transcript" else name
        for group in (self.top_buttons, self.side_buttons):
            for page_name, button in group.items():
                button.setProperty("active", page_name == active_name)
                button.style().unpolish(button)
                button.style().polish(button)

    def refresh_library(self) -> None:
        transcripts = []
        library = self.data_dir / "library"
        if library.exists():
            paths = sorted(library.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
            for path in paths[:60]:
                try:
                    transcripts.append(Transcript.load(path))
                except (OSError, ValueError, KeyError, json.JSONDecodeError):
                    continue
        self.home_page.set_recent(transcripts)
        self.library_page.set_transcripts(transcripts)

    def start_transcription(self, job: dict) -> None:
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            QMessageBox.information(self, "Transcription in progress", "LocalScribe runs one transcription at a time to protect system resources.")
            return
        if not job.get("source_path"):
            QMessageBox.warning(self, "Choose a media file", "Choose or drop a video/audio file before starting transcription.")
            return
        source = Path(job["source_path"])
        if not source.is_file():
            QMessageBox.warning(self, "Media file unavailable", "The selected media file no longer exists. Choose it again.")
            return
        reference = job.get("reference_path", "")
        if reference and Path(reference).suffix.casefold() not in {".xlsx", ".xlsm", ".xltx", ".xltm"}:
            QMessageBox.warning(self, "Excel reference required", "The comparison reference must be an Excel workbook with Start, End and Text columns.")
            return
        try:
            parse_temperature_fallback(job.get("temperature_fallback", self.settings.temperature_fallback))
        except (ValueError, TypeError) as error:
            QMessageBox.warning(self, "Check accuracy parameters", str(error))
            return
        self.settings.model = job["model"]
        self.settings.language = job["language"]
        self.settings.initial_prompt = job.get("initial_prompt", "")
        for key in ACCURACY_JOB_KEYS:
            if key in job:
                setattr(self.settings, key, job[key])
        self.settings.save(self.settings_path)
        self.settings_page.set_settings(self.settings)
        allowed, reason = self.settings.check_model(job["model"])
        if not allowed:
            QMessageBox.warning(self, "Model blocked by workload guardrail", reason + "\n\nChoose a smaller model or change Settings → System workload guardrails.")
            return
        job["job_id"] = make_job_id(
            source, job["model"], job["language"], job.get("task", "transcribe"), job.get("initial_prompt", ""),
            job_fingerprint_options(job),
        )
        checkpoint_path = checkpoint_file(self.data_dir, job["job_id"])
        if checkpoint_path.exists():
            try:
                checkpoint = load_checkpoint(checkpoint_path, job["job_id"])
                completed = int(checkpoint["next_chunk"])
                total = int(checkpoint["total_chunks"])
                saved_duration = float(checkpoint.get("duration", 0))
                answer = QMessageBox.question(
                    self, "Resume interrupted transcription?",
                    f"A saved checkpoint contains {completed} of {total} completed chunks and {len(checkpoint.get('segments', []))} cues.\n\n"
                    f"Media duration: {format_timecode(saved_duration, '.')[:-4]}\n\n"
                    "Choose Yes to continue without losing completed work, or No to start over.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
                if answer == QMessageBox.StandardButton.No:
                    checkpoint_path.unlink()
            except (OSError, ValueError, KeyError, json.JSONDecodeError):
                answer = QMessageBox.question(
                    self, "Unreadable checkpoint", "The interrupted checkpoint cannot be read. Start over?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                )
                if answer == QMessageBox.StandardButton.Yes:
                    checkpoint_path.unlink()
                else:
                    return
        self.navigate("home")
        self.home_page.set_running(True)
        self.home_page.set_progress(2, "Preparing full-duration local transcription…")
        self._stderr = ""
        self._worker_error = ""
        self._stdout_buffer = ""
        self._last_result = None
        self._cancelled = False
        jobs_dir = self.data_dir / "jobs"
        jobs_dir.mkdir(parents=True, exist_ok=True)
        self._job_file = jobs_dir / "current-job.json"
        job.update({"data_dir": str(self.data_dir), "settings": asdict(self.settings)})
        self._job_file.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        process = QProcess(self)
        self.process = process
        # A pythonw-hosted GUI still needs a pipe-capable Python worker.
        worker_python = Path(sys.executable).with_name("python.exe") if Path(sys.executable).name.casefold() == "pythonw.exe" else Path(sys.executable)
        process.setProgram(str(worker_python if worker_python.exists() else sys.executable))
        process.setArguments(["-m", "localscribe.worker", str(self._job_file)])
        process.setWorkingDirectory(str(PROJECT_ROOT))
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONUNBUFFERED", "1")
        process.setProcessEnvironment(environment)
        process.readyReadStandardOutput.connect(self._read_worker_output)
        process.readyReadStandardError.connect(self._read_worker_error)
        process.finished.connect(self._worker_finished)
        process.start()

    def _read_worker_output(self) -> None:
        if not self.process:
            return
        self._stdout_buffer += bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        while "\n" in self._stdout_buffer:
            line, self._stdout_buffer = self._stdout_buffer.split("\n", 1)
            if not line.startswith("LOCALSCRIBE_EVENT "):
                continue
            try:
                event = json.loads(line[len("LOCALSCRIBE_EVENT "):])
            except json.JSONDecodeError:
                continue
            kind = event.get("event")
            if kind == "progress":
                self.home_page.set_progress(int(event.get("percent", 0)), str(event.get("message", "Working…")))
            elif kind == "notice":
                self.home_page.set_progress(self.home_page.progress_bar.value(), str(event.get("message", "")))
            elif kind == "error":
                self._worker_error = str(event.get("message", "Transcription failed."))
            elif kind == "result":
                self._last_result = event

    def _read_worker_error(self) -> None:
        if self.process:
            self._stderr = (self._stderr + bytes(self.process.readAllStandardError()).decode("utf-8", errors="replace"))[-16000:]

    def _worker_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        self._read_worker_output()
        self._read_worker_error()
        self.home_page.set_running(False)
        if self._job_file and self._job_file.exists():
            self._job_file.unlink()
        if not self._cancelled and exit_code == 0 and self._last_result:
            try:
                transcript = Transcript.load(self._last_result["transcript_path"])
                self.current_transcript = transcript
                comparison_json = self._last_result.get("comparison_json_path", "")
                self.current_comparison = ComparisonResult.load(comparison_json) if comparison_json else None
                self.current_comparison_path = self._last_result.get("comparison_path", "")
                self.transcript_page.set_transcript(transcript)
                self.refresh_library()
                self.navigate("transcript")
                if not transcript.segments:
                    QMessageBox.information(self, "No speech detected", "Whisper finished but did not detect speech. Try a different model or check the audio track.")
            except Exception as error:
                self._worker_error = f"The transcript was created, but the result could not be opened: {error}"
                self._show_worker_error()
        elif not self._cancelled:
            self._show_worker_error()
        if self.process:
            self.process.deleteLater()
            self.process = None

    def _show_worker_error(self) -> None:
        detail = self._worker_error or "The local transcription worker stopped unexpectedly."
        if self._stderr.strip():
            detail += "\n\n" + self._stderr.strip().splitlines()[-1]
        QMessageBox.critical(self, "Transcription could not finish", detail)

    def cancel_transcription(self) -> None:
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            self._cancelled = True
            self.home_page.progress_label.setText("Cancelling local job…")
            self.process.kill()

    def open_transcript(self, path: str) -> None:
        try:
            transcript = Transcript.load(path)
        except Exception as error:
            QMessageBox.warning(self, "Cannot open transcript", str(error))
            return
        self.current_transcript = transcript
        comparison_path = self.data_dir / "comparisons" / f"{Path(path).stem}_comparison.json"
        self.current_comparison = ComparisonResult.load(comparison_path) if comparison_path.exists() else None
        self.current_comparison_path = str(self.data_dir / "exports" / f"{Path(path).stem}_comparison.xlsx") if self.current_comparison else ""
        self.transcript_page.set_transcript(transcript)
        self.navigate("transcript")

    def _show_current_transcript(self) -> None:
        if self.current_transcript:
            self.transcript_page.set_transcript(self.current_transcript)
            self.navigate("transcript")
        else:
            self.navigate("library")

    def save_transcript_edits(self, segments: list) -> None:
        if not self.current_transcript:
            return
        try:
            self.current_transcript.segments = segments
            json_path = self.current_transcript.json_path or str(self.data_dir / "library" / f"{self.current_transcript.id}.json")
            self.current_transcript.save(json_path)
            excel_path = self.current_transcript.excel_path or str(self.data_dir / "exports" / f"{self.current_transcript.id}_transcript.xlsx")
            export_transcript_xlsx(self.current_transcript, excel_path)
            self.current_transcript.excel_path = excel_path
            self.current_transcript.save(json_path)
            self.transcript_page.mark_saved()
            self.refresh_library()
        except Exception as error:
            QMessageBox.warning(self, "Could not save changes", str(error))

    def export_current_transcript(self, extension: str) -> None:
        transcript = self.current_transcript
        if not transcript:
            return
        default = Path(transcript.excel_path) if extension == "xlsx" and transcript.excel_path else self.data_dir / "exports" / f"{transcript.title}.{extension}"
        filters = {"xlsx": "Excel workbook (*.xlsx)", "srt": "SRT subtitles (*.srt)", "vtt": "WebVTT captions (*.vtt)", "txt": "Text file (*.txt)", "json": "JSON transcript (*.json)"}
        path, _ = QFileDialog.getSaveFileName(self, f"Export {extension.upper()}", str(default), filters[extension])
        if not path:
            return
        try:
            if extension == "xlsx":
                export_transcript_xlsx(transcript, path)
                transcript.excel_path = path
                if transcript.json_path:
                    transcript.save(transcript.json_path)
            elif extension in {"srt", "vtt"}:
                export_srt(transcript, path, vtt=extension == "vtt")
            elif extension == "txt":
                export_txt(transcript, path)
            elif extension == "json":
                Path(path).write_text(json.dumps(transcript.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
            self.transcript_page.saved_label.setText(f"●  Exported {extension.upper()}")
        except Exception as error:
            QMessageBox.warning(self, "Export failed", str(error))

    def compare_current(self, force_choose: bool = False) -> None:
        if not self.current_transcript:
            return
        reference_path = "" if force_choose else self.current_transcript.reference_path
        if not reference_path or not Path(reference_path).is_file():
            reference_path, _ = QFileDialog.getOpenFileName(self, "Choose reference Excel workbook", "", "Excel workbooks (*.xlsx *.xlsm *.xltx *.xltm)")
            if not reference_path:
                return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            reference = load_excel_segments(reference_path)
            comparison = compare_transcript(self.current_transcript, reference, Path(reference_path).name)
            self.current_transcript.reference_path = reference_path
            if self.current_transcript.json_path:
                self.current_transcript.save(self.current_transcript.json_path)
            self.current_comparison = comparison
            basename = Path(self.current_transcript.json_path).stem if self.current_transcript.json_path else self.current_transcript.id
            json_path = self.data_dir / "comparisons" / f"{basename}_comparison.json"
            comparison.save(json_path)
            self.current_comparison_path = str(self.data_dir / "exports" / f"{basename}_comparison.xlsx")
            export_comparison_xlsx(comparison, self.current_comparison_path)
            self.compare_page.set_comparison(comparison)
            self.navigate("compare")
        except Exception as error:
            QMessageBox.warning(self, "Comparison failed", str(error))
        finally:
            QApplication.restoreOverrideCursor()

    def _choose_new_reference(self) -> None:
        self.compare_current(force_choose=True)

    def export_current_comparison(self) -> None:
        if not self.current_comparison:
            return
        default = self.current_comparison_path or str(self.data_dir / "exports" / "comparison.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Export comparison report", default, "Excel workbook (*.xlsx)")
        if path:
            try:
                export_comparison_xlsx(self.current_comparison, path)
            except Exception as error:
                QMessageBox.warning(self, "Export failed", str(error))

    def save_settings(self, settings: AppSettings) -> None:
        # Settings controls appearance/resources; retain Home page accuracy choices.
        settings.initial_prompt = self.settings.initial_prompt
        for key in ACCURACY_JOB_KEYS:
            setattr(settings, key, getattr(self.settings, key))
        self.settings = settings
        self.settings.save(self.settings_path)
        QApplication.instance().setStyleSheet(stylesheet(settings.theme))
        self.home_page.set_settings(settings)
        self.settings_page.set_settings(settings)
        QMessageBox.information(self, "Settings saved", f"{settings.theme.title()} theme applied. New jobs will use up to {settings.cpu_threads} CPU threads.")

    def _open_exports_folder(self) -> None:
        path = self.data_dir / "exports"
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _open_current_output(self) -> None:
        if self.current_transcript and self.current_transcript.excel_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.current_transcript.excel_path).parent)))
        else:
            self._open_exports_folder()

    def _open_source_media(self) -> None:
        if self.current_transcript and self.current_transcript.source_path and Path(self.current_transcript.source_path).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.current_transcript.source_path))
        else:
            QMessageBox.information(self, "Source media unavailable", "The original source media is not available at its recorded location.")

    def load_demo(self) -> None:
        from .demo import create_demo
        transcript, comparison, comparison_path = create_demo(self.data_dir)
        self.current_transcript = transcript
        self.current_comparison = comparison
        self.current_comparison_path = comparison_path
        self.transcript_page.set_transcript(transcript)
        self.compare_page.set_comparison(comparison)
        self.refresh_library()
        self.navigate("transcript")

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            answer = QMessageBox.question(self, "Transcription in progress", "Cancel the running transcription and close LocalScribe?")
            if answer == QMessageBox.StandardButton.Yes:
                self._cancelled = True
                self.process.kill()
                self.process.waitForFinished(3000)
                event.accept()
            else:
                event.ignore()
        else:
            event.accept()
