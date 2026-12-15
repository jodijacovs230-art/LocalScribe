"""Persistent application settings and resource guardrails."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
import ctypes
import json
import os


MODEL_INFO = {
    "tiny": {"label": "Tiny · fastest", "ram_gb": 0.5, "rank": 0},
    "base": {"label": "Base · balanced", "ram_gb": 0.8, "rank": 1},
    "small": {"label": "Small · accurate", "ram_gb": 2.0, "rank": 2},
    "medium": {"label": "Medium · high accuracy", "ram_gb": 5.0, "rank": 3},
    "turbo": {"label": "Turbo · fast, large", "ram_gb": 6.0, "rank": 4},
    "large-v3": {"label": "Large v3 · best accuracy", "ram_gb": 8.0, "rank": 5},
}

ACCURACY_JOB_KEYS = (
    "beam_size", "best_of", "temperature_fallback", "condition_on_previous_text",
    "word_timestamps", "compression_ratio_threshold", "logprob_threshold",
    "no_speech_threshold", "speaker_detection", "speaker_profile",
    "speaker_min_duration", "speaker_batch_size",
)


def parse_temperature_fallback(value: Any) -> tuple[float, ...]:
    """Validate Whisper's ordered decoding temperatures before a job starts."""
    if isinstance(value, (tuple, list)):
        temperatures = tuple(float(item) for item in value)
    else:
        text = str(value).strip()
        temperatures = tuple(float(item.strip()) for item in text.split(",") if item.strip()) if text else (0.0,)
    if not temperatures or any(item < 0 or item > 1.5 for item in temperatures):
        raise ValueError("Temperature fallback must contain values from 0.0 to 1.5, separated by commas.")
    return temperatures


GUARDRAILS = {
    "off": {"label": "Off", "max_rank": 5, "memory_percent": 100},
    "relaxed": {"label": "Relaxed", "max_rank": 5, "memory_percent": 85},
    "balanced": {"label": "Balanced", "max_rank": 3, "memory_percent": 75},
    "strict": {"label": "Strict", "max_rank": 2, "memory_percent": 55},
    "custom": {"label": "Custom", "max_rank": 5, "memory_percent": 80},
}


def memory_status() -> tuple[int, int]:
    """Return (total, available) physical memory in bytes."""
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong), ("memory_load", ctypes.c_ulong),
                ("total_physical", ctypes.c_ulonglong), ("available_physical", ctypes.c_ulonglong),
                ("total_page_file", ctypes.c_ulonglong), ("available_page_file", ctypes.c_ulonglong),
                ("total_virtual", ctypes.c_ulonglong), ("available_virtual", ctypes.c_ulonglong),
                ("available_extended_virtual", ctypes.c_ulonglong),
            ]
        status = MemoryStatus()
        status.length = ctypes.sizeof(MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.total_physical), int(status.available_physical)
    # Portable fallback; the worker still checks model compatibility explicitly.
    return 0, 0


@dataclass
class AppSettings:
    theme: str = "light"
    guardrail: str = "balanced"
    custom_threads: int = 4
    memory_percent: int = 75
    use_gpu: bool = True
    model: str = "base"
    language: str = "auto"
    initial_prompt: str = ""
    beam_size: int = 5
    best_of: int = 5
    temperature_fallback: str = "0.0,0.2,0.4,0.6,0.8,1.0"
    condition_on_previous_text: bool = True
    word_timestamps: bool = True
    compression_ratio_threshold: float = 2.4
    logprob_threshold: float = -1.0
    no_speech_threshold: float = 0.6
    speaker_detection: bool = True
    speaker_profile: str = "balanced"
    speaker_min_duration: float = 0.8
    speaker_batch_size: int = 8

    @classmethod
    def load(cls, path: str | Path) -> "AppSettings":
        source = Path(path)
        if not source.exists():
            return cls()
        try:
            data = json.loads(source.read_text(encoding="utf-8"))
            settings = cls(**{key: value for key, value in data.items() if key in cls.__dataclass_fields__})
            settings.validate()
            return settings
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return cls()

    def validate(self) -> None:
        if self.theme not in {"light", "dark"}:
            self.theme = "light"
        if self.guardrail not in GUARDRAILS:
            self.guardrail = "balanced"
        if self.model not in MODEL_INFO:
            self.model = "base"
        self.custom_threads = max(1, min(int(self.custom_threads), os.cpu_count() or 1))
        self.memory_percent = max(25, min(int(self.memory_percent), 95))
        self.beam_size = max(1, min(int(self.beam_size), 10))
        self.best_of = max(1, min(int(self.best_of), 10))
        parse_temperature_fallback(self.temperature_fallback)
        self.compression_ratio_threshold = max(1.0, min(float(self.compression_ratio_threshold), 5.0))
        self.logprob_threshold = max(-5.0, min(float(self.logprob_threshold), 0.0))
        self.no_speech_threshold = max(0.0, min(float(self.no_speech_threshold), 1.0))
        if self.speaker_profile not in {"cautious", "balanced", "flexible"}:
            self.speaker_profile = "balanced"
        self.speaker_min_duration = max(0.4, min(float(self.speaker_min_duration), 3.0))
        self.speaker_batch_size = max(1, min(int(self.speaker_batch_size), 32))

    def save(self, path: str | Path) -> None:
        self.validate()
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    @property
    def cpu_threads(self) -> int:
        processors = os.cpu_count() or 1
        if self.guardrail == "strict":
            return min(2, processors)
        if self.guardrail == "balanced":
            return min(4, processors)
        if self.guardrail == "relaxed":
            return min(8, processors)
        if self.guardrail == "custom":
            return self.custom_threads
        return processors

    @property
    def memory_limit_percent(self) -> int:
        if self.guardrail == "custom":
            return self.memory_percent
        return int(GUARDRAILS[self.guardrail]["memory_percent"])

    def check_model(self, model: str) -> tuple[bool, str]:
        info = MODEL_INFO[model]
        profile = GUARDRAILS[self.guardrail]
        if self.guardrail != "off" and info["rank"] > profile["max_rank"]:
            return False, f"The {profile['label']} profile allows models up to {self._rank_name(profile['max_rank'])}."
        total, available = memory_status()
        required = int(info["ram_gb"] * 1024**3)
        if total and required > total * self.memory_limit_percent / 100:
            return False, f"{model} exceeds the {self.memory_limit_percent}% memory guardrail."
        if available and required > available:
            return False, f"About {info['ram_gb']:g} GB of free memory is recommended for {model}. Close other apps or choose a smaller model."
        return True, ""

    @staticmethod
    def _rank_name(rank: int) -> str:
        return next(name for name, info in MODEL_INFO.items() if info["rank"] == rank)

    def worker_dict(self) -> dict[str, Any]:
        return {
            "cpu_threads": self.cpu_threads,
            "memory_percent": self.memory_limit_percent,
            "guardrail": self.guardrail,
            "use_gpu": self.use_gpu,
        }
