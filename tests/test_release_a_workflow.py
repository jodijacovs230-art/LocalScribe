"""Release A regressions: one authoritative document, worker lifecycle, partial success."""
import ctypes
import json
import os
import sys
import time
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from openpyxl import load_workbook
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from localscribe.main_window import MainWindow
from localscribe.runner import WorkerRunner, sweep_abandoned_jobs

Button = QMessageBox.StandardButton


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: Button.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: Button.Ok)
    win = MainWindow(tmp_path)
    win.load_demo()
    yield win
    win.transcript_page._dirty = False
    win.runner.shutdown(2000)
    win.close()


def answer_question(monkeypatch, button):
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: asked.append(args[2]) or button)
    return asked


def wait_until(app, condition, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.02)
    return False


# ------------------------------------------------------------ P1-01 document
def test_export_after_unsaved_edit_contains_the_edit(window, tmp_path, monkeypatch):
    asked = answer_question(monkeypatch, Button.Save)
    target = tmp_path / "exported.xlsx"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(target), ""))
    window.transcript_page.table.item(0, 4).setText("Unsaved edit")
    assert window.transcript_page.is_dirty()
    window.export_current_transcript("xlsx")
    assert asked, "the user must be asked about unsaved edits"
    workbook = load_workbook(target)
    assert workbook["Transcript"]["E2"].value == "Unsaved edit"
    workbook.close()
    assert not window.transcript_page.is_dirty()


def test_cancelling_navigation_preserves_edits(window, monkeypatch):
    answer_question(monkeypatch, Button.Cancel)
    window.transcript_page.table.item(1, 4).setText("Keep me")
    window.navigate("library")
    assert window.stack.currentWidget() is window.transcript_page
    assert window.transcript_page.is_dirty()
    assert window.transcript_page.table.item(1, 4).text() == "Keep me"


def test_discard_restores_saved_document(window, monkeypatch):
    answer_question(monkeypatch, Button.Discard)
    original = window.current_transcript.segments[1].text
    window.transcript_page.table.item(1, 4).setText("Throw away")
    window.navigate("library")
    assert window.stack.currentWidget() is window.library_page
    assert window.current_transcript.segments[1].text == original
    assert not window.transcript_page.is_dirty()


def test_delete_middle_cue_then_save_twice_keeps_metadata(window):
    before = [(s.uid, s.speaker, s.text) for s in window.current_transcript.segments]
    page = window.transcript_page
    page.table.setCurrentCell(4, 4)
    page.table.selectRow(4)
    assert page.delete_selected_cues() == 1
    assert window.save_transcript_edits(page.edited_segments())
    expected = before[:4] + before[5:]
    assert [(s.uid, s.speaker, s.text) for s in window.current_transcript.segments] == expected
    assert [s.id for s in window.current_transcript.segments] == list(range(1, len(expected) + 1))
    # A second save after the table was rebuilt must not raise or shift metadata.
    page.table.item(6, 3).setText("Narrator")
    assert window.save_transcript_edits(page.edited_segments())
    after = window.current_transcript.segments
    assert after[6].speaker == "Narrator" and after[6].uid == expected[6][0]
    assert after[7].speaker == expected[7][1]
    assert window.current_transcript.revision == 2


def test_blank_text_is_rejected_not_silently_deleted(window, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args[2]) or Button.Ok)
    count = len(window.current_transcript.segments)
    window.transcript_page.table.item(2, 4).setText("   ")
    assert not window.save_page_edits()
    assert "Delete cue" in warnings[0]
    assert len(window.current_transcript.segments) == count
    assert window.transcript_page.is_dirty()


def test_edits_mark_existing_comparison_outdated(window, monkeypatch):
    assert window._comparison_state() == "current"
    window.transcript_page.table.item(0, 4).setText("A new line")
    assert window.save_page_edits()
    assert window._comparison_state() == "outdated"
    window.navigate("compare")
    assert window.compare_page.stale_widget.isVisibleTo(window.compare_page)
    # Re-running brings it back to current.
    window.compare_current()
    assert window._comparison_state() == "current"
    assert not window.compare_page.stale_widget.isVisibleTo(window.compare_page)


# ------------------------------------------------------- P1-05 worker runner
def test_failed_worker_start_resets_controls_and_cleans_job(app, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: errors.append(args[2]) or Button.Ok)
    monkeypatch.setattr("localscribe.runner.sys.executable", str(tmp_path / "missing" / "python.exe"))
    window = MainWindow(tmp_path)
    source = tmp_path / "input.wav"
    source.write_bytes(b"media")
    window.start_transcription({"source_path": str(source), "model": "tiny", "language": "auto"})
    assert wait_until(app, lambda: not window.runner.is_active)
    assert window.home_page.transcribe_button.isEnabled()
    assert not window.home_page.progress_card.isVisibleTo(window.home_page)
    assert errors and "could not be started" in errors[0]
    assert not any((tmp_path / "jobs").iterdir())
    window.close()


def test_invalid_reference_is_rejected_before_starting(app, tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args[1]) or Button.Ok)
    window = MainWindow(tmp_path)
    source = tmp_path / "input.wav"
    source.write_bytes(b"media")
    reference = tmp_path / "broken.xlsx"
    reference.write_bytes(b"not a zip")
    window.start_transcription({"source_path": str(source), "reference_path": str(reference), "model": "tiny", "language": "auto"})
    assert window.process is None and not window.runner.is_active
    assert warnings == ["Reference workbook cannot be read"]
    window.close()


def process_alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
    kernel32.CloseHandle(ctypes.c_void_p(handle))
    return code.value == 259  # STILL_ACTIVE


FAKE_WORKER = r"""
import json, subprocess, sys, time
from pathlib import Path
job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
cooperative = job["cooperative"]
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
(Path(job["work_dir"]) / "scratch.wav").write_bytes(b"audio")
Path(job["pid_file"]).write_text(str(child.pid))
print("LOCALSCRIBE_EVENT " + json.dumps({"event": "progress", "percent": 20, "message": "working"}), flush=True)
for _ in range(1200):
    if cooperative and Path(job["cancel_file"]).exists():
        child.kill()
        sys.exit(3)
    time.sleep(0.1)
"""


@pytest.mark.parametrize("cooperative", [True, False])
def test_cancel_stops_worker_tree_and_removes_temp_audio(app, tmp_path, cooperative):
    script = tmp_path / "fake_worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    runner = WorkerRunner(tmp_path)
    runner.worker_arguments = lambda job_file: [str(script), str(job_file)]
    outcomes, progress = [], []
    runner.finished.connect(outcomes.append)
    runner.progress.connect(lambda percent, message: progress.append(percent))
    pid_file = tmp_path / "child.pid"
    runner.start({"job_id": "test", "cooperative": cooperative, "pid_file": str(pid_file)})
    work_dir = runner.work_dir
    assert wait_until(app, pid_file.exists)
    assert wait_until(app, lambda: progress == [20])
    child_pid = int(pid_file.read_text())
    assert process_alive(child_pid)
    runner.cancel()
    assert wait_until(app, lambda: bool(outcomes), timeout=15)
    assert outcomes[0].status == "cancelled"
    assert wait_until(app, lambda: not process_alive(child_pid), timeout=5), "child process survived cancellation"
    assert not work_dir.exists(), "temporary job audio was left behind"
    assert not runner.is_active


def test_runner_parses_committed_partial_failure(app, tmp_path):
    script = tmp_path / "partial.py"
    script.write_text(
        "import json,sys\n"
        "print('LOCALSCRIBE_EVENT ' + json.dumps({'event': 'committed', 'transcript_path': 'saved.json'}), flush=True)\n"
        "print('LOCALSCRIBE_EVENT ' + json.dumps({'event': 'error', 'message': 'disk full'}), flush=True)\n"
        "sys.exit(1)\n", encoding="utf-8",
    )
    runner = WorkerRunner(tmp_path)
    runner.worker_arguments = lambda job_file: [str(script), str(job_file)]
    outcomes = []
    runner.finished.connect(outcomes.append)
    runner.start({"job_id": "partial"})
    assert wait_until(app, lambda: bool(outcomes))
    assert outcomes[0].status == "failed"
    assert outcomes[0].committed_transcript_path == "saved.json"
    assert outcomes[0].error == "disk full"


def test_second_process_cannot_take_the_data_folder_lock(tmp_path):
    import subprocess
    from localscribe.app import acquire_data_dir_lock
    from localscribe.runner import PROJECT_ROOT
    probe = [sys.executable, "-c", (
        "import sys; from pathlib import Path; from localscribe.app import acquire_data_dir_lock; "
        "print(acquire_data_dir_lock(Path(sys.argv[1])) is not None)"
    ), str(tmp_path)]
    lock = acquire_data_dir_lock(tmp_path)
    assert lock is not None
    held = subprocess.run(probe, cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=60)
    assert held.stdout.strip() == "False", held.stderr
    lock.unlock()
    released = subprocess.run(probe, cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=60)
    assert released.stdout.strip() == "True", released.stderr


def test_sweep_removes_abandoned_job_folders(tmp_path):
    abandoned = tmp_path / "jobs" / "old-job"
    abandoned.mkdir(parents=True)
    (abandoned / "current-chunk.wav").write_bytes(b"x")
    (tmp_path / "jobs" / "current-job.json").write_text("{}")
    assert sweep_abandoned_jobs(tmp_path) == 2
    assert not any((tmp_path / "jobs").iterdir())


# --------------------------------------------- P1-05 worker partial success
class _FakeModel:
    def transcribe(self, path, **options):
        return {"language": "en", "segments": [{"start": 0.1, "end": 0.9, "text": "hello there"}]}


@pytest.fixture
def stub_worker(tmp_path, monkeypatch):
    import types
    import shutil
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("FFmpeg/FFprobe are required for the worker integration test")
    monkeypatch.setitem(sys.modules, "whisper", types.SimpleNamespace(load_model=lambda *args, **kwargs: _FakeModel()))
    media = tmp_path / "silence.wav"
    with wave.open(str(media), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 16000)
    events = []
    import localscribe.worker as worker
    monkeypatch.setattr(worker, "emit", lambda event, **payload: events.append((event, payload)))
    return worker, media, events


def worker_job(tmp_path, media, **extra):
    return {
        "source_path": str(media), "model": "tiny", "language": "en", "data_dir": str(tmp_path / "data"),
        "settings": {"speaker_detection": False, "use_gpu": False}, "speaker_detection": False, **extra,
    }


def test_bad_reference_does_not_hide_committed_transcript(tmp_path, stub_worker):
    worker, media, events = stub_worker
    reference = tmp_path / "broken.xlsx"
    reference.write_bytes(b"not a workbook")
    result = worker.transcribe_job(worker_job(tmp_path, media, reference_path=str(reference)))
    assert Path(result["transcript_path"]).is_file()
    assert result["excel_path"] and Path(result["excel_path"]).is_file()
    assert result["comparison_path"] == "" and result["comparison_json_path"] == ""
    assert any("comparison" in warning for warning in result["warnings"])
    assert ("committed", {"transcript_path": result["transcript_path"]}) in events
    assert not list((tmp_path / "data" / "checkpoints").glob("*.json"))


def test_retried_finalization_reuses_transcript_identity(tmp_path, stub_worker):
    from localscribe.longform import build_chunks, checkpoint_file, job_fingerprint_options, make_job_id, save_checkpoint
    from localscribe.models import Segment
    worker, media, _ = stub_worker
    job = worker_job(tmp_path, media)
    job_id = make_job_id(media, "tiny", "en", "transcribe", "", job_fingerprint_options(job))
    job["job_id"] = job_id
    data_dir = Path(job["data_dir"])
    chunks = build_chunks(1.0)
    for _ in range(2):  # e.g. a crash after commit but before the checkpoint was removed
        save_checkpoint(checkpoint_file(data_dir, job_id), job_id, 1.0, chunks, len(chunks),
                        [Segment(1, 0.1, 0.9, "hello there")], "en", transcript_id="fixedid00001")
        result = worker.transcribe_job(dict(job))
        assert "fixedid00001" in result["transcript_path"]
    assert len(list((data_dir / "library").glob("*.json"))) == 1


@pytest.mark.parametrize("capability, arches, usable", [
    ((6, 1), ["sm_50", "sm_60", "sm_70", "sm_75", "sm_80", "sm_86", "sm_90"], True),   # GTX 1050 Ti, cu126
    ((6, 1), ["sm_75", "sm_80", "sm_86", "sm_90", "sm_100", "sm_120"], False),           # GTX 1050 Ti, CUDA 13
    ((8, 9), ["sm_50", "sm_60", "sm_70", "sm_75", "sm_80", "sm_86", "sm_90"], True),   # RTX 4090 via sm_86
    ((12, 0), ["sm_50", "sm_60", "sm_70", "sm_75", "sm_80", "sm_86", "sm_90"], False),  # Blackwell on cu126
    ((12, 0), ["sm_90", "compute_90"], True),                                            # PTX fallback
])
def test_cuda_support_checks_kernel_compatibility(capability, arches, usable):
    import types
    from localscribe.worker import cuda_support
    cuda = types.SimpleNamespace(
        is_available=lambda: True, get_device_capability=lambda index: capability,
        get_arch_list=lambda: arches, get_device_name=lambda index: "GPU",
    )
    ok, reason = cuda_support(types.SimpleNamespace(cuda=cuda))
    assert ok is usable
    assert bool(reason) is (not usable)


def test_worker_honours_cancel_request(tmp_path, stub_worker):
    worker, media, _ = stub_worker
    cancel_file = tmp_path / "cancel.request"
    cancel_file.write_text("cancel")
    with pytest.raises(worker.JobCancelled):
        worker.transcribe_job(worker_job(tmp_path, media, cancel_file=str(cancel_file)))
