"""Tests for Whisper hallucination filtering."""

from __future__ import annotations

from khaos_brain.audio.stt import is_hallucination


def test_is_hallucination_filters_known_phrases() -> None:
    assert is_hallucination("İzlediğiniz için teşekkür ederim.") is True
    assert is_hallucination("  Thank you for watching! ") is True
    assert is_hallucination("Abone olmayı unutmayın") is True
    assert is_hallucination("Altyazı M.K.") is True
    assert is_hallucination("Altyazı M. K.") is True
    assert is_hallucination("WhatsApp aç") is False
    assert is_hallucination("Ses seviyesi kaç?") is False
