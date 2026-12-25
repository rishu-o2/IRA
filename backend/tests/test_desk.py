"""IRA's hands on the laptop: keys, files and windows (nothing here touches the real keyboard)."""
import os
import time

import pytest

from ira import desk
from ira.capabilities import CAPABILITIES, DESCRIPTIONS, brain_capabilities


def test_shortcuts_are_built_only_from_known_keys():
    assert desk.parse_keys("ctrl+s") == [0x11, ord("S")]
    assert desk.parse_keys("Control S") == [0x11, ord("S")]
    assert desk.parse_keys("alt tab") == [0x12, 0x09]
    assert desk.parse_keys("ctrl+shift+t") == [0x11, 0x10, ord("T")]
    assert desk.parse_keys("page down") == [0x22] and desk.parse_keys("enter") == [0x0D] and desk.parse_keys("F5") == [0x74]
    assert desk.parse_keys("press the escape key") == [0x1B]


@pytest.mark.parametrize("keys", ["win+r", "windows r", "win+x", "ctrl+alt+delete", "ctrl alt del", "ctrl+shift+esc",
                                  "ctrl+banana", "a b", "", "ctrl", "ctrl+a+b+c+d"])
def test_dangerous_or_meaningless_shortcuts_are_refused(keys):
    with pytest.raises(ValueError):
        desk.parse_keys(keys)


def test_files_are_found_by_their_words_only_in_the_given_folders(tmp_path):
    docs, downloads = tmp_path / "Documents", tmp_path / "Downloads"
    (docs / "college").mkdir(parents=True)
    downloads.mkdir()
    (docs / "Budget 2026.xlsx").write_text("x")
    (docs / "college" / "budget-notes.txt").write_text("x")
    (downloads / "budget.exe").write_text("x")          # a program: never offered
    (downloads / "holiday photo.jpg").write_text("x")
    (docs / "node_modules").mkdir()
    (docs / "node_modules" / "budget.txt").write_text("x")
    old = time.time() - 86400
    os.utime(docs / "college" / "budget-notes.txt", (old, old))
    found = desk.find_files("budget", [docs, downloads])
    assert [p.name for p in found] == ["Budget 2026.xlsx", "budget-notes.txt"]      # newest first, no .exe, no node_modules
    assert [p.name for p in desk.find_files("the budget notes file", [docs, downloads])] == ["budget-notes.txt"]
    assert [p.name for p in desk.find_files("holiday photo", [docs, downloads])] == ["holiday photo.jpg"]
    assert desk.find_files("passwords", [docs, downloads]) == [] and desk.find_files("the file", [docs]) == []


def test_windows_are_matched_by_program_then_by_title():
    windows = [(1, "Inbox - Gmail - Google Chrome", "chrome.exe"), (2, "notes.txt - Notepad", "notepad.exe"),
               (3, "IRA - Visual Studio Code", "Code.exe"), (4, "Spotify Premium", "Spotify.exe"), (5, "Documents", "explorer.exe")]
    assert [w[0] for w in desk.match_windows("Chrome", windows)] == [1]
    assert [w[0] for w in desk.match_windows("google chrome", windows)] == [1]
    assert [w[0] for w in desk.match_windows("VS Code", windows)] == [3]
    assert [w[0] for w in desk.match_windows("file explorer", windows)] == [5]
    assert [w[0] for w in desk.match_windows("gmail", windows)] == [1]            # by a word in the title
    assert desk.match_windows("photoshop", windows) == [] and desk.match_windows("", windows) == []


def test_the_new_abilities_are_offered_to_the_brain_with_descriptions():
    offered = {entry["name"]: entry for entry in brain_capabilities()}
    for name in ("type_text", "press_keys", "take_screenshot", "switch_to_app", "close_app", "find_file", "open_file", "open_folder", "sleep_laptop"):
        assert name in CAPABILITIES and name in offered and len(DESCRIPTIONS[name]) <= 200
    assert offered["type_text"]["args"] == {"text": {"type": "string"}}
    with pytest.raises(ValueError):
        CAPABILITIES["type_text"].validate({"text": ""})


def test_a_screenshot_is_saved(tmp_path):
    pytest.importorskip("PIL")
    try:
        said = desk.take_screenshot(tmp_path)
    except desk.ActionError:
        pytest.skip("no screen to capture here")
    assert "Screenshot saved" in said and len(list(tmp_path.glob("Screenshot *.png"))) == 1


# -- jobs with several steps: typing goes only into the app that was opened for it --------------


@pytest.fixture
def notepad(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(desk.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(desk.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(desk, "_expected", ("", 0.0))
    state = {"front": (9, "Chat - Google Chrome", "chrome.exe"), "after": 1e9, "clock": clock}
    monkeypatch.setattr(desk, "_in_front", lambda: (1, "Untitled - Notepad", "notepad.exe") if clock[0] >= state["after"] else state["front"])
    monkeypatch.setattr(desk, "_windows", lambda: [state["front"]])
    return state


def test_typing_waits_for_the_app_that_was_opened(notepad):
    desk.expect("notepad")
    notepad["after"] = 102.0          # it takes two seconds to open
    desk.aim()
    assert notepad["clock"][0] >= 102.0


def test_nothing_is_typed_when_the_app_never_comes_to_the_front(notepad):
    desk.expect("notepad")
    with pytest.raises(desk.ActionError, match="didn't type anything"):
        desk.aim()


def test_typing_on_its_own_goes_to_the_open_window(notepad):
    desk.aim()                        # nothing was opened for it
    desk.expect("notepad")
    notepad["clock"][0] += 60         # or that was a while ago
    desk.aim()


def test_a_failed_step_is_not_followed_by_typing(monkeypatch):
    from ira.capabilities import ActionExecutor
    ran = []
    def one(self, action):
        ran.append(action["capability"])
        return action["capability"] != "open_app", "" if action["capability"] == "press_keys" else action["capability"]
    monkeypatch.setattr(ActionExecutor, "execute_one", one)
    steps = [{"device": "d", "capability": c, "args": {}} for c in ("open_app", "type_text", "press_keys", "set_volume")]
    assert ActionExecutor("d").execute(steps) == ["open_app", "set_volume"] and ran == ["open_app", "set_volume"]
    ran.clear()
    assert ActionExecutor("d").execute(steps[1:]) == ["type_text", "set_volume"] and len(ran) == 3   # silent steps say nothing
