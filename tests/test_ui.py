import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from localscribe.main_window import MainWindow
from localscribe.settings import AppSettings


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application


def test_demo_result_editing_and_theme_switch(app, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    window = MainWindow(tmp_path)
    window.load_demo()
    assert window.transcript_page.table.rowCount() == 11
    assert window.current_comparison.metrics["matched"] == 11
    assert window.transcript_page.table.columnCount() == 5
    assert window.transcript_page.table.item(0, 3).text() == "Speaker 1"
    window.transcript_page.table.item(0, 4).setText("This now makes sense.")
    segments = window.transcript_page.edited_segments()
    assert segments[0].text == "This now makes sense."
    assert segments[0].speaker == "Speaker 1"
    window.save_transcript_edits(segments)
    assert "This now makes sense" in window.current_transcript.text
    assert window.current_transcript.segments[0].speaker == "Speaker 1"

    window.compare_page.set_comparison(window.current_comparison)
    window.compare_page.search.setText("Speaker 2")
    visible = [row for row in range(window.compare_page.table.rowCount()) if not window.compare_page.table.isRowHidden(row)]
    assert len(visible) == 7
    window.compare_page.search.clear()

    window.settings.beam_size = 8
    window.settings.speaker_profile = "cautious"
    dark = AppSettings(theme="dark", guardrail="strict", model="small")
    window.save_settings(dark)
    assert window.settings.theme == "dark"
    assert "#10151C" in app.styleSheet()
    assert "QDoubleSpinBox" in app.styleSheet()
    assert window.settings.cpu_threads <= 2
    assert window.settings.beam_size == 8
    assert window.settings.speaker_profile == "cautious"
    assert window.settings.speaker_detection
    window.close()


def test_reset_restores_all_transcription_defaults_without_clearing_files(app, tmp_path):
    window = MainWindow(tmp_path)
    media = tmp_path / "input.wav"
    reference = tmp_path / "reference.xlsx"
    media.write_bytes(b"media")
    reference.write_bytes(b"reference")
    window.home_page.media_zone.set_path(str(media))
    window.home_page.reference_zone.set_path(str(reference))
    window.home_page.set_settings(AppSettings(
        model="large-v3", language="tr", initial_prompt="Custom names", beam_size=9, best_of=2,
        temperature_fallback="0.1,0.3", condition_on_previous_text=False, word_timestamps=False,
        compression_ratio_threshold=3.0, logprob_threshold=-2.0, no_speech_threshold=0.4,
        speaker_detection=False, speaker_profile="flexible", speaker_min_duration=2.0, speaker_batch_size=16,
    ))
    window.home_page.translate_check.setChecked(True)

    window.home_page.reset_button.click()
    defaults = AppSettings()
    assert window.home_page.model_combo.currentData() == defaults.model
    assert window.home_page.language_combo.currentData() == defaults.language
    assert window.home_page.vocabulary_edit.text() == ""
    assert not window.home_page.translate_check.isChecked()
    assert window.home_page.beam_spin.value() == defaults.beam_size
    assert window.home_page.best_of_spin.value() == defaults.best_of
    assert window.home_page.temperature_edit.text() == defaults.temperature_fallback
    assert window.home_page.context_check.isChecked() == defaults.condition_on_previous_text
    assert window.home_page.word_timestamps_check.isChecked() == defaults.word_timestamps
    assert window.home_page.compression_spin.value() == defaults.compression_ratio_threshold
    assert window.home_page.logprob_spin.value() == defaults.logprob_threshold
    assert window.home_page.no_speech_spin.value() == defaults.no_speech_threshold
    assert window.home_page.speaker_check.isChecked() == defaults.speaker_detection
    assert window.home_page.speaker_profile_combo.currentData() == defaults.speaker_profile
    assert window.home_page.speaker_min_spin.value() == defaults.speaker_min_duration
    assert window.home_page.speaker_batch_spin.value() == defaults.speaker_batch_size
    assert window.home_page.speaker_profile_combo.isEnabled()
    assert window.home_page.media_zone.path == str(media)
    assert window.home_page.reference_zone.path == str(reference)

    jobs = []
    window.home_page.transcribe_requested.disconnect()
    window.home_page.transcribe_requested.connect(jobs.append)
    window.home_page._request_transcription()
    assert jobs[0]["beam_size"] == defaults.beam_size
    assert jobs[0]["speaker_profile"] == defaults.speaker_profile
    assert jobs[0]["source_path"] == str(media)
    assert jobs[0]["reference_path"] == str(reference)

    window.home_page.beam_spin.setValue(7)
    window.home_page.speaker_profile_combo.setCurrentIndex(window.home_page.speaker_profile_combo.findData("cautious"))
    window.home_page._request_transcription()
    assert jobs[1]["beam_size"] == 7
    assert jobs[1]["speaker_profile"] == "cautious"
    window.close()


def test_invalid_temperature_is_rejected_before_starting_worker(app, tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args) or QMessageBox.StandardButton.Ok)
    window = MainWindow(tmp_path)
    source = tmp_path / "input.wav"
    source.write_bytes(b"media")
    window.start_transcription({
        "source_path": str(source), "model": "tiny", "language": "auto",
        "temperature_fallback": "0.0,invalid",
    })
    assert window.process is None
    assert warnings
    assert not window.settings_path.exists()
    window.close()
