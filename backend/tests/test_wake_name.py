"""The second listener for IRA's name."""
import hashlib
import io
import zipfile

import numpy as np
import pytest

from ira import wake_name
from ira.wake_name import NameSpotter, ensure_model, is_name
from test_ears import run_ears


def w(word, conf=1.0, start=0.42, end=0.72):
    return {"word": word, "conf": conf, "start": start, "end": end}


@pytest.mark.parametrize("name,full,expected", [
    ([w("ira")], [w("yeah", 0.6)], True),
    ([w("hey", 1.0, 0.1, 0.4), w("ira")], [], True),
    ([w("ira")], [w("battery", 1.0, 0.8, 1.2)], True),                 # the word after the name doesn't count against it
    ([w("ira")], [w("iraq")], True),
    ([w("ira"), w("[unk]", 1.0, 1.0, 1.4)], [w("error")], False),       # "error on line five"
    ([w("ira", 0.82)], [], False),                                      # not sure enough
    ([w("ira", 1.0, 1.4, 1.7)], [], False),                             # in the middle of a sentence
    ([w("[unk]", 1.0, 0.1, 0.4), w("ira")], [], False),
    ([w("hey")], [], False), ([], [], False)])
def test_what_counts_as_the_name(name, full, expected):
    assert is_name(name, full) is expected


class Spotter:
    def __init__(self, answer):
        self.answer, self.asked = answer, 0

    def hears(self, audio):
        self.asked += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def listen(answer, whisper="Here, open Chrome.", speaking=False):
    spotter = Spotter(answer)

    def setup(ears, mic, mouth):
        ears.spotter = spotter
        mouth.speaking = speaking
    r = run_ears([("quiet", 10), ("loud", 25), ("quiet", 20)], wake_texts=[whisper], stt_texts=["IRA, open Chrome."], setup=setup)
    return r.commands, spotter


def test_a_call_that_whisper_misses_is_caught():
    assert listen(True)[0] == ["open Chrome."] and listen(False)[0] == []
    assert listen(True, whisper="IRA open")[1].asked == 0                 # not needed when Whisper heard it


def test_a_broken_second_listener_changes_nothing():
    assert listen(RuntimeError("x"))[0] == [] and listen(RuntimeError("x"), whisper="IRA open")[0] == ["open Chrome."]
    assert NameSpotter().hears(np.zeros(16000, np.float32)) is False      # still loading, or not installed


def test_only_the_expected_model_is_unpacked(tmp_path, monkeypatch):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(f"{wake_name.NAME}/am/final.mdl", "x")
    asked = []
    monkeypatch.setattr(wake_name.urllib.request, "urlopen", lambda url, timeout: asked.append(url) or io.BytesIO(data.getvalue()))
    with pytest.raises(OSError):
        ensure_model(tmp_path)
    assert list(tmp_path.iterdir()) == []                                 # nothing half-done is left
    monkeypatch.setattr(wake_name, "SHA256", hashlib.sha256(data.getvalue()).hexdigest())
    assert (ensure_model(tmp_path) / "am").is_dir() and [p.name for p in tmp_path.iterdir()] == [wake_name.NAME]
    ensure_model(tmp_path)
    assert len(asked) == 2                                                # downloaded once


def test_it_is_not_asked_while_ira_talks():
    # its own "Iran" would cut it off; a loud "IRA" is still caught by Whisper
    assert listen(True, speaking=True)[1].asked == 0
