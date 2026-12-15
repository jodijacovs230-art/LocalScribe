"""Main window and application controller."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import json

from PySide6.QtCore import QProcess, Qt, QUrl
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from .comparison import ComparisonResult, compare_transcript, load_excel_segments
from .exporters import ExportIssues, export_comparison_xlsx, export_srt, export_transcript_xlsx, export_txt
from .longform import checkpoint_file, job_fingerprint_options, load_checkpoint, make_job_id
from .models import Transcript, format_timecode
from .pages import ComparePage, HomePage, LibraryPage, SettingsPage, TranscriptPage
from .runner import PROJECT_ROOT, WorkerOutcome, WorkerRunner
from .settings import ACCURACY_JOB_KEYS, AppSettings, parse_temperature_fallback
from .theme import stylesheet
from .widgets import card

__all__ = ["MainWindow", "PROJECT_ROOT"]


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
        self.runner = WorkerRunner(self.data_dir, self)
        self.runner.progress.connect(lambda percent, message: self.home_page.set_progress(percent, message))
        self.runner.notice.connect(lambda message: self.home_page.set_progress(self.home_page.progress_bar.value(), message))
        self.runner.finished.connect(self._on_worker_finished)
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
        self.compare_page.rerun_requested.connect(lambda: self.compare_current())
        self.settings_page.settings_saved.connect(self.save_settings)

    @property
    def process(self) -> QProcess | None:
        return self.runner.process

    # ------------------------------------------------------- document state
    def _resolve_unsaved_edits(self, action: str) -> bool:
        """Save/Discard/Cancel before an action that would leave or bypass unsaved edits.

        Returns True when it is safe to continue.
        """
        if not self.transcript_page.is_dirty():
            return True
        title = self.current_transcript.title if self.current_transcript else "this transcript"
        answer = QMessageBox.question(
            self, "Unsaved changes",
            f"You have unsaved edits in “{title}”.\n\nSave them before {action}?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self.save_page_edits()
        if answer == QMessageBox.StandardButton.Discard:
            self.transcript_page.discard_changes()
            return True
        return False

    def _comparison_state(self) -> str:
        if not self.current_comparison or not self.current_transcript:
            return "current"
        if self.current_comparison.is_current_for(self.current_transcript):
            return "current"
        return "unverified" if self.current_comparison.transcript_revision is None else "outdated"

    def _show_export_issues(self, issues: ExportIssues, what: str) -> None:
        if issues:
            QMessageBox.warning(self, f"{what} exported with changes", "\n\n".join(issues.messages()))

    def navigate(self, name: str) -> None:
        if self.stack.currentWidget() is self.transcript_page and name != "transcript":
            if not self._resolve_unsaved_edits("leaving the transcript"):
                return
        if name == "compare":
            if self.current_comparison:
                self.compare_page.set_comparison(self.current_comparison, self._comparison_state())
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
        if self.runner.is_active:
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
        if reference:
            # Fail before hours of transcription rather than after it.
            try:
                load_excel_segments(reference)
            except Exception as error:
                QMessageBox.warning(
                    self, "Reference workbook cannot be read",
                    f"“{Path(reference).name}” could not be used as a comparison reference:\n\n{error}\n\n"
                    "Choose a different workbook, or remove the reference to transcribe without comparing.",
                )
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
        if self.stack.currentWidget() is not self.home_page:
            return  # The user chose to keep editing unsaved changes.
        job.update({"data_dir": str(self.data_dir), "settings": asdict(self.settings)})
        self.home_page.set_running(True)
        self.home_page.set_progress(2, "Preparing full-duration local transcription…")
        try:
            self.runner.start(job)
        except Exception as error:
            self.home_page.set_running(False)
            QMessageBox.critical(self, "Transcription could not start", str(error))

    def _on_worker_finished(self, outcome: WorkerOutcome) -> None:
        self.home_page.set_running(False)
        if outcome.committed_transcript_path:
            self.refresh_library()
        if outcome.status == "cancelled":
            return
        if outcome.status == "failed" and not outcome.committed_transcript_path:
            detail = outcome.error
            if outcome.stderr_tail:
                detail += "\n\n" + outcome.stderr_tail.splitlines()[-1]
            QMessageBox.critical(self, "Transcription could not finish", detail)
            return
        # The transcript was committed, even if a later optional stage failed.
        warnings = list(outcome.warnings)
        if outcome.status == "failed":
            warnings.insert(0, f"The transcript was saved, but a later step failed: {outcome.error}")
        if self.transcript_page.is_dirty():
            # Never replace a document that has unsaved edits.
            QMessageBox.information(
                self, "Transcription complete",
                "The new transcript is saved in Recent files. Your unsaved edits are still open."
                + ("\n\n" + "\n\n".join(warnings) if warnings else ""),
            )
            return
        result = outcome.result or {}
        try:
            transcript = Transcript.load(outcome.committed_transcript_path)
        except Exception as error:
            QMessageBox.critical(self, "Transcript saved but not opened", f"The transcript was created but could not be opened: {error}")
            return
        self.current_transcript = transcript
        comparison_json = result.get("comparison_json_path", "")
        try:
            self.current_comparison = ComparisonResult.load(comparison_json) if comparison_json else None
        except Exception as error:
            self.current_comparison = None
            warnings.append(f"The comparison report could not be opened: {error}")
        self.current_comparison_path = result.get("comparison_path", "")
        self.transcript_page.set_transcript(transcript)
        self.navigate("transcript")
        if warnings:
            QMessageBox.warning(self, "Transcription finished with warnings", "\n\n".join(warnings))
        if not transcript.segments:
            QMessageBox.information(self, "No speech detected", "Whisper finished but did not detect speech. Try a different model or check the audio track.")

    def cancel_transcription(self) -> None:
        if self.runner.is_active:
            self.home_page.progress_label.setText("Cancelling local job… completed chunks stay saved for resuming.")
            self.runner.cancel()

    def open_transcript(self, path: str) -> None:
        if not self._resolve_unsaved_edits("opening another transcript"):
            return
        try:
            transcript = Transcript.load(path)
        except Exception as error:
            QMessageBox.warning(self, "Cannot open transcript", str(error))
            return
        self.current_transcript = transcript
        comparison_path = self.data_dir / "comparisons" / f"{Path(path).stem}_comparison.json"
        try:
            self.current_comparison = ComparisonResult.load(comparison_path) if comparison_path.exists() else None
        except (OSError, ValueError, KeyError, TypeError):
            self.current_comparison = None
        self.current_comparison_path = str(self.data_dir / "exports" / f"{Path(path).stem}_comparison.xlsx") if self.current_comparison else ""
        self.transcript_page.set_transcript(transcript)
        self.navigate("transcript")

    def _show_current_transcript(self) -> None:
        if self.current_transcript:
            self.transcript_page.set_transcript(self.current_transcript)
            self.navigate("transcript")
        else:
            self.navigate("library")

    def save_page_edits(self) -> bool:
        try:
            segments = self.transcript_page.edited_segments()
        except ValueError as error:
            self.transcript_page.saved_label.setText("●  Unsaved changes")
            QMessageBox.warning(self, "Check the transcript", str(error))
            return False
        return self.save_transcript_edits(segments)

    def save_transcript_edits(self, segments: list) -> bool:
        """Commit an edited cue list as a new transcript revision. Returns True on success."""
        transcript = self.current_transcript
        if not transcript:
            return False
        previous_segments, previous_revision = transcript.segments, transcript.revision
        for index, segment in enumerate(segments, start=1):
            segment.id = index
        transcript.segments = list(segments)
        transcript.revision += 1
        json_path = transcript.json_path or str(self.data_dir / "library" / f"{transcript.id}.json")
        try:
            transcript.save(json_path)
        except Exception as error:
            transcript.segments, transcript.revision = previous_segments, previous_revision
            QMessageBox.warning(self, "Could not save changes", str(error))
            return False
        # The JSON is the authoritative document; the workbook is a derived copy.
        issues = ExportIssues()
        excel_path = transcript.excel_path or str(self.data_dir / "exports" / f"{transcript.id}_transcript.xlsx")
        try:
            export_transcript_xlsx(transcript, excel_path, issues)
            if transcript.excel_path != excel_path:
                transcript.excel_path = excel_path
                transcript.save(json_path)
        except Exception as error:
            QMessageBox.warning(self, "Changes saved; Excel not updated", f"Your changes are saved, but the Excel file could not be updated:\n\n{error}")
        self.transcript_page.set_transcript(transcript, keep_view=True)
        self._show_export_issues(issues, "Excel transcript")
        self.refresh_library()
        return True

    def export_current_transcript(self, extension: str) -> None:
        if not self._resolve_unsaved_edits("exporting"):
            return
        transcript = self.current_transcript
        if not transcript:
            return
        default = Path(transcript.excel_path) if extension == "xlsx" and transcript.excel_path else self.data_dir / "exports" / f"{transcript.title}.{extension}"
        filters = {"xlsx": "Excel workbook (*.xlsx)", "srt": "SRT subtitles (*.srt)", "vtt": "WebVTT captions (*.vtt)", "txt": "Text file (*.txt)", "json": "JSON transcript (*.json)"}
        path, _ = QFileDialog.getSaveFileName(self, f"Export {extension.upper()}", str(default), filters[extension])
        if not path:
            return
        issues = ExportIssues()
        try:
            if extension == "xlsx":
                export_transcript_xlsx(transcript, path, issues)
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
            self._show_export_issues(issues, "Excel transcript")
        except Exception as error:
            QMessageBox.warning(self, "Export failed", str(error))

    def compare_current(self, force_choose: bool = False) -> None:
        if not self._resolve_unsaved_edits("comparing"):
            return
        if not self.current_transcript:
            return
        reference_path = "" if force_choose else self.current_transcript.reference_path
        if not reference_path or not Path(reference_path).is_file():
            reference_path, _ = QFileDialog.getOpenFileName(self, "Choose reference Excel workbook", "", "Excel workbooks (*.xlsx *.xlsm *.xltx *.xltm)")
            if not reference_path:
                return
        issues = ExportIssues()
        export_error = ""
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
            try:
                export_comparison_xlsx(comparison, self.current_comparison_path, issues)
            except Exception as error:
                export_error = str(error)
        except Exception as error:
            QMessageBox.warning(self, "Comparison failed", str(error))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.compare_page.set_comparison(comparison, self._comparison_state())
        self.navigate("compare")
        if export_error:
            QMessageBox.warning(self, "Comparison workbook not updated", f"The comparison is shown, but its Excel report could not be written:\n\n{export_error}")
        self._show_export_issues(issues, "Comparison report")

    def _choose_new_reference(self) -> None:
        self.compare_current(force_choose=True)

    def export_current_comparison(self) -> None:
        if not self.current_comparison:
            return
        if self._comparison_state() == "outdated":
            answer = QMessageBox.question(
                self, "Comparison is out of date",
                "This comparison was made before your latest transcript edits. Re-run it now before exporting?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            self.compare_current()
            if self._comparison_state() == "outdated":
                return
        default = self.current_comparison_path or str(self.data_dir / "exports" / "comparison.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Export comparison report", default, "Excel workbook (*.xlsx)")
        if path:
            issues = ExportIssues()
            try:
                export_comparison_xlsx(self.current_comparison, path, issues)
                self._show_export_issues(issues, "Comparison report")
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
        if not self._resolve_unsaved_edits("opening the demo"):
            return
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
        if not self._resolve_unsaved_edits("closing LocalScribe"):
            event.ignore()
            return
        if self.runner.is_active:
            answer = QMessageBox.question(self, "Transcription in progress", "Cancel the running transcription and close LocalScribe?\n\nCompleted chunks stay saved for resuming.")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.runner.shutdown()
        event.accept()
