import os

import pytest

from localscribe.settings import AppSettings, parse_temperature_fallback


def test_guardrails_limit_threads_and_models():
    strict = AppSettings(guardrail="strict")
    assert strict.cpu_threads <= 2
    assert strict.check_model("small")[0]
    assert not strict.check_model("medium")[0]

    balanced = AppSettings(guardrail="balanced")
    assert balanced.cpu_threads <= 4
    assert balanced.check_model("medium")[0]


def test_custom_limits_and_persistence(tmp_path):
    settings = AppSettings(
        theme="dark", guardrail="custom", custom_threads=3, memory_percent=65, model="base",
        beam_size=7, best_of=3, temperature_fallback="0.0,0.3", condition_on_previous_text=False,
        speaker_detection=True, speaker_profile="cautious", speaker_min_duration=1.2, speaker_batch_size=4,
    )
    path = tmp_path / "settings.json"
    settings.save(path)
    loaded = AppSettings.load(path)
    assert loaded.theme == "dark"
    assert loaded.cpu_threads == min(3, os.cpu_count() or 1)
    assert loaded.memory_limit_percent == 65
    assert loaded.beam_size == 7
    assert loaded.best_of == 3
    assert loaded.temperature_fallback == "0.0,0.3"
    assert not loaded.condition_on_previous_text
    assert loaded.speaker_profile == "cautious"
    assert loaded.speaker_min_duration == 1.2
    assert loaded.speaker_batch_size == 4


def test_invalid_settings_are_safely_normalized(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"theme":"blue","guardrail":"unknown","model":"giant"}', encoding="utf-8")
    settings = AppSettings.load(path)
    assert settings.theme == "light"
    assert settings.guardrail == "balanced"
    assert settings.model == "base"


def test_temperature_fallback_validation():
    assert parse_temperature_fallback("0.0, 0.2, 0.4") == (0.0, 0.2, 0.4)
    assert parse_temperature_fallback("") == (0.0,)
    with pytest.raises(ValueError):
        parse_temperature_fallback("0.0,not-a-number")
    with pytest.raises(ValueError):
        parse_temperature_fallback("0.0,2.0")
