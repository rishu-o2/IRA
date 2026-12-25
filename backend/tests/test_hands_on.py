"""Clicking and filling in by name: which element is meant, and what is never done."""
import pytest

from ira import hands_on as H
from ira.actions import ActionError
from ira.capabilities import CAPABILITIES, ActionExecutor


def names(*n):
    return [(x, i) for i, x in enumerate(n)]


def test_the_element_that_was_meant():
    page = names("Search", "Search settings", "Next page", "Open report January", "Open report March", "")
    assert H.best("search", page)[0] == "Search" and H.best("the next page button", page)[0] == "Next page"
    assert H.best("report march", page)[0] == "Open report March" and H.best("banana", page) is None
    with pytest.raises(ActionError):
        H.best("open report", page)
    assert H.best("save", names("Save", "Save"))[1] == 0            # the same name twice: the first


def test_what_needs_a_yes_and_what_is_never_filled_in():
    for name in ("Send", "Pay now", "Place order", "Delete account", "Submit", "Sign out", "Accept all"):
        assert H.risky(name), name
    for name in ("Search", "Next", "Show prices", "Menu", "Settings", "Home"):
        assert not H.risky(name), name
    for box in ("Password", "Card number", "CVV", "Enter OTP", "UPI ID"):
        assert H.secret(box)
        with pytest.raises(ActionError):
            H.fill_in(box, "x")
    assert not H.secret("Search") and not H.secret("City")


def test_the_owner_is_asked_through_the_executor(monkeypatch):
    seen = []
    monkeypatch.setattr(H, "click_on", lambda name, agreed=None: seen.append(agreed("click Pay now") if agreed else None) or "ok")
    for confirm, answer in ((None, None), (lambda q: True, True), (lambda q: False, False)):
        assert ActionExecutor("laptop", confirm).execute_one({"capability": "click_on", "args": {"name": "Pay now"}}) == (True, "ok")
        assert seen.pop() is answer
    assert CAPABILITIES["click_on"].asks


def test_terminals_and_security_prompts_are_left_alone():
    for exe in ("cmd.exe", "WindowsTerminal.exe", "powershell.exe", "consent.exe", "CredentialUIBroker.exe"):
        assert H._KEEP_OUT.match(exe)
    assert not H._KEEP_OUT.match("chrome.exe") and H._BROWSERS.match("chrome.exe") and not H._BROWSERS.match("notepad.exe")


def test_a_visit_to_a_website_lasts_while_steps_follow_and_ends_with_an_app(monkeypatch):
    from ira import desk
    now = [1000.0]
    monkeypatch.setattr(H.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(H, "_browser", lambda: (7, "Shop"))
    H.site_opened()
    for _ in range(4):
        now[0] += H.SITE_SECONDS - 5
        assert H._window() == (7, "Shop")
        H._worked()
    desk.expect("notepad")
    assert now[0] - H._site_at > H.SITE_SECONDS
    desk._expected = ("", 0.0)
