"""Files IRA makes: what the text becomes. (Word and PowerPoint themselves aren't started in tests.)"""
import pytest

from ira import office
from ira.actions import ActionError
from ira.capabilities import CAPABILITIES, brain_capabilities


def test_markdown_becomes_the_parts_of_a_document():
    parts = office.blocks("# T\n\n## One\nSome **bold** text.\n- a `b`\n1. first\n2) second\n### Small\n| x | y |\n|---|:--|\n| 1 | 2 |\n---\n[site](http://x.y)")
    assert [(p.kind, p.text) for p in parts if p.kind != "table"] == [
        ("title", "T"), ("heading", "One"), ("text", "Some bold text."), ("bullet", "a b"), ("number", "first"), ("number", "second"), ("small", "Small"), ("text", "site")]
    assert [p.rows for p in parts if p.kind == "table"] == [[["x", "y"], ["1", "2"]]]
    assert office.plain("5 * 3 * 2") == "5 * 3 * 2"


def test_slides_with_notes_tables_and_never_too_many_points():
    deck = office.slides("# T\n## A\n- one\nNotes: say hello\n## B\n| x |\n|--|\n| 1 |\n## C\n" + "\n".join(f"- p{i}" for i in range(11)))
    assert [(s.title, len(s.lines)) for s in deck] == [("A", 1), ("B", 0), ("C", 8), ("C (continued)", 3)]
    assert deck[0].notes == "say hello" and deck[1].rows == [["x"], ["1"]]
    assert len(office.slides("\n".join(f"## s{i}\n- x" for i in range(99)))) == office.MAX_SLIDES


def test_a_file_is_never_replaced_and_names_are_safe(tmp_path):
    first = office.target('CPU: "a/b" ..\\..\\x?', "word", tmp_path)
    assert first.parent == tmp_path and first.name == "CPU a b .. .. x.docx"
    first.write_text("mine")
    assert office.target('CPU: "a/b" ..\\..\\x?', "word", tmp_path).name == "CPU a b .. .. x (2).docx"
    assert office.target("...", "pdf", tmp_path).name == "IRA document.pdf" and office.target("CON", "pdf", tmp_path).name == "CON document.pdf"


def test_only_known_kinds_and_only_this_text_may_be_long():
    with pytest.raises(ActionError):
        office.make_document("exe", "x", "y")
    make = CAPABILITIES["make_document"]
    make.validate({"kind": "word", "title": "x", "content": "y" * 50_000})
    with pytest.raises(ValueError):
        make.validate({"kind": "word", "title": "x" * 3000, "content": "y"})
    assert "ONLY a short plan" in next(c for c in brain_capabilities() if c["name"] == "make_document")["description"][:200]
