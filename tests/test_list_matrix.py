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


# Section aliases and ``--section`` / ``--section-id`` selection.

_ID = re.compile(r"\[(\d+)\]")
_ALIAS = re.compile(r"\(alias:\s*([a-z0-9]+(?:-[a-z0-9]+)*)\)", re.IGNORECASE)
_TESTCASE = re.compile(r"QA[:/]Testcase_[A-Za-z0-9_]+")

def _testcase(slug, name=None, status="pass"):
    return (f"QA:Testcase_{slug}", name, status)


def _wikitable(rows):
    lines = ['{| class="wikitable"', "! Milestone !! Test !! x86_64 !! UEFI"]
    for testcase, name, status in rows:
        lines += ["|-", "| Basic", f"| [[{testcase}|{name or testcase}]]",
                  f"| {{{{result|{status}|alice}}}}"]
    return "\n".join(lines + ["|}"])


def _visible(heading):
    return " ".join(re.sub(r"<[^>]+>", "", heading).split())


def _rows(alias, rows):
    return rows or [_testcase(alias.replace("-", "_"))]


def _sections(cases):
    return [
        (secid, heading, _rows(alias, rows))
        for secid, (heading, alias, rows) in enumerate(cases, start=2)
    ]


def _matrix_page(site, testtype, sections):
    raw = "\n".join(f"== {h} ==\n{_wikitable(r)}" for _, h, r in sections) + "\n"
    headings = [(heading, secid) for secid, heading, _ in sections]
    return _with_text(_compose_page(site, *CURRENT, testtype), raw, headings)


def _forbid_edit(*args, **kwargs):
    raise AssertionError("`rere list` must not edit wiki pages")


class FixtureWiki(MatrixWiki):
    def __init__(self, matrices):
        FakeWiki.__init__(self)
        self.sections_for = {}
        self.current_pages = [
            _matrix_page(self, testtype, sections)
            for testtype, sections in matrices.items()
        ]
        for page in self.current_pages:
            page.save = _forbid_edit
        self.release_pages = list(self.current_pages)


def _invoke(monkeypatch, capsys, wiki, argv):
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: wiki)
    return cli.main(argv), capsys.readouterr()


def _section_line(output, heading):
    matches = [line for line in output.splitlines() if heading in line and _ID.search(line)]
    assert len(matches) == 1, f"expected one listing line for {heading!r}:\n{output}"
    return matches[0]


def _alias_from_line(line):
    match = _ALIAS.search(line)
    return match.group(1) if match else None


def _test_titles(output):
    return _TESTCASE.findall(output)


def _selected_section_line(output):
    for line in output.splitlines():
        if re.search(r"(?i)\b(?:selected\s+)?section\s*:", line):
            return line
    pytest.fail(f"missing selected-section line in output:\n{output}")


CASES = {  # raw heading, alias, optional explicit rows (default derives from alias)

    "Base": [
        ("Release-blocking environments (x86_64)", "blocking-x86", None),
        ("Release-blocking environments (aarch64)", "blocking-aarch", None),
        ("RPM-based non-blocking environments (x86_64)", "rpm-x86", None),
        ("RPM-based non-blocking environments (aarch64)", "rpm-aarch", None),
        ("rpm-ostree-based non-blocking environments (x86_64)", "ostree-x86", None),
        ("rpm-ostree-based non-blocking environments (aarch64)", "ostree-aarch", None),
    ],
    "Desktop": [
        ("Release-blocking desktops: <b>x86 / x86_64</b>", "blocking-x86",
         [_testcase("desktop_boot", "Desktop boot"), _testcase("desktop_login", "Desktop login", "fail")]),
        ("Release-blocking desktops: <b>aarch64</b>", "blocking-aarch", None),
        ("Non release-blocking desktops: <b>x86 / x86_64</b>", "nonblocking-x86", None),
        ("Non release-blocking desktops: <b>aarch64</b>", "nonblocking-aarch", None),
        ("Sugar (non-blocking, all arches)", "sugar", None),
    ],
    "Cloud": [("<b>x86_64</b>", "x86", None), ("<b>aarch64</b>", "aarch", None)],
    "Installation": [
        ("Default boot and install (x86_64)", "boot-x86", None),
        ("Default boot and install (aarch64)", "boot-aarch", None),
        ("AArch64 disk images", "disk-images-aarch", None),
        ("Fedora Media Writer", "media-writer", None),
        ("Guided  storage   shrinking", "guided-storage-shrinking", None),
    ],
    "Server": [
        ("Domain joining tests: <b>Active Directory</b>", "join-ad", None),
        ("Domain joining tests: <b>FreeIPA</b>", "join-freeipa", None),
        ("FreeIPA server installation and functionality tests", "freeipa-server", None),
        ("PostgreSQL server installation and functionality tests", "postgresql", None),
    ],
    "Security Lab": [("<b>Test Matrix</b>", "test-matrix", None)],
}


@pytest.mark.parametrize("matrix", CASES)
def test_aliases_are_listed_selectable_and_round_trip(monkeypatch, capsys, matrix):
    cases = CASES[matrix]
    fake_wiki = FixtureWiki({matrix: _sections(cases)})

    code, listing = _invoke(monkeypatch, capsys, fake_wiki, ["list", "--matrix", matrix])
    assert code == 0
    assert listing.err == ""
    assert "<b>" not in listing.out

    for heading, alias, explicit_rows in cases:
        visible = _visible(heading)
        line = _section_line(listing.out, visible)
        assert _alias_from_line(line) == alias, line
        expected = [row[0] for row in _rows(alias, explicit_rows)]

        code, selected = _invoke(
            monkeypatch, capsys, fake_wiki, ["list", "--matrix", matrix, "--section", alias]
        )
        assert code == 0, selected.err
        assert selected.err == ""
        assert _test_titles(selected.out) == expected
        assert re.search(rf"(?im)^\s*matrix\s*:\s*{re.escape(matrix)}\s*$", selected.out)
        assert f"Test Results:Fedora 43 RC 1.2 {matrix}" in selected.out
        assert visible in _selected_section_line(selected.out)
        for testcase, name, _status in _rows(alias, explicit_rows):
            if name and name != testcase:
                assert name in next(line for line in selected.out.splitlines() if testcase in line)
        # Full visible heading, case-folded, padded, and underscored.
        full = "  " + visible.replace(" ", "_").upper() + "  "
        code, by_heading = _invoke(
            monkeypatch, capsys, fake_wiki, ["list", "--matrix", matrix, "--section", full]
        )
        assert code == 0, by_heading.err
        assert _test_titles(by_heading.out) == expected

    assert "{{result" not in selected.out and "alice" not in selected.out
    assert "UEFI" not in selected.out
    assert fake_wiki.login_calls == 0
    _assert_no_release_scan(fake_wiki)


@pytest.mark.parametrize("requested", ["x8", "no such section"])
def test_partial_or_unknown_section_reports_actual_cloud_headings(monkeypatch, capsys, requested):
    fake_wiki = FixtureWiki({"Cloud": _sections(CASES["Cloud"])})
    code, captured = _invoke(
        monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Cloud", "--section", requested]
    )

    assert code == 3
    assert captured.out == ""
    assert "x86_64" in captured.err
    assert "aarch64" in captured.err
    assert fake_wiki.login_calls == 0
    _assert_no_release_scan(fake_wiki)


@pytest.mark.parametrize("argv", [
    ["list", "--section", "x86"],
    ["list", "--section-id", "2"],
    ["list", "--matrix", "Cloud", "--section", "x86", "--section-id", "2"],
])
def test_section_option_usage_errors_before_any_wiki_access(monkeypatch, capsys, argv):
    def no_wiki(*args, **kwargs):
        raise AssertionError("usage errors must be reported before constructing Wiki")

    monkeypatch.setattr(cli, "Wiki", no_wiki)
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    captured = capsys.readouterr()
    assert exc.value.code == 2
    assert captured.out == ""
    assert "usage:" in captured.err.lower()


def test_section_id_selects_one_of_two_identical_headings(monkeypatch, capsys):
    sections = [(2, "Test Areas", [_testcase("duplicate_first")]),
                (4, "Test Areas", [_testcase("duplicate_second")])]
    fake_wiki = FixtureWiki({"Base": sections})

    code, listing = _invoke(monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base"])
    assert code == 0
    assert listing.err == ""
    lines = [line for line in listing.out.splitlines() if "Test Areas" in line]
    assert any(_ID.search(line).group(1) == "2" for line in lines)
    assert any(_ID.search(line).group(1) == "4" for line in lines)
    assert all(_alias_from_line(line) != "test-areas" for line in lines)

    code, ambiguous = _invoke(
        monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base", "--section", "test areas"]
    )
    assert code == 3
    assert ambiguous.out == ""
    assert "Test Areas" in ambiguous.err
    assert "2" in ambiguous.err and "4" in ambiguous.err

    code, selected = _invoke(
        monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base", "--section-id", "4"]
    )
    assert code == 0
    assert selected.err == ""
    assert _test_titles(selected.out) == ["QA:Testcase_duplicate_second"]
    assert "4" in _selected_section_line(selected.out)

    assert fake_wiki.login_calls == 0
    _assert_no_release_scan(fake_wiki)


def test_blank_heading_uses_display_fallback_but_gets_no_alias(monkeypatch, capsys):
    fake_wiki = FixtureWiki({"Base": [(2, "", [_testcase("untitled")])]})

    code, listing = _invoke(monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base"])
    assert code == 0
    line = _section_line(listing.out, "(untitled section)")
    assert _alias_from_line(line) is None

    code, selected = _invoke(
        monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base", "--section-id", "2"]
    )
    assert code == 0
    assert "Section: [2] (untitled section)" in selected.out
    assert _test_titles(selected.out) == ["QA:Testcase_untitled"]


def test_aliases_are_stable_under_reorder_and_renumber(monkeypatch, capsys):
    cases = CASES["Desktop"]
    expected = {_visible(heading): alias for heading, alias, _ in cases}
    reordered = [(7 + i, heading, _rows(alias, rows))
                 for i, (heading, alias, rows) in enumerate(reversed(cases))]
    found = []
    for sections in (_sections(cases), reordered):
        code, captured = _invoke(
            monkeypatch, capsys, FixtureWiki({"Desktop": sections}), ["list", "--matrix", "Desktop"])
        assert code == 0
        found.append({h: _alias_from_line(_section_line(captured.out, h)) for h in expected})
    assert found == [expected, expected]


def test_slug_collision_fails_closed_but_full_titles_work(monkeypatch, capsys):
    sections = [(2, "Foo Bar", [_testcase("foo_bar")]),
                (3, "Foo/Bar", [_testcase("foo_slash")])]
    fake_wiki = FixtureWiki({"Base": sections})

    code, listing = _invoke(monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base"])
    assert code == 0
    for heading in ("Foo Bar", "Foo/Bar"):
        assert _alias_from_line(_section_line(listing.out, heading)) != "foo-bar"

    code, ambiguous = _invoke(
        monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base", "--section", "foo-bar"]
    )
    assert code == 3
    assert ambiguous.out == ""
    assert "Foo Bar" in ambiguous.err and "Foo/Bar" in ambiguous.err

    for heading, testcase in (("Foo Bar", "QA:Testcase_foo_bar"), ("Foo/Bar", "QA:Testcase_foo_slash")):
        code, selected = _invoke(
            monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base", "--section", heading]
        )
        assert code == 0
        assert selected.err == ""
        assert _test_titles(selected.out) == [testcase]


def test_reserved_curated_alias_never_rebinds_to_literal_heading(monkeypatch, capsys):
    sections = [(2, "blocking-x86", [_testcase("blocking_unrelated")])]
    fake_wiki = FixtureWiki({"Base": sections})

    code, listing = _invoke(monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base"])
    assert code == 0
    assert _alias_from_line(_section_line(listing.out, "blocking-x86")) != "blocking-x86"

    code, reserved = _invoke(
        monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base", "--section", "blocking-x86"]
    )
    assert code == 3
    assert reserved.out == ""

    code, selected = _invoke(
        monkeypatch, capsys, fake_wiki, ["list", "--matrix", "Base", "--section-id", "2"]
    )
    assert code == 0
    assert selected.err == ""
    assert _test_titles(selected.out) == ["QA:Testcase_blocking_unrelated"]
    assert fake_wiki.login_calls == 0
    _assert_no_release_scan(fake_wiki)
