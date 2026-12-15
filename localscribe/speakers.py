"""Local, checkpointable speaker attribution using ECAPA-TDNN embeddings.

Whisper recognizes speech but does not identify speakers. This optional stage uses
SpeechBrain's local speaker encoder and conservative acoustic matching. Labels are
created in order of appearance and uncertain cues deliberately remain unlabeled.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import math
import shutil
import tempfile
import wave

import numpy as np

from .models import Segment

# Model provenance: a pinned Hugging Face commit plus the SHA-256 of every file that
# is loaded. hyperparams.yaml is HyperPyYAML (it instantiates Python objects) and the
# .ckpt files go through torch.load, so nothing is loaded unless it matches exactly.
SPEAKER_MODEL_SOURCE = "speechbrain/spkrec-ecapa-voxceleb"
SPEAKER_MODEL_REVISION = "0f99f2d0ebe89ac095bcc5903c4dd8f72b367286"
# local file name -> (file name at the pinned revision, expected SHA-256)
SPEAKER_MODEL_FILES = {
    "hyperparams.yaml": ("hyperparams.yaml", "6f78854fa04ba59e761437b76a2575d3aba5e5016de3e9b69f0c9a5077fb1a41"),
    "embedding_model.ckpt": ("embedding_model.ckpt", "0575cb64845e6b9a10db9bcb74d5ac32b326b8dc90352671d345e2ee3d0126a2"),
    "mean_var_norm_emb.ckpt": ("mean_var_norm_emb.ckpt", "cd70225b05b37be64fc5a95e24395d804231d43f74b2e1e5a513db7b69b34c33"),
    "classifier.ckpt": ("classifier.ckpt", "fd9e3634fe68bd0a427c95e354c0c677374f62b3f434e45b78599950d860d535"),
    "label_encoder.ckpt": ("label_encoder.txt", "e13c3a167bb4112685670ee896d20e2b565af16b3a4ceeaa8689fa4d22adb8b9"),
}
# SpeechBrain always looks for an optional repository `custom.py` and puts its folder
# on sys.path. A local empty file keeps loading offline and prevents remote code.
EMPTY_CUSTOM_MODULE = "custom.py"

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


class SpeakerModelIntegrityError(RuntimeError):
    """A speaker-model file does not match the pinned, expected content."""


def file_sha256(path: Path) -> str:
    digest = sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _download_pinned(remote_name: str, destination_dir: Path) -> Path:
    from huggingface_hub import hf_hub_download

    return Path(hf_hub_download(
        SPEAKER_MODEL_SOURCE, remote_name, revision=SPEAKER_MODEL_REVISION, local_dir=str(destination_dir),
    ))


def ensure_verified_speaker_model(model_dir: str | Path, download=_download_pinned) -> Path:
    """Make `model_dir` contain exactly the pinned model files, verified by SHA-256.

    Valid local files are used offline. Missing or mismatched files are fetched from
    the pinned revision and verified before replacing anything.
    """
    model_dir = Path(model_dir)
    model_dir.mkdir(parents=True, exist_ok=True)
    for local_name, (remote_name, expected) in SPEAKER_MODEL_FILES.items():
        target = model_dir / local_name
        if target.is_file() and not target.is_symlink() and file_sha256(target) == expected:
            continue
        with tempfile.TemporaryDirectory(prefix=".verify-", dir=model_dir) as staging:
            downloaded = download(remote_name, Path(staging))
            actual = file_sha256(downloaded)
            if actual != expected:
                raise SpeakerModelIntegrityError(
                    f"Speaker model file {remote_name} failed verification "
                    f"(expected SHA-256 {expected[:12]}…, got {actual[:12]}…). It was not loaded."
                )
            temporary = target.with_name(target.name + ".tmp")
            shutil.copyfile(downloaded, temporary)
            if target.is_symlink():
                target.unlink()
            temporary.replace(target)
    custom = model_dir / EMPTY_CUSTOM_MODULE
    if not custom.is_file() or custom.stat().st_size:
        custom.write_bytes(b"")
    return model_dir


class LocalSpeakerEncoder:
    """SpeechBrain ECAPA-TDNN encoder; downloaded once from a pinned revision, verified, then used locally."""

    def __init__(self, model_dir: str | Path) -> None:
        model_dir = ensure_verified_speaker_model(model_dir)
        import torch
        from speechbrain.inference.speaker import EncoderClassifier
        from speechbrain.utils.fetching import LocalStrategy

        self.torch = torch
        # Every file is already present and verified in model_dir, so SpeechBrain
        # loads them locally without contacting the Hub.
        self.model = EncoderClassifier.from_hparams(
            source=SPEAKER_MODEL_SOURCE,
            savedir=str(model_dir),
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
