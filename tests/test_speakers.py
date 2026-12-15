import numpy as np

from localscribe.speakers import MAX_SPEAKERS, SpeakerClusterState, SpeakerOptions


def test_speaker_labels_follow_appearance_and_roundtrip():
    state = SpeakerClusterState()
    first, _ = state.assign(np.array([1.0, 0.0, 0.0]))
    same, _ = state.assign(np.array([0.98, 0.02, 0.0]))
    second, _ = state.assign(np.array([0.0, 1.0, 0.0]))
    assert first == "Speaker 1"
    assert same == "Speaker 1"
    assert second == "Speaker 2"

    restored = SpeakerClusterState.from_dict(state.to_dict())
    label, _ = restored.assign(np.array([0.99, 0.01, 0.0]))
    assert label == "Speaker 1"
    assert restored.speaker_count == 2


def test_ambiguous_and_nonfinite_embeddings_stay_blank():
    state = SpeakerClusterState()
    state.assign(np.array([1.0, 0.0, 0.0]))
    state.assign(np.array([0.0, 1.0, 0.0]))
    label, _ = state.assign(np.array([1.0, 1.0, 0.0]))
    assert label == ""
    label, _ = state.assign(np.array([np.nan, 0.0, 0.0]))
    assert label == ""


def test_never_exceeds_twenty_speakers():
    state = SpeakerClusterState()
    for index in range(MAX_SPEAKERS):
        vector = np.zeros(MAX_SPEAKERS, dtype=np.float32)
        vector[index] = 1
        label, _ = state.assign(vector)
        assert label == f"Speaker {index + 1}"
    assert state.speaker_count == 20
    label, _ = state.assign(np.ones(MAX_SPEAKERS, dtype=np.float32))
    assert label == ""
    assert state.speaker_count == 20


def test_speaker_options_are_bounded():
    options = SpeakerOptions.from_mapping({
        "speaker_profile": "unknown", "speaker_min_duration": 99,
        "speaker_batch_size": 500, "speaker_detection": True,
    })
    assert options.profile == "balanced"
    assert options.min_duration == 3.0
    assert options.batch_size == 32
