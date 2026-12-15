"""Local, checkpointable speaker attribution using ECAPA-TDNN embeddings.

Whisper recognizes speech but does not identify speakers. This optional stage uses
SpeechBrain's local speaker encoder and conservative acoustic matching. Labels are
created in order of appearance and uncertain cues deliberately remain unlabeled.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import math
import wave

import numpy as np

from .models import Segment

MAX_SPEAKERS = 20
MAX_EMBEDDING_SECONDS = 12.0
MIN_RMS = 0.004

SPEAKER_PROFILES = {
    "cautious": {"assign": 0.56, "new": 0.32, "margin": 0.07},
    "balanced": {"assign": 0.46, "new": 0.25, "margin": 0.04},
    "flexible": {"assign": 0.38, "new": 0.18, "margin": 0.015},
}


@dataclass
class SpeakerOptions:
    enabled: bool = True
    profile: str = "balanced"
    min_duration: float = 0.8
    batch_size: int = 8

    @classmethod
    def from_mapping(cls, values: dict) -> "SpeakerOptions":
        profile = str(values.get("speaker_profile", "balanced"))
        return cls(
            enabled=bool(values.get("speaker_detection", True)),
            profile=profile if profile in SPEAKER_PROFILES else "balanced",
            min_duration=max(0.4, min(3.0, float(values.get("speaker_min_duration", 0.8)))),
            batch_size=max(1, min(32, int(values.get("speaker_batch_size", 8)))),
        )


class SpeakerClusterState:
    """Online acoustic clusters with conservative unknown/ambiguous handling."""

    def __init__(self) -> None:
        self.centroids: list[np.ndarray] = []
        self.counts: list[int] = []

    @property
    def speaker_count(self) -> int:
        return len(self.centroids)

    def to_dict(self) -> dict:
        return {
            "centroids": [[round(float(value), 7) for value in centroid] for centroid in self.centroids],
            "counts": self.counts,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "SpeakerClusterState":
        state = cls()
        if not data:
            return state
        centroids = data.get("centroids", [])
        counts = data.get("counts", [])
        for centroid, count in zip(centroids[:MAX_SPEAKERS], counts[:MAX_SPEAKERS]):
            vector = np.asarray(centroid, dtype=np.float32)
            if vector.ndim != 1 or not vector.size or not np.isfinite(vector).all():
                continue
            norm = float(np.linalg.norm(vector))
            if norm <= 0:
                continue
            state.centroids.append(vector / norm)
            state.counts.append(max(1, int(count)))
        return state

    def _create(self, embedding: np.ndarray, confidence: float) -> tuple[str, float]:
        self.centroids.append(embedding.copy())
        self.counts.append(1)
        return f"Speaker {len(self.centroids)}", confidence

    def assign(self, embedding: np.ndarray, profile: str = "balanced") -> tuple[str, float]:
        vector = np.asarray(embedding, dtype=np.float32).reshape(-1)
        if not vector.size or not np.isfinite(vector).all():
            return "", 0.0
        norm = float(np.linalg.norm(vector))
        if norm <= 0:
            return "", 0.0
        vector = vector / norm
        if not self.centroids:
            return self._create(vector, 1.0)

        similarities = np.asarray([float(np.dot(vector, centroid)) for centroid in self.centroids])
        best_index = int(np.argmax(similarities))
        best = float(similarities[best_index])
        second = float(np.partition(similarities, -2)[-2]) if len(similarities) > 1 else -1.0
        thresholds = SPEAKER_PROFILES.get(profile, SPEAKER_PROFILES["balanced"])
        unambiguous = best - second >= thresholds["margin"] or best >= 0.72

        if best >= thresholds["assign"] and unambiguous:
            count = self.counts[best_index]
            # Cap the effective count so a voice can adapt gradually across a long video.
            weight = min(count, 48)
            updated = (self.centroids[best_index] * weight + vector) / (weight + 1)
            updated_norm = float(np.linalg.norm(updated))
            if updated_norm > 0:
                self.centroids[best_index] = updated / updated_norm
            self.counts[best_index] = count + 1
            return f"Speaker {best_index + 1}", max(0.0, min(1.0, best))

        # A genuinely separate voice creates the next label in appearance order.
        # Ambiguous/marginal matches stay blank instead of guessing.
        if best < thresholds["new"] and len(self.centroids) < MAX_SPEAKERS:
            return self._create(vector, max(0.0, min(1.0, 1.0 - best)))
        return "", max(0.0, min(1.0, best))


def _speaker_audio(audio: np.ndarray, sample_rate: int) -> np.ndarray:
    """Bound encoder work on long cues while sampling their full time span."""
    maximum = int(MAX_EMBEDDING_SECONDS * sample_rate)
    if len(audio) <= maximum:
        return audio
    window = maximum // 3
    starts = (0, max(0, (len(audio) - window) // 2), max(0, len(audio) - window))
    return np.concatenate([audio[start:start + window] for start in starts])


class LocalSpeakerEncoder:
    """SpeechBrain ECAPA-TDNN encoder; downloaded once, then used locally."""

    def __init__(self, model_dir: str | Path) -> None:
        import torch
        from speechbrain.inference.speaker import EncoderClassifier
        from speechbrain.utils.fetching import LocalStrategy

        self.torch = torch
        self.model = EncoderClassifier.from_hparams(
            source="speechbrain/spkrec-ecapa-voxceleb",
            savedir=str(Path(model_dir)),
            run_opts={"device": "cpu"},
            local_strategy=LocalStrategy.COPY,
        )
        self.model.eval()

    def attribute_wav(
        self,
        audio_path: str | Path,
        segments: list[Segment],
        extract_offset: float,
        state: SpeakerClusterState,
        options: SpeakerOptions,
    ) -> None:
        with wave.open(str(audio_path), "rb") as source:
            channels = source.getnchannels()
            sample_width = source.getsampwidth()
            sample_rate = source.getframerate()
            frames = source.readframes(source.getnframes())
        if channels != 1 or sample_width != 2 or sample_rate <= 0:
            raise ValueError("Speaker attribution expects 16-bit mono PCM audio.")
        samples = np.frombuffer(frames, dtype="<i2")

        candidates: list[tuple[int, np.ndarray]] = []
        for index, segment in enumerate(segments):
            segment.speaker = ""
            segment.speaker_confidence = None
            start = max(0, int(math.floor((segment.start - extract_offset) * sample_rate)))
            end = min(len(samples), int(math.ceil((segment.end - extract_offset) * sample_rate)))
            if end <= start or (end - start) / sample_rate < options.min_duration:
                continue
            audio = samples[start:end].astype(np.float32) / 32768.0
            if not audio.size or not np.isfinite(audio).all() or float(np.sqrt(np.mean(audio * audio))) < MIN_RMS:
                continue
            candidates.append((index, _speaker_audio(audio, sample_rate)))

        embeddings: dict[int, np.ndarray] = {}
        # Sorting only for encoding minimizes padding; assignment below remains chronological.
        encoded = sorted(candidates, key=lambda candidate: len(candidate[1]))
        for batch_start in range(0, len(encoded), options.batch_size):
            batch = encoded[batch_start:batch_start + options.batch_size]
            lengths = [len(audio) for _, audio in batch]
            maximum = max(lengths)
            padded = np.zeros((len(batch), maximum), dtype=np.float32)
            for row, (_, audio) in enumerate(batch):
                padded[row, :len(audio)] = audio
            waveform = self.torch.from_numpy(padded)
            relative_lengths = self.torch.tensor([length / maximum for length in lengths], dtype=self.torch.float32)
            with self.torch.no_grad():
                output = self.model.encode_batch(waveform, wav_lens=relative_lengths)
            vectors = output.squeeze(1).detach().cpu().numpy()
            for (index, _), vector in zip(batch, vectors):
                embeddings[index] = vector

        for index, _ in candidates:
            vector = embeddings.get(index)
            if vector is None:
                continue
            label, confidence = state.assign(vector, options.profile)
            segments[index].speaker = label
            segments[index].speaker_confidence = confidence if label else None
