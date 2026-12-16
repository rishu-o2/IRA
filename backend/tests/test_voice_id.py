from __future__ import annotations

import numpy as np
import pytest

from ira import voice_id as voice_id_module
from ira.voice_id import SAMPLE_RATE, VoiceID, fbank


def tone(hz: float, seconds: float = 2.0) -> np.ndarray:
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (0.3 * np.sin(2 * np.pi * hz * t)).astype(np.float32)


class PitchEmbedder:
    """Stands in for the speaker model: clips with the same pitch get the same voiceprint."""

    def __init__(self):
        self.calls = 0

    def __call__(self, audio):
        self.calls += 1
        spectrum = np.abs(np.fft.rfft(audio[:SAMPLE_RATE]))
        vec = np.zeros(256)
        vec[int(np.argmax(spectrum)) % 256] = 1.0
        vec[(int(np.argmax(spectrum)) + 1) % 256] = 0.2
        return vec / np.linalg.norm(vec)


def test_features_have_the_shape_the_model_expects():
    feats = fbank(tone(200, 1.0))
    assert feats.shape == (98, 80) and feats.dtype == np.float32
    assert np.allclose(feats.mean(axis=0), 0, atol=1e-3)


def test_everyone_is_heard_before_the_voice_is_learned(tmp_path):
    vid = VoiceID(tmp_path, embed=PitchEmbedder())
    assert not vid.enrolled and vid.is_owner(tone(500))


def test_only_the_learned_voice_is_accepted(tmp_path):
    vid = VoiceID(tmp_path, embed=PitchEmbedder(), threshold=0.5)
    vid.enroll([tone(200), tone(200)])
    assert vid.enrolled and (tmp_path / "owner.npy").exists()
    assert vid.is_owner(tone(200))
    assert not vid.is_owner(tone(700))
    # the voiceprint is kept on disk for the next start
    assert VoiceID(tmp_path, embed=PitchEmbedder(), threshold=0.5).is_owner(tone(200))


def test_short_clips_are_refused_unless_allowed(tmp_path):
    vid = VoiceID(tmp_path, embed=PitchEmbedder(), threshold=0.5)
    vid.enroll([tone(200)])
    short = tone(200, 0.5)
    assert not vid.is_owner(short)
    assert vid.is_owner(short, allow_short=True)


def test_a_broken_model_refuses_once_a_voice_is_learned(tmp_path):
    vid = VoiceID(tmp_path, embed=PitchEmbedder(), threshold=0.5)
    vid.enroll([tone(200)])

    def broken(audio):
        raise RuntimeError("model file damaged")

    vid.embedder = broken
    assert not vid.is_owner(tone(200))


def test_forgetting_lets_everyone_in_again(tmp_path):
    vid = VoiceID(tmp_path, embed=PitchEmbedder(), threshold=0.5)
    vid.enroll([tone(200)])
    assert vid.forget() and not vid.enrolled and vid.is_owner(tone(700))
    assert not vid.forget()


def test_a_model_with_the_wrong_checksum_is_not_saved(tmp_path, monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"not the real model"

    monkeypatch.setattr(voice_id_module.urllib.request, "urlopen", lambda url, timeout: Response())
    embedder = voice_id_module.OnnxEmbedder(tmp_path / "model.onnx")
    with pytest.raises(RuntimeError, match="checksum"):
        embedder.ensure_model()
    assert not (tmp_path / "model.onnx").exists() and not (tmp_path / "model.part").exists()
