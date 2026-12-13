from __future__ import annotations

import sys
import pytest
from types import SimpleNamespace
from ira.voice import VoiceAssistant


def test_voice_assistant_disabled_when_missing_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    # Simulate missing modules
    monkeypatch.setitem(sys.modules, "speech_recognition", None)
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    monkeypatch.setitem(sys.modules, "pyttsx3", None)

    va = VoiceAssistant()
    assert va.speech_enabled is False
    assert va.tts_enabled is False


def test_voice_assistant_enabled_when_modules_present(monkeypatch: pytest.MonkeyPatch) -> None:
    # Mock speech_recognition
    fake_sr = SimpleNamespace(
        Recognizer=lambda: SimpleNamespace(dynamic_energy_threshold=False, energy_threshold=0),
        Microphone=object
    )
    fake_sd = SimpleNamespace()
    
    # Mock pyttsx3
    class FakeEngine:
        def getProperty(self, prop: str) -> list:
            return []
        def setProperty(self, prop: str, value: object) -> None:
            pass
        def say(self, text: str) -> None:
            pass
        def runAndWait(self) -> None:
            pass

    fake_pyttsx3 = SimpleNamespace(
        init=lambda: FakeEngine()
    )

    monkeypatch.setitem(sys.modules, "speech_recognition", fake_sr)
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
    monkeypatch.setitem(sys.modules, "pyttsx3", fake_pyttsx3)

    va = VoiceAssistant()
    assert va.speech_enabled is True
    assert va.tts_enabled is True


def test_wake_and_sleep_words() -> None:
    from ira.cli import is_wake_word, is_sleep_word

    # Test wake words
    assert is_wake_word("Hello") is True
    assert is_wake_word("wake up") is True
    assert is_wake_word("hey ira, what time is it?") is True
    assert is_wake_word("ira") is True
    assert is_wake_word("tell me a joke") is False

    # Test sleep words
    assert is_sleep_word("go to sleep") is True
    assert is_sleep_word("deactivate") is True
    assert is_sleep_word("standby") is True
    assert is_sleep_word("open website google.com") is False


def test_whisper_temporary_audio_is_deleted_after_transcription(monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    from ira import voice

    captured_paths = []

    class Audio:
        def get_wav_data(self):
            return b"temporary wav bytes"

    class Source:
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return None

    class Microphone:
        def __enter__(self):
            return Source()
        def __exit__(self, *_args):
            return None

    class Recognizer:
        dynamic_energy_threshold = True
        def adjust_for_ambient_noise(self, *_args, **_kwargs):
            return None
        def listen(self, *_args, **_kwargs):
            return Audio()

    class Whisper:
        def transcribe(self, path, **_kwargs):
            captured_paths.append(path)
            assert Path(path).exists()
            return [SimpleNamespace(text="hello brain")], None

    monkeypatch.setattr(voice.sr, "Recognizer", Recognizer)
    monkeypatch.setattr(voice, "get_working_microphone", Microphone)
    monkeypatch.setattr(voice, "_whisper_model", Whisper())

    assert voice.listen_for_command() == "hello brain"
    assert len(captured_paths) == 1
    assert not Path(captured_paths[0]).exists()

