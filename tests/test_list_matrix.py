"""Offline tests for ``rere list --matrix``.

The fixture below is a small but genuine wikitext result page.  The fake
wiki only supplies the sections and raw text that ``wikitcms`` would get
from the API; ``ComposePage.get_resultrows()`` itself does the parsing.
No test contacts a wiki or logs in.
"""

from __future__ import annotations

import re

import pytest

import rere.cli as cli
from test_list import CURRENT, FakeWiki, _compose_page, _plain_page

# Section 2 has two physical result tables (and a placeholder in one
# column), section 3 is prose only, and section 4 repeats the heading but
# is a different wiki section with a placeholder-only row.
RICH_TEXT = """Intro text.
== Key ==
Some key text.
== Test Areas ==
{| class="wikitable"
! Test !! x86_64 !! UEFI
|-
| [[QA:Testcase_install]]
| {{result|none}}
| {{result|pass|alice}}
|-
| [[QA:Testcase_boot|Boot test]]
| {{result|fail|bob}}
| {{result|none}}
|}
{| class="wikitable"
! Test !! x86_64
|-
| [[QA:Testcase_second_table]]
| {{result|pass|dave}}
|}
== Notes ==
This section has prose but no result table.
== Test Areas ==
{| class="wikitable"
! Test !! x86_64
|-
| [[QA:Testcase_storage]]
| {{result|none}}
|}
"""
RICH_SECTIONS = [("Key", 1), ("Test Areas", 2), ("Notes", 3), ("Test Areas", 4)]

EMPTY_TEXT = """Intro text.
== Key ==
Some key text.
== Notes ==
No result tables yet.
"""
EMPTY_SECTIONS = [("Key", 1), ("Notes", 2)]

# A listed section must show both the original heading and exactly one wiki
# section ID on the same line; the surrounding punctuation is left to the
# implementation.  ``Notes`` is included so a prose-only section cannot slip
# in unnoticed.
_KNOWN_HEADINGS = ("Test Areas", "Notes")
_NUMBER = re.compile(r"(?<!\d)\d+(?!\d)")


def _with_text(page, raw, headings):
    """Register fake parse-API sections and text for a real wikitcms page."""
    sections = []
    position = 0
    for heading, index in headings:
        marker = f"== {heading} =="
        position = raw.index(marker, position)
        sections.append({"line": heading, "index": index, "byteoffset": position})
        position += len(marker)

    text_calls = []

    def text():
        text_calls.append(raw)
        return raw

    page.site.sections_for[page.name] = sections
    page.text = text
    page.text_calls = text_calls
    return page


def _fixture_page(site, testtype, raw=RICH_TEXT, headings=RICH_SECTIONS, redirect=False):
    page = _compose_page(site, *CURRENT, testtype, redirect=redirect)
    return _with_text(page, raw, headings)


class MatrixWiki(FakeWiki):
    """Current event with real pages carrying offline sections and text."""

    def __init__(self):
        super().__init__()
        self.sections_for = {}
        summary = _plain_page(self, "Test Results:Fedora 43 RC 1.2 Summary")
        _with_text(summary, EMPTY_TEXT, EMPTY_SECTIONS)
        self.current_pages = [
            _fixture_page(self, "Installation"),
            _fixture_page(self, "Base", raw=EMPTY_TEXT, headings=EMPTY_SECTIONS),
            _fixture_page(self, "Redirected", redirect=True),
            summary,
        ]
        self.release_pages = [*self.current_pages, *self.older_pages]

    def api(self, action, **kwargs):
        """Supply the parse API response used by wikitcms's sections property."""
        if action == "parse" and kwargs.get("prop") == "sections":
            return {"parse": {"sections": self.sections_for.get(kwargs.get("page"), [])}}
        raise AssertionError(f"unexpected wiki API call: {action} {kwargs}")


class SpaceNameWiki(MatrixWiki):
    def __init__(self):
        super().__init__()
        self.current_pages = [_fixture_page(self, "Workstation Live")]
        self.release_pages = list(self.current_pages)


class AmbiguousWiki(MatrixWiki):
    def __init__(self):
        super().__init__()
        self.current_pages = [
            _fixture_page(self, "Installation"),
            _fixture_page(self, "installation"),
        ]
        self.release_pages = list(self.current_pages)


def _section_entries(output):
    entries = []
    for line in output.splitlines():
        heading = next(
            (heading for heading in _KNOWN_HEADINGS if heading in line), None
        )
        if heading is None:
            continue
        numbers = _NUMBER.findall(line)
        if len(numbers) == 1:
            entries.append((int(numbers[0]), heading))
    return entries


def _text_call_count(wiki):
    return sum(
        len(page.text_calls)
        for page in wiki.current_pages
        if hasattr(page, "text_calls")
    )


def _assert_no_release_scan(wiki):
    assert wiki.allresults_calls, "the current event's pages were never listed"
    # Only the current event's own prefix may be scanned.  In particular
    # ``--matrix`` must not call ``allresults`` for the whole release.
    assert all(
        call["prefix"] == "Fedora 43 RC 1.2 " for call in wiki.allresults_calls
    ), wiki.allresults_calls


def test_matrix_lists_only_result_sections_in_wiki_order(monkeypatch, capsys):
    fake_wiki = MatrixWiki()
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: fake_wiki)

    exit_code = cli.main(["list", "--matrix", "installation"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""

    # The canonical matrix name and the concrete page (not ``Current``) are
    # shown, even though the requested name differed in case.
    assert re.search(r"(?im)^\s*matrix\s*:\s*Installation\s*$", captured.out)
    assert "Test Results:Fedora 43 RC 1.2 Installation" in captured.out

    # One entry per wiki section, in page order.  Both physical tables in
    # section 2 are grouped, the prose-only Notes section is omitted, and
    # the repeated heading is kept as a separate section because its
    # section ID differs.
    assert _section_entries(captured.out) == [
        (2, "Test Areas"),
        (4, "Test Areas"),
    ]

    assert fake_wiki.login_calls == 0
    assert _text_call_count(fake_wiki) == 1
    _assert_no_release_scan(fake_wiki)


def test_matrix_matching_trims_and_allows_underscore_for_space(monkeypatch, capsys):
    fake_wiki = SpaceNameWiki()
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: fake_wiki)

    exit_code = cli.main(["list", "--matrix", "  workstation_live  "])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""
    assert re.search(r"(?im)^\s*matrix\s*:\s*Workstation Live\s*$", captured.out)
    assert "Test Results:Fedora 43 RC 1.2 Workstation Live" in captured.out
    assert _section_entries(captured.out) == [
        (2, "Test Areas"),
        (4, "Test Areas"),
    ]
    assert fake_wiki.login_calls == 0
    assert _text_call_count(fake_wiki) == 1
    _assert_no_release_scan(fake_wiki)


def test_matrix_without_result_tables_succeeds_with_explicit_message(
    monkeypatch, capsys
):
    fake_wiki = MatrixWiki()
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: fake_wiki)

    exit_code = cli.main(["list", "--matrix", "Base"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""
    assert "Test Results:Fedora 43 RC 1.2 Base" in captured.out
    assert "no test-result tables" in captured.out.lower()
    assert _section_entries(captured.out) == []
    assert fake_wiki.login_calls == 0
    _assert_no_release_scan(fake_wiki)


@pytest.mark.parametrize(
    "requested",
    [
        "",  # no complete name
        "Install",  # partial name
        "Redirected",  # redirect page, not a matrix
        "Summary",  # non-validation page, not a matrix
        "Template:Installation test matrix",  # template-like page
    ],
)
def test_unknown_matrix_returns_3_without_fetching_page_body(
    monkeypatch, capsys, requested
):
    fake_wiki = MatrixWiki()
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: fake_wiki)

    exit_code = cli.main(["list", "--matrix", requested])
    captured = capsys.readouterr()

    assert exit_code == 3
    assert captured.out == ""
    assert captured.err
    # The error lists the names that may actually be selected.
    assert "Installation" in captured.err
    assert "Base" in captured.err
    assert _text_call_count(fake_wiki) == 0
    assert fake_wiki.login_calls == 0
    _assert_no_release_scan(fake_wiki)


def test_ambiguous_matrix_returns_3_with_candidates_without_fetching_body(
    monkeypatch, capsys
):
    fake_wiki = AmbiguousWiki()
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: fake_wiki)

    exit_code = cli.main(["list", "--matrix", "INSTALLATION"])
    captured = capsys.readouterr()

    assert exit_code == 3
    assert captured.out == ""
    assert captured.err
    # Both complete names match the same normalized request.
    assert "Installation" in captured.err
    assert "installation" in captured.err
    assert _text_call_count(fake_wiki) == 0
    assert fake_wiki.login_calls == 0
    _assert_no_release_scan(fake_wiki)
