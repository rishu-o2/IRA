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


# -- reading a document for IRA ----------------------------------------------------------------


def test_the_latest_and_the_exact_file_are_found(tmp_path):
    for name, age in (("Resume.pdf", 900), ("resume final v2.docx", 100), ("Resume.docx", 500)):
        (tmp_path / name).write_text("x")
        os.utime(tmp_path / name, (time.time() - age, time.time() - age))
    names = lambda q: [p.name for p in desk.find_files(q, [tmp_path])]
    assert names("latest resume")[0] == "resume final v2.docx"      # the newest
    assert names("resume")[0] == "Resume.docx"                       # an exact name first, the newer of the two
    assert names("Resume.pdf") == ["Resume.pdf"]                     # exactly as find_file said it


def test_documents_are_read_as_text(tmp_path, monkeypatch):
    import zipfile
    monkeypatch.setattr(desk, "roots", lambda home=None: [tmp_path])
    with zipfile.ZipFile(tmp_path / "Resume.docx", "w") as z:
        z.writestr("word/document.xml", "<w:p><w:r><w:t>Rishu Raj</w:t></w:r></w:p><w:p><w:r><w:t xml:space=\"preserve\">C &amp; Python </w:t></w:r><w:r><w:t>developer</w:t></w:r></w:p>")
    with zipfile.ZipFile(tmp_path / "Talk.pptx", "w") as z:
        z.writestr("ppt/slides/slide10.xml", "<a:p><a:t>Last</a:t></a:p>")
        z.writestr("ppt/slides/slide2.xml", "<a:p><a:t>Second</a:t></a:p>")
    (tmp_path / "page.html").write_text("<style>x{}</style><p>Hello</p><script>evil()</script>", encoding="utf-8")
    (tmp_path / "long.txt").write_text("word " * 5000, encoding="utf-8")
    (tmp_path / "photo.jpg").write_bytes(b"x")
    (tmp_path / "empty.txt").write_text("  ")
    said = desk.read_document("resume")
    assert said.startswith("Resume.docx, last changed") and said.endswith("Rishu Raj\nC & Python developer")
    assert desk.read_document("talk").endswith("Second\nLast") and desk.read_document("page").endswith(":\nHello")
    assert "only the start" in desk.read_document("long") and len(desk.read_document("long")) < 6000
    for name, why in (("photo", "can't read .jpg"), ("empty", "no text"), ("nothing here", "couldn't find")):
        with pytest.raises(desk.ActionError, match=why):
            desk.read_document(name)


def test_a_pdf_is_read(tmp_path, monkeypatch):
    pytest.importorskip("pypdf")
    monkeypatch.setattr(desk, "roots", lambda home=None: [tmp_path])
    body = b"BT /F1 12 Tf 40 700 Td (Python and React projects) Tj ET"
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
             b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
             b"<</Length %d>>stream\n%s\nendstream" % (len(body), body), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = b"%PDF-1.4\n", []
    for n, part in enumerate(parts, 1):
        at.append(len(out)); out += b"%d 0 obj" % n + part + b"endobj\n"
    xref = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in at) + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % xref
    (tmp_path / "CV.pdf").write_bytes(out)
    assert "Python and React projects" in desk.read_document("cv")
