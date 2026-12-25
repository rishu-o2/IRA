"""IRA's hands on the laptop: type, press keys, take a screenshot, switch and close apps, find files.

Everything here is something the owner asked for a moment before, by voice on the laptop or from
their phone ("on my laptop, open the budget file"). The limits are deliberate:

* keys: only combinations built from a fixed list of keys, and never the ones that open a place
  to run commands (Win+R, Win+X) or Ctrl+Alt+Del;
* files: only inside the owner's own folders (Desktop, Documents, Downloads, Pictures, Music,
  Videos), and only documents and media are opened, never programs or scripts;
* closing an app asks its windows to close, as clicking X does, so unsaved work still gets its
  "save?" question. Nothing is killed.
"""
from __future__ import annotations

import ctypes
import os
import re
import time
from pathlib import Path

from .actions import ActionError

MAX_TYPED = 1000

# name -> Windows virtual-key code
KEYS: dict[str, int] = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "windows": 0x5B,
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08,
    "delete": 0x2E, "del": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "printscreen": 0x2C,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    **{chr(c): c - 32 for c in range(ord("a"), ord("z") + 1)},
    **{str(d): 0x30 + d for d in range(10)},
    "plus": 0xBB, "minus": 0xBD,
}
MODIFIERS = {0x11, 0x12, 0x10, 0x5B}
_WORDS = {"page up": "pageup", "page down": "pagedown", "pgup": "pageup", "pgdn": "pagedown", "print screen": "printscreen",
          "up arrow": "up", "down arrow": "down", "left arrow": "left", "right arrow": "right", "arrow up": "up",
          "arrow down": "down", "arrow left": "left", "arrow right": "right", "spacebar": "space", "space bar": "space"}
# Combinations that open somewhere to run commands, or that Windows keeps for itself.
BLOCKED = [{"win", "r"}, {"win", "x"}, {"ctrl", "alt", "delete"}, {"ctrl", "shift", "esc"}, {"win", "l"}]

# What may be opened by name: documents and media, never programs or scripts.
OPENABLE = {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".xls", ".xlsx", ".csv", ".ppt", ".pptx",
            ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".mp3", ".wav", ".m4a", ".flac", ".mp4", ".mkv", ".mov",
            ".avi", ".zip", ".epub", ".json", ".html", ".htm", ".tex", ".py", ".ipynb"}
FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")
_SKIP = {"node_modules", ".git", ".venv", "venv", "__pycache__", "AppData", ".gradle", "build", "dist"}


def parse_keys(spoken: str) -> list[int]:
    """``"ctrl+shift+t"`` / ``"control s"`` / ``"page down"`` as virtual-key codes, modifiers first.

    Raises ValueError for a key that isn't on the list or a combination that is blocked.
    """
    text = spoken.strip().lower()
    for words, key in _WORDS.items():
        text = text.replace(words, key)
    names = [n for n in re.split(r"[\s+\-,]+|\band\b", text) if n and n not in {"key", "keys", "press", "the"}]
    if not names or len(names) > 4:
        raise ValueError("Say one key or a short combination, like control S or alt tab.")
    unknown = [n for n in names if n not in KEYS]
    if unknown:
        raise ValueError(f"I don't press the key '{unknown[0]}'.")
    canonical = {"control": "ctrl", "windows": "win", "del": "delete", "escape": "esc", "return": "enter"}
    pressed = {canonical.get(n, n) for n in names}
    if any(block <= pressed for block in BLOCKED):
        raise ValueError("I don't press that combination.")
    codes = [KEYS[n] for n in names]
    if len([c for c in codes if c not in MODIFIERS]) != 1:
        raise ValueError("A combination needs exactly one key besides control, alt, shift and Windows.")
    return sorted(set(codes), key=lambda c: (c not in MODIFIERS, codes.index(c)))


def _user32():
    if os.name != "nt":
        raise ActionError("That is only supported on Windows.")
    return ctypes.windll.user32


_expected: tuple[str, float] = ("", 0.0)   # the app just opened for the owner, which typing is meant for
EXPECT_SECONDS = 25.0


def expect(app_name: str) -> None:
    """``app_name`` was just opened or brought forward: what is typed next is for it."""
    global _expected
    _expected = (app_name, time.monotonic())
    from .hands_on import site_left
    site_left()


def _in_front() -> tuple[int, str, str] | None:
    import win32gui
    handle = win32gui.GetForegroundWindow()
    return next((w for w in _windows() if w[0] == handle), None)


def aim(wait: float = 6.0) -> None:
    """Before typing in a job like "open Notepad and type ...": wait until that app is in front.

    Typing whatever happens to be open would put the words, or Ctrl+W, in the wrong window.
    """
    global _expected
    app, since = _expected
    if not app or time.monotonic() - since > EXPECT_SECONDS:
        return
    end = time.monotonic() + wait
    asked = False
    while True:
        front = _in_front()
        if front is not None and match_windows(app, [front]):
            _expected = (app, time.monotonic())
            return
        if time.monotonic() > end:
            raise ActionError(f"{app} didn't come to the front, so I didn't type anything.")
        if not asked and match_windows(app, _windows()) and time.monotonic() > end - wait / 2:
            asked = True
            try:
                switch_to_app(app)
            except ActionError:
                pass
        time.sleep(0.2)


def press_keys(keys: str) -> str:
    try:
        codes = parse_keys(keys)
    except ValueError as exc:
        raise ActionError(str(exc)) from exc
    aim()
    user32 = _user32()
    for code in codes:
        user32.keybd_event(code, 0, 0, 0)
    time.sleep(0.05)
    for code in reversed(codes):
        user32.keybd_event(code, 0, 0x0002, 0)
    time.sleep(0.5)   # a shortcut often opens something (Save as...) that the next step types into
    return ""


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_void_p)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("padding", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]


def type_text(text: str) -> str:
    """Type ``text`` into whatever window has the keyboard, as Unicode (Hindi works too)."""
    text = text.replace("\r\n", "\n")[:MAX_TYPED]
    if not text.strip():
        raise ActionError("There is nothing to type.")
    aim()
    user32 = _user32()
    units = text.encode("utf-16-le")
    for i in range(0, len(units), 2):
        unit = int.from_bytes(units[i:i + 2], "little")
        if unit == 0x0A:  # a new line is the Enter key
            user32.keybd_event(0x0D, 0, 0, 0)
            user32.keybd_event(0x0D, 0, 0x0002, 0)
            continue
        for flags in (0x0004, 0x0004 | 0x0002):  # KEYEVENTF_UNICODE down, then up
            event = _INPUT(type=1)
            event.ki = _KEYBDINPUT(0, unit, flags, 0, None)
            user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_INPUT))
        time.sleep(0.004)
    return "Typed it."


def take_screenshot(folder: Path | None = None) -> str:
    try:
        from PIL import ImageGrab
        folder = folder or Path.home() / "Pictures" / "IRA Screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / time.strftime("Screenshot %Y-%m-%d %H-%M-%S.png")
        ImageGrab.grab(all_screens=True).save(path)
    except Exception as exc:
        raise ActionError("I could not take a screenshot.") from exc
    return f"Screenshot saved in Pictures, IRA Screenshots."


def roots(home: Path | None = None) -> list[Path]:
    home = home or Path.home()
    found = [home / name for name in FOLDERS]
    one_drive = os.environ.get("OneDrive")
    if one_drive:
        found += [Path(one_drive) / name for name in FOLDERS]
    return [p for p in found if p.is_dir()]


_LATEST = {"latest", "newest", "recent", "last", "new"}


def _words(name: str) -> list[str]:
    name = name.strip()
    if Path(name).suffix.lower() in OPENABLE:   # "Budget 2026.xlsx", as find_file says it
        name = name[:-len(Path(name).suffix)]
    return [w for w in re.split(r"[^a-z0-9\u0900-\u097f]+", name.lower()) if w and w not in {"file", "the", "my", "document", "folder", "open"}]


def find_files(name: str, search_in: list[Path] | None = None, limit: int = 5, budget: int = 40000) -> list[Path]:
    """Files in the owner's folders whose names have every word of ``name``; best matches first, newest first."""
    asked = _words(name)
    wanted = [w for w in asked if w not in _LATEST] or asked
    latest = wanted != asked   # "my latest resume": the newest, whatever it is called exactly
    suffix = Path(name.strip()).suffix.lower()
    suffix = suffix if suffix in OPENABLE else ""
    if not wanted:
        return []
    matches: list[tuple[int, float, Path]] = []
    seen = 0
    for root in search_in if search_in is not None else roots():
        for folder, folders, files in os.walk(root):
            folders[:] = [f for f in folders if f not in _SKIP and not f.startswith(".")]
            for file in files:
                seen += 1
                if seen > budget:
                    break
                path = Path(folder) / file
                stem = path.stem.lower()
                if path.suffix.lower() not in OPENABLE or not all(w in stem for w in wanted):
                    continue
                if suffix and path.suffix.lower() != suffix:
                    continue
                exact = 0 if latest or _words(path.stem) == wanted else 1
                try:
                    modified = path.stat().st_mtime
                except OSError:
                    modified = 0.0
                matches.append((exact, -modified, path))
            if seen > budget:
                break
    return [p for _, _, p in sorted(matches, key=lambda m: (m[0], m[1]))[:limit]]


def find_file(name: str) -> str:
    found = find_files(name)
    if not found:
        return f"I couldn't find a file called {name} in your Desktop, Documents, Downloads, Pictures, Music or Videos."
    listed = "; ".join(f"{p.name} in {p.parent.name}" for p in found)
    return f"I found {len(found)}: {listed}." if len(found) > 1 else f"I found {listed}."


MAX_READ = 5800          # characters given to IRA from one document
MAX_FILE = 25_000_000


def _xml_text(path: Path, inside: str, paragraph: str) -> str:
    """The text of a Word or PowerPoint file: both are zip files of XML."""
    import zipfile
    from html import unescape
    out: list[str] = []
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if re.fullmatch(inside, n)]
        names.sort(key=lambda n: [int(d) for d in re.findall(r"\d+", n)] or [0])
        for n in names[:60]:
            if z.getinfo(n).file_size > 30_000_000:
                continue
            xml = z.read(n).decode("utf-8", "replace")
            for block in xml.split(f"</{paragraph}>"):
                text = unescape("".join(re.findall(r"<[wa]:t(?: [^>]*)?>([^<]*)</[wa]:t>", block))).strip()
                if text:
                    out.append(text)
    return "\n".join(out)


def document_text(path: Path) -> str:
    kind = path.suffix.lower()
    if path.stat().st_size > MAX_FILE:
        raise ActionError(f"{path.name} is too big for me to read.")
    if kind == ".pdf":
        from pypdf import PdfReader
        text = ""
        for page in PdfReader(path).pages[:40]:
            text += (page.extract_text() or "") + "\n"
            if len(text) > MAX_READ * 2:
                break
        return text
    if kind == ".docx":
        return _xml_text(path, r"word/document\.xml", "w:p")
    if kind == ".pptx":
        return _xml_text(path, r"ppt/slides/slide\d+\.xml", "a:p")
    if kind in {".txt", ".md", ".csv", ".json", ".tex", ".html", ".htm", ".py"}:
        with path.open("rb") as f:
            text = f.read(200_000).decode("utf-8", "replace")
        return re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", text)) if kind in {".html", ".htm"} else text
    raise ActionError(f"I can't read {kind} files, only open them. I can read PDF, Word, PowerPoint and text files.")


def read_document(name: str) -> str:
    """The text of a document in the owner's folders, for IRA to answer from."""
    found = find_files(name, limit=3)
    if not found:
        raise ActionError(f"I couldn't find a file called {name} in your folders.")
    path = found[0]
    try:
        text = document_text(path)
    except ActionError:
        raise
    except Exception as exc:
        raise ActionError(f"I found {path.name} but couldn't read it.") from exc
    text = re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", text)).strip()
    if not text:
        raise ActionError(f"{path.name} has no text I can read. It may be a scan or a picture.")
    changed = time.strftime("%d %B %Y", time.localtime(path.stat().st_mtime))
    cut = " (only the start; the file is longer)" if len(text) > MAX_READ else ""
    return f"{path.name}, last changed {changed}{cut}:\n{text[:MAX_READ]}"


def open_file(name: str) -> str:
    found = find_files(name, limit=3)
    if not found:
        raise ActionError(f"I couldn't find a file called {name} in your folders.")
    try:
        os.startfile(str(found[0]))  # type: ignore[attr-defined]
    except Exception as exc:
        raise ActionError(f"I found {found[0].name} but couldn't open it.") from exc
    more = f" I also found {len(found) - 1} other with a similar name." if len(found) > 1 else ""
    return f"Opening {found[0].name}.{more}"


def open_folder(name: str) -> str:
    wanted = name.strip().lower().removesuffix(" folder").removeprefix("my ").strip()
    for root in roots():
        if root.name.lower() == wanted:
            os.startfile(str(root))  # type: ignore[attr-defined]
            return f"Opening {root.name}."
    raise ActionError("I can open Desktop, Documents, Downloads, Pictures, Music or Videos.")


def _windows() -> list[tuple[int, str, str]]:
    """(window handle, title, process name) for every visible top-level window with a title."""
    try:
        import psutil
        import win32gui
        import win32process
    except ImportError as exc:
        raise ActionError("Window control is not available on this laptop.") from exc
    found: list[tuple[int, str, str]] = []

    def each(handle: int, _: object) -> bool:
        if win32gui.IsWindowVisible(handle) and win32gui.GetWindowText(handle).strip():
            try:
                _, pid = win32process.GetWindowThreadProcessId(handle)
                process = psutil.Process(pid).name()
            except Exception:
                process = ""
            found.append((handle, win32gui.GetWindowText(handle), process))
        return True

    win32gui.EnumWindows(each, None)
    return found


def match_windows(app: str, windows: list[tuple[int, str, str]]) -> list[tuple[int, str, str]]:
    """The windows the owner means by ``app``: by program name first ("chrome"), else by a word in the title."""
    wanted = re.sub(r"[^a-z0-9 ]", "", app.lower()).replace("google ", "").replace("microsoft ", "").strip()
    if not wanted:
        return []
    compact = wanted.replace(" ", "")
    names = {"vscode": "code", "vs code": "code", "visualstudiocode": "code", "fileexplorer": "explorer", "files": "explorer",
             "word": "winword", "powerpoint": "powerpnt", "edge": "msedge", "calculator": "calculatorapp", "terminal": "windowsterminal"}
    process = names.get(wanted, names.get(compact, compact))
    by_process = [w for w in windows if w[2].lower().removesuffix(".exe") == process]
    if by_process:
        return by_process
    return [w for w in windows if re.search(rf"\b{re.escape(wanted)}\b", w[1].lower())]


def switch_to_app(app_name: str) -> str:
    import win32con
    import win32gui
    matches = match_windows(app_name, _windows())
    if not matches:
        raise ActionError(f"{app_name} doesn't seem to be open.")
    handle = matches[0][0]
    try:
        if win32gui.IsIconic(handle):
            win32gui.ShowWindow(handle, win32con.SW_RESTORE)
        # Windows only lets the foreground change after some input: a tap of Alt is the usual way
        _user32().keybd_event(0x12, 0, 0, 0)
        _user32().keybd_event(0x12, 0, 0x0002, 0)
        win32gui.SetForegroundWindow(handle)
    except Exception as exc:
        raise ActionError(f"I couldn't bring {app_name} to the front.") from exc
    expect(app_name)
    return ""


def close_app(app_name: str) -> str:
    import win32con
    import win32gui
    matches = match_windows(app_name, _windows())
    if not matches:
        raise ActionError(f"{app_name} doesn't seem to be open.")
    for handle, _, _ in matches:
        win32gui.PostMessage(handle, win32con.WM_CLOSE, 0, 0)
    return f"Closing {app_name}." if len(matches) == 1 else f"Closing {len(matches)} {app_name} windows."
