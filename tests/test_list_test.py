"""Offline tests for test-title shortcuts and result-column lookup.

The pages here are real ``wikitcms`` pages parsed from compact result-table
wikitext.  Only the wiki connection and parse-API boundary is faked.
"""

from __future__ import annotations

import re

import pytest

import rere.cli as cli
from rere.testcases import normalize_test_selector, test_alias as title_alias
from test_list import CURRENT, _compose_page
from test_list_matrix import MatrixWiki, _invoke, _with_text

# The same canonical title appears twice in the first section (with
# different variant names and different result columns) and once in the
# second section.  The final section holds a title that must not be found
# when lookup is narrowed to the first section.
BASE_TEXT = """Intro.
== Release-blocking environments (x86_64) ==
{| class="wikitable"
! Milestone !! Test !! Workstation !! KDE !! BIOS/UEFI
|-
| Basic
| [[QA:Testcase_some_test_name|Some test name]]
| {{result|pass|alice}}
| {{result|none}}
| {{result|fail|bob}}
|}
{| class="wikitable"
! Milestone !! Test !! Minimal !! Server
|-
| Basic
| [[QA:Testcase_some_test_name|Another variant]]
| {{result|none}}
| {{result|pass|carol}}
|}
== Release-blocking environments (aarch64) ==
{| class="wikitable"
! Milestone !! Test !! Workstation !! KDE !! Minimal
|-
| Basic
| [[QA:Testcase_some_test_name|AArch64 variant]]
| {{result|pass|dave}}
| {{result|none}}
| {{result|fail|erin}}
|}
== Additional Tests ==
{| class="wikitable"
! Milestone !! Test !! Workstation
|-
| Basic
| [[QA:Testcase_section_only|Section only]]
| {{result|none}}
|}
"""
BASE_HEADINGS = [
    ("Release-blocking environments (x86_64)", 2),
    ("Release-blocking environments (aarch64)", 3),
    ("Additional Tests", 4),
]

# A legacy title and a current title have the same suffix after their
# respective prefixes.  This represents the real collision without
# inventing a new prefix style.
COLLISION_TEXT = """Intro.
== Collision Tests ==
{| class="wikitable"
! Milestone !! Test !! Workstation
|-
| Basic
| [[QA:Testcase_Legacy_Test|Modern title]]
| {{result|none}}
|}
{| class="wikitable"
! Milestone !! Test !! Server
|-
| Basic
| [[QA:TestCases/Legacy_Test|Legacy title]]
| {{result|none}}
|}
"""
COLLISION_HEADINGS = [("Collision Tests", 2)]

# A live-Desktop-style section 2: the canonical wiki title spells the
# modern prefix with a space delimiter ("QA:Testcase window manager")
# and the row exposes exactly two result columns.
SPACE_TEXT = """Intro.
== Release-blocking desktops: x86 / x86_64 ==
{| class="wikitable"
! Milestone !! Test !! Workstation !! KDE
|-
| Alpha
| [[QA:Testcase window manager|Window manager]]
| {{result|none}}
| {{result|none}}
|}
"""
SPACE_HEADINGS = [("Release-blocking desktops: x86 / x86_64", 2)]


def _wiki(text, headings, testtype="Base"):
    wiki = MatrixWiki()
    page = _with_text(_compose_page(wiki, *CURRENT, testtype), text, headings)
    wiki.current_pages = [page]
    wiki.release_pages = [page]
    return wiki


def _blocks(output):
    """Split ``--test`` output into one block per selected row."""
    blocks = []
    for line in output.splitlines():
        match = re.match(r"^\s*Test\s*:\s*(.+?)\s*$", line)
        if match:
            blocks.append({"title": match.group(1), "lines": []})
        elif blocks:
            blocks[-1]["lines"].append(line)
    return blocks


def _label(block, label):
    pattern = re.compile(rf"^\s*{re.escape(label)}\s*:\s*(.*?)\s*$", re.IGNORECASE)
    for line in block["lines"]:
        match = pattern.match(line)
        if match:
            return match.group(1)
    return None


def _columns(block):
    collecting = False
    found = []
    for line in block["lines"]:
        if re.match(r"^\s*Result columns\s*:\s*$", line, re.IGNORECASE):
            collecting = True
            continue
        if not collecting:
            continue
        if not line.strip():
            continue
        if re.match(r"^\s*(Section|Name|Test|Result columns)\s*:", line, re.IGNORECASE):
            break
        found.append(line.strip())
    assert found, f"missing result columns in block: {block!r}"
    return found


def _assert_base_columns(blocks):
    assert [_columns(block) for block in blocks] == [
        ["Workstation", "KDE", "BIOS/UEFI"],
        ["Minimal", "Server"],
        ["Workstation", "KDE", "Minimal"],
    ]


def test_alias_suffixes_preserve_spelling_and_namespaces_stay_distinct():
    assert title_alias("QA:Testcase_Mixed_Case") == "Mixed_Case"
    assert title_alias("QA:TestCases/Legacy_Test") == "Legacy_Test"
    assert title_alias("QA:Testcase_") is None
    assert normalize_test_selector("qa testcase Mixed_Case") == (
        normalize_test_selector("QA:Testcase_Mixed_Case")
    )
    assert normalize_test_selector("QA/Testcase_Foo") != (
        normalize_test_selector("QA:Testcase_Foo")
    )
    assert normalize_test_selector("QA:TestCases/Foo") != (
        normalize_test_selector("QA:Testcase_Foo")
    )


def test_alias_prefix_strips_underscore_or_space_case_insensitively():
    """Live rows spell the modern prefix with a space or an underscore;
    either delimiter, in any case, leaves the exact suffix as the alias,
    and the legacy namespace slash still never flattens into it."""
    assert title_alias("QA:Testcase window manager") == "window manager"
    assert title_alias("qa:testcase window manager") == "window manager"
    assert title_alias("QA:TESTCASE_WINDOW_MANAGER") == "WINDOW_MANAGER"
    assert title_alias("qa:testcases/legacy_test") == "legacy_test"
    # No delimiter at all, or an empty suffix: nothing to advertise.
    assert title_alias("QA:Testcase") is None
    assert title_alias("QA:Testcase ") is None
    assert title_alias("qa:testcase_") is None
    # The suffix keeps its namespace separator rather than flattening it.
    assert title_alias("QA:Testcases/nested/Row") == "nested/Row"


def test_section_listing_keeps_title_and_name_and_appends_usable_alias(
    monkeypatch, capsys
):
    fake_wiki = _wiki(BASE_TEXT, BASE_HEADINGS)

    code, listing = _invoke(
        monkeypatch,
        capsys,
        fake_wiki,
        ["list", "--matrix", "Base", "--section", "blocking-x86"],
    )

    assert code == 0
    assert listing.err == ""
    lines = [
        line
        for line in listing.out.splitlines()
        if "QA:Testcase_some_test_name" in line
    ]
    assert len(lines) == 2
    assert "Some test name" in lines[0]
    assert "Another variant" in lines[1]
    for line in lines:
        assert "QA:Testcase_some_test_name" in line
        assert re.search(r"(?i)alias\s*:\s*some_test_name\b", line), line
    assert "QA:Testcase_section_only" not in listing.out
    assert "Workstation" not in listing.out
    assert "BIOS/UEFI" not in listing.out


def test_test_title_lists_only_result_columns_in_wiki_order(monkeypatch, capsys):
    fake_wiki = _wiki(BASE_TEXT, BASE_HEADINGS)

    code, captured = _invoke(
        monkeypatch,
        capsys,
        fake_wiki,
        ["list", "--matrix", "Base", "--test", "QA:Testcase_some_test_name"],
    )

    assert code == 0
    assert captured.err == ""
    blocks = _blocks(captured.out)
    assert [block["title"] for block in blocks] == [
        "QA:Testcase_some_test_name",
        "QA:Testcase_some_test_name",
        "QA:Testcase_some_test_name",
    ]
    sections = [_label(block, "Section") for block in blocks]
    assert "x86_64" in sections[0] and "x86_64" in sections[1]
    assert "aarch64" in sections[2]
    assert [_label(block, "Name") for block in blocks] == [
        "Some test name",
        "Another variant",
        "AArch64 variant",
    ]
    _assert_base_columns(blocks)

    # row.columns also contains "Milestone" and "Test"; only result cells
    # belong in the output.  Result statuses and users must not leak either.
    assert "Milestone" not in captured.out
    assert "{{result" not in captured.out
    for user in ("alice", "bob", "carol", "dave", "erin"):
        assert user not in captured.out
    for status in ("pass", "fail"):
        assert status not in captured.out.casefold()


@pytest.mark.parametrize(
    "selector",
    [
        "some_test_name",
        "  SOME TEST NAME  ",
        "some test name",
        "QA:Testcase_Some_Test_Name",
        "qa testcase some_test_name",
    ],
)
def test_title_or_alias_selection_normalizes_case_whitespace_and_underscores(
    monkeypatch, capsys, selector
):
    fake_wiki = _wiki(BASE_TEXT, BASE_HEADINGS)

    code, captured = _invoke(
        monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base", "--test", selector]
    )

    assert code == 0
    assert captured.err == ""
    blocks = _blocks(captured.out)
    assert len(blocks) == 3
    _assert_base_columns(blocks)


@pytest.mark.parametrize(
    "argv, expected",
    [
        (
            ["--section", "blocking-x86"],
            [
                ["Workstation", "KDE", "BIOS/UEFI"],
                ["Minimal", "Server"],
            ],
        ),
        (
            ["--section-id", "3"],
            [["Workstation", "KDE", "Minimal"]],
        ),
    ],
)
def test_section_constraints_narrow_the_test_scope(monkeypatch, capsys, argv, expected):
    fake_wiki = _wiki(BASE_TEXT, BASE_HEADINGS)

    code, captured = _invoke(
        monkeypatch,
        capsys,
        fake_wiki,
        ["list", "--matrix", "Base", *argv, "--test", "QA:Testcase_some_test_name"],
    )

    assert code == 0
    assert captured.err == ""
    blocks = _blocks(captured.out)
    assert [_columns(block) for block in blocks] == expected


@pytest.mark.parametrize("requested", ["not_a_test", "some_test"])
def test_unknown_or_partial_test_returns_3_with_suggestions_and_no_stdout(
    monkeypatch, capsys, requested
):
    fake_wiki = _wiki(BASE_TEXT, BASE_HEADINGS)

    code, captured = _invoke(
        monkeypatch,
        capsys,
        fake_wiki,
        ["list", "--matrix", "Base", "--test", requested],
    )

    assert code == 3
    assert captured.out == ""
    assert "QA:Testcase_some_test_name" in captured.err
    assert "some_test_name" in captured.err


def test_narrowed_lookup_does_not_fall_back_to_another_section(monkeypatch, capsys):
    fake_wiki = _wiki(BASE_TEXT, BASE_HEADINGS)

    code, captured = _invoke(
        monkeypatch,
        capsys,
        fake_wiki,
        [
            "list",
            "--matrix",
            "Base",
            "--section",
            "blocking-x86",
            "--test",
            "QA:Testcase_section_only",
        ],
    )

    assert code == 3
    assert captured.out == ""
    candidates = [
        line for line in captured.err.splitlines() if line.startswith("  ")
    ]
    assert candidates
    assert all("QA:Testcase_section_only" not in line for line in candidates)
    assert any("QA:Testcase_some_test_name" in line for line in candidates)


def test_test_requires_matrix_before_any_wiki_access(monkeypatch, capsys):
    def no_wiki(*args, **kwargs):
        raise AssertionError("usage errors must be reported before constructing Wiki")

    monkeypatch.setattr(cli, "Wiki", no_wiki)
    with pytest.raises(SystemExit) as exc:
        cli.main(["list", "--test", "QA:Testcase_some_test_name"])

    captured = capsys.readouterr()
    assert exc.value.code == 2
    assert captured.out == ""
    assert "usage:" in captured.err.lower()


def test_space_delimited_testcase_advertises_a_usable_alias(monkeypatch, capsys):
    """A real live-Desktop row spells the canonical title with a space
    after the QA:Testcase prefix; the section listing must still show
    the exact suffix as the test's shortcut."""
    fake_wiki = _wiki(SPACE_TEXT, SPACE_HEADINGS, testtype="Desktop")

    code, listing = _invoke(
        monkeypatch,
        capsys,
        fake_wiki,
        ["list", "--matrix", "Desktop", "--section-id", "2"],
    )

    assert code == 0
    assert listing.err == ""
    line = next(
        line for line in listing.out.splitlines()
        if "QA:Testcase window manager" in line
    )
    assert "Window manager" in line
    assert re.search(r"(?i)alias\s*:\s*window manager\b", line), line


@pytest.mark.parametrize(
    "selector",
    [
        "window_manager",
        "window manager",
        "QA:Testcase window manager",
        "QA:Testcase_window_manager",
    ],
)
def test_shortcut_resolves_space_delimited_testcase_to_both_columns(
    monkeypatch, capsys, selector
):
    """The advertised suffix resolves with underscores or spaces, exactly
    like the user's --test window_manager, and lists both real result
    columns of the row."""
    fake_wiki = _wiki(SPACE_TEXT, SPACE_HEADINGS, testtype="Desktop")

    code, captured = _invoke(
        monkeypatch,
        capsys,
        fake_wiki,
        ["list", "--matrix", "Desktop", "--section-id", "2", "--test", selector],
    )

    assert code == 0, captured.err
    assert captured.err == ""
    blocks = _blocks(captured.out)
    assert [block["title"] for block in blocks] == ["QA:Testcase window manager"]
    assert _columns(blocks[0]) == ["Workstation", "KDE"]
    assert _label(blocks[0], "Name") == "Window manager"


def test_colliding_aliases_are_not_advertised_but_full_titles_still_work(
    monkeypatch, capsys
):
    fake_wiki = _wiki(COLLISION_TEXT, COLLISION_HEADINGS)

    code, listing = _invoke(
        monkeypatch,
        capsys,
        fake_wiki,
        ["list", "--matrix", "Base", "--section-id", "2"],
    )
    assert code == 0
    assert listing.err == ""
    for title in ("QA:Testcase_Legacy_Test", "QA:TestCases/Legacy_Test"):
        line = next(line for line in listing.out.splitlines() if title in line)
        assert not re.search(r"(?i)alias\s*:\s*legacy_test\b", line), line

    code, ambiguous = _invoke(
        monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base", "--test", "Legacy_Test"]
    )
    assert code == 3
    assert ambiguous.out == ""
    assert "QA:Testcase_Legacy_Test" in ambiguous.err
    assert "QA:TestCases/Legacy_Test" in ambiguous.err

    for title, expected in (
        ("QA:Testcase_Legacy_Test", ["Workstation"]),
        ("QA:TestCases/Legacy_Test", ["Server"]),
    ):
        code, selected = _invoke(
            monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base", "--test", title]
        )
        assert code == 0, selected.err
        assert selected.err == ""
        blocks = _blocks(selected.out)
        assert len(blocks) == 1
        assert blocks[0]["title"] == title
        assert _columns(blocks[0]) == expected
