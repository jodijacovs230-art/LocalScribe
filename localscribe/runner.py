"""Transcription worker lifecycle: start, protocol parsing, cancellation, and cleanup.

The GUI owns exactly one `WorkerRunner`. Every exit path (normal completion,
failure, cancellation, failure to start) ends in a single idempotent
`_finish()` call that resets state, removes the per-job work folder, and emits
`finished` once with a `WorkerOutcome`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4
import json
import os
import shutil
import sys

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from .protocol import CANCELLED_EXIT_CODE, EVENT_PREFIX

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CANCEL_GRACE_MS = 1500


@dataclass
class WorkerOutcome:
    status: str  # "succeeded", "failed", or "cancelled"
    result: dict | None = None
    committed_transcript_path: str = ""
    error: str = ""
    stderr_tail: str = ""
    warnings: list[str] = field(default_factory=list)


def jobs_root(data_dir: Path) -> Path:
    return data_dir / "jobs"


def sweep_abandoned_jobs(data_dir: Path) -> int:
    """Remove job folders left by a crash. Only call while holding the data-dir lock."""
    root = jobs_root(data_dir)
    removed = 0
    if not root.is_dir():
        return removed
    for entry in root.iterdir():
        try:
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()
            removed += 1
        except OSError:
            continue
    return removed


class _WindowsJob:
    """Windows Job Object that kills the worker and all its children (e.g. FFmpeg)
    when terminated or when the GUI process exits for any reason."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class BASIC(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
            )]

        class EXTENDED(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BASIC), ("IoInfo", IO),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32 = kernel32
        self._ctypes = ctypes
        self.handle = kernel32.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError(ctypes.get_last_error(), "CreateJobObject failed")
        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            error = ctypes.get_last_error()
            self.close()
            raise OSError(error, "SetInformationJobObject failed")

    def assign(self, pid: int) -> None:
        process = self._kernel32.OpenProcess(0x0100 | 0x0001, False, pid)  # SET_QUOTA | TERMINATE
        if not process:
            raise OSError(self._ctypes.get_last_error(), "OpenProcess failed")
        try:
            if not self._kernel32.AssignProcessToJobObject(self.handle, process):
                raise OSError(self._ctypes.get_last_error(), "AssignProcessToJobObject failed")
        finally:
            self._kernel32.CloseHandle(process)

    def terminate(self) -> None:
        if self.handle:
            self._kernel32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        if self.handle:
            self._kernel32.CloseHandle(self.handle)
            self.handle = None


class WorkerRunner(QObject):
    progress = Signal(int, str)
    notice = Signal(str)
    finished = Signal(object)  # WorkerOutcome

    IDLE, STARTING, RUNNING, CANCELLING = "idle", "starting", "running", "cancelling"

    def __init__(self, data_dir: Path, parent: QObject | None = None):
        super().__init__(parent)
        self.data_dir = data_dir
        self.state = self.IDLE
        self.process: QProcess | None = None
        self.work_dir: Path | None = None
        self.job_file: Path | None = None
        self._cancel_file: Path | None = None
        self._job_object: _WindowsJob | None = None
        self._reset_buffers()

    def _reset_buffers(self) -> None:
        self._stdout_buffer = ""
        self._stderr = ""
        self._worker_error = ""
        self._result: dict | None = None
        self._committed_path = ""
        self._cancelled = False
        self._finished_once = False

    @property
    def is_active(self) -> bool:
        return self.state != self.IDLE

    # ----------------------------------------------------------------- start
    def start(self, job: dict) -> None:
        if self.is_active:
            raise RuntimeError("A transcription job is already running.")
        self._reset_buffers()
        token = f"{str(job.get('job_id', 'job'))[:12]}-{uuid4().hex[:8]}"
        self.work_dir = jobs_root(self.data_dir) / token
        self.work_dir.mkdir(parents=True, exist_ok=False)
        self.job_file = self.work_dir / "job.json"
        self._cancel_file = self.work_dir / "cancel.request"
        job = dict(job, work_dir=str(self.work_dir), cancel_file=str(self._cancel_file))
        self.job_file.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")

        process = QProcess(self)
        self.process = process
        # A pythonw-hosted GUI still needs a pipe-capable Python worker.
        executable = Path(sys.executable)
        worker_python = executable.with_name("python.exe") if executable.name.casefold() == "pythonw.exe" else executable
        process.setProgram(str(worker_python if worker_python.exists() else sys.executable))
        process.setArguments(self.worker_arguments(self.job_file))
        process.setWorkingDirectory(str(PROJECT_ROOT))
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONUNBUFFERED", "1")
        process.setProcessEnvironment(environment)
        process.readyReadStandardOutput.connect(self._read_output)
        process.readyReadStandardError.connect(self._read_error)
        process.started.connect(self._on_started)
        process.errorOccurred.connect(self._on_error)
        process.finished.connect(self._on_finished)
        self.state = self.STARTING
        process.start()

    def worker_arguments(self, job_file: Path) -> list[str]:
        """Python arguments for the worker process (overridable for tests)."""
        return ["-m", "localscribe.worker", str(job_file)]

    def _on_started(self) -> None:
        if self.state == self.STARTING:
            self.state = self.RUNNING
        if os.name == "nt" and self.process is not None:
            try:
                self._job_object = _WindowsJob()
                self._job_object.assign(int(self.process.processId()))
            except OSError as error:
                if self._job_object:
                    self._job_object.close()
                self._job_object = None
                self._stderr += f"\nProcess-tree supervision unavailable: {error}"

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            detail = self.process.errorString() if self.process else ""
            self._finish(WorkerOutcome(
                status="cancelled" if self._cancelled else "failed",
                error=f"The local transcription worker could not be started. {detail}".strip(),
            ))
        # Other errors (crash, read/write) are followed by `finished`, handled there.

    # -------------------------------------------------------------- protocol
    def _read_output(self) -> None:
        if not self.process:
            return
        self._stdout_buffer += bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        while "\n" in self._stdout_buffer:
            line, self._stdout_buffer = self._stdout_buffer.split("\n", 1)
            self._handle_line(line.rstrip("\r"))

    def _handle_line(self, line: str) -> None:
        if not line.startswith(EVENT_PREFIX):
            return
        try:
            event = json.loads(line[len(EVENT_PREFIX):])
        except json.JSONDecodeError:
            return
        kind = event.get("event")
        if kind == "progress":
            self.progress.emit(int(event.get("percent", 0)), str(event.get("message", "Working…")))
        elif kind == "notice":
            self.notice.emit(str(event.get("message", "")))
        elif kind == "committed":
            self._committed_path = str(event.get("transcript_path", ""))
        elif kind == "error":
            self._worker_error = str(event.get("message", "Transcription failed."))
        elif kind == "result":
            self._result = event

    def _read_error(self) -> None:
        if self.process:
            chunk = bytes(self.process.readAllStandardError()).decode("utf-8", errors="replace")
            self._stderr = (self._stderr + chunk)[-16000:]

    def _on_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        self._read_output()
        if self._stdout_buffer.strip():
            self._handle_line(self._stdout_buffer.strip())
            self._stdout_buffer = ""
        self._read_error()
        if exit_code == 0 and self._result:
            outcome = WorkerOutcome(
                status="succeeded", result=self._result,
                committed_transcript_path=str(self._result.get("transcript_path", "")),
                warnings=[str(item) for item in self._result.get("warnings", [])],
            )
        elif self._cancelled or exit_code == CANCELLED_EXIT_CODE:
            outcome = WorkerOutcome(status="cancelled", committed_transcript_path=self._committed_path)
        else:
            outcome = WorkerOutcome(
                status="failed", committed_transcript_path=self._committed_path,
                error=self._worker_error or "The local transcription worker stopped unexpectedly.",
            )
        outcome.stderr_tail = self._stderr.strip()
        self._finish(outcome)

    # ---------------------------------------------------------------- cancel
    def cancel(self) -> None:
        """Ask the worker to stop at the next safe point, then force-stop the tree."""
        if not self.is_active or self.state == self.CANCELLING:
            return
        self._cancelled = True
        self.state = self.CANCELLING
        if self._cancel_file:
            try:
                self._cancel_file.write_text("cancel", encoding="utf-8")
            except OSError:
                pass
        QTimer.singleShot(CANCEL_GRACE_MS, self.force_stop)

    def force_stop(self) -> None:
        if self.process is None or self.process.state() == QProcess.ProcessState.NotRunning:
            return
        if self._job_object:
            self._job_object.terminate()
        else:
            self.process.kill()

    def shutdown(self, timeout_ms: int = 5000) -> None:
        """Synchronously stop everything (used when the window closes)."""
        if not self.is_active:
            return
        self._cancelled = True
        self.state = self.CANCELLING
        self.force_stop()
        if self.process is not None and self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.waitForFinished(timeout_ms)
        if self.is_active:
            self._finish(WorkerOutcome(status="cancelled", committed_transcript_path=self._committed_path))

    # --------------------------------------------------------------- cleanup
    def _finish(self, outcome: WorkerOutcome) -> None:
        if self._finished_once:
            return
        self._finished_once = True
        if self._job_object:
            # KILL_ON_JOB_CLOSE: closing the handle also stops any surviving child.
            self._job_object.close()
            self._job_object = None
        if self.work_dir is not None:
            shutil.rmtree(self.work_dir, ignore_errors=True)
        if self.process is not None:
            self.process.deleteLater()
        self.process = None
        self.work_dir = self.job_file = self._cancel_file = None
        self.state = self.IDLE
        self.finished.emit(outcome)
