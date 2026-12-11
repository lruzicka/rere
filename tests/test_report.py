"""Offline CLI tests for ``rere report`` (usage, config, dry-run, target).

Only the wiki boundary is replaced: ``ReportWiki`` backs a store of page
texts with real ``wikitcms`` pages, recomputing parse-API section offsets
from the current text like a real per-revision parse.  All parsing and
the ``{{result}}`` template come from the real library.  No test
contacts a wiki, logs in, stores credentials, or edits outside the store.
"""

from __future__ import annotations

import re

import mwclient.errors
import pytest
from wikitcms.event import ComposeEvent
from wikitcms.result import Result

import rere.cli as cli
from test_list import CURRENT, _compose_page
from test_list_matrix import MatrixWiki

HOST = "fedoraproject.org"
STAGING_HOST = "stg.fedoraproject.org"
BASE_TITLE = f"Test Results:Fedora {CURRENT[0]} {CURRENT[1]} {CURRENT[2]} Base"

# A small but genuine result page: section 2 (x86_64) holds two rows for
# QA:Testcase_install with distinct names, one row for QA:Testcase_boot and
# two columns whose names differ by underscore vs space (alice already
# reported in one).  Section 3 (aarch64) has a single-column row whose cell
# holds ``Existing``'s result, for case-insensitive duplicate checks.
# Section 4 repeats one row label twice with disjoint columns, as some real
# matrices do, which must stay a valid and confirmable target.
REPORT_TEXT = """Intro.
== Release-blocking environments (x86_64) ==
{| class="wikitable"
! Milestone !! Test !! Workstation !! x86_64 BIOS
|-
| Basic
| [[QA:Testcase_install|Install default]]
| {{result|none}}
| {{result|none}}
|-
| Basic
| [[QA:Testcase_install|Install minimal]]
| {{result|fail|alice|213456}}
| {{result|none}}
|-
| Final
| [[QA:Testcase_boot|Boot default]]
| {{result|none}}
| {{result|none}}
|}
== Release-blocking environments (aarch64) ==
{| class="wikitable"
! Milestone !! Test !! Minimal
|-
| Basic
| [[QA:Testcase_boot]]
| {{result|pass|Existing}}
|}
== AArch64 disk images ==
{| class="wikitable"
! Milestone !! Test !! Minimal
|-
| Basic
| [[QA:Testcase_install_images|Image boot]]
| {{result|none}}
|}
{| class="wikitable"
! Milestone !! Test !! Server
|-
| Final
| [[QA:Testcase_install_images|Image boot]]
| {{result|none}}
|}
"""
REPORT_HEADINGS = [
    ("Release-blocking environments (x86_64)", 2),
    ("Release-blocking environments (aarch64)", 3),
    ("AArch64 disk images", 4),
]

DESKTOP_TITLE = f"Test Results:Fedora {CURRENT[0]} {CURRENT[1]} {CURRENT[2]} Desktop"

# A live-Desktop-style page: section 2 holds one row whose canonical
# title spells the QA:Testcase prefix with a space delimiter, and that
# row exposes exactly two result columns, so no column may be guessed.
DESKTOP_TEXT = """Intro.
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
DESKTOP_HEADINGS = [("Release-blocking desktops: x86 / x86_64", 2)]


class FakePageList:
    """Page-listing edge: each access builds a fresh page from the store."""

    def __init__(self, wiki):
        self._wiki = wiki

    def __getitem__(self, title):
        if self._wiki.page_read_error is not None:
            raise self._wiki.page_read_error
        self._wiki.page_reads.append(title)
        self._wiki.call_log.append(("pages", title))
        return self._wiki.build_page(title)


class ReportWiki:
    """Real ``ComposePage`` objects over a stored text: ``text()`` reads
    the store, ``save()`` commits (or fails on demand), the parse API
    recomputes offsets, and ``login()`` records/refuses/fails without
    any credentials."""

    def __init__(self, text=None, headings=None, title=BASE_TITLE):
        self.text_store = {title: text or REPORT_TEXT}
        self.initial_store = dict(self.text_store)
        self.headings = {title: headings or REPORT_HEADINGS}
        self.pages = FakePageList(self)
        self.host = ("https", HOST)
        self.login_mode = "forbid"  # forbid | ok | fail
        self.login_error = None
        self.page_read_error = None
        self.redirect_titles = set()
        self.login_calls = 0
        self.username = None
        self.call_log = []
        self.saves = []
        self.page_reads = []
        self.allresults_calls = []
        self.current_event_calls = 0
        self.has_current_event = True
        self.event_error = None
        self.save_mode = "ok"
        self.current_pages = [self.build_page(title) for title in self.text_store]

    def build_page(self, title):
        if title not in self.text_store:
            raise KeyError(f"no such page in the fake wiki: {title!r}")
        page = _compose_page(
            self, *CURRENT, title.rsplit(" ", 1)[1],
            redirect=title in self.redirect_titles,
        )

        def text():
            return self.text_store[title]

        def save(newtext, summary, *args, **kwargs):
            self.call_log.append("save")
            if self.save_mode == "fail":
                raise mwclient.errors.APIError(
                    "ratelimited", "edit rate limit exceeded", {}
                )
            self.saves.append({"title": title, "text": newtext, "summary": summary})
            self.text_store[title] = newtext

        page.text = text
        page.save = save
        return page

    def api(self, action, **kwargs):
        """Fake parse API edge used by the wikitcms sections property."""
        if action == "parse" and kwargs.get("prop") == "sections":
            raw = self.text_store[kwargs["page"]]
            sections = []
            for heading, index in self.headings[kwargs["page"]]:
                marker = f"== {heading} =="
                sections.append(
                    {"line": heading, "index": index, "byteoffset": raw.index(marker)}
                )
            return {"parse": {"sections": sections}}
        raise AssertionError(f"unexpected wiki API call: {action} {kwargs!r}")

    def get_current_event(self, dist="Fedora"):
        self.current_dist = dist
        self.current_event_calls += 1
        self.call_log.append("current_event")
        if self.event_error is not None:
            raise self.event_error
        if not self.has_current_event:
            return None
        return ComposeEvent(self, release="43", milestone="RC", compose="1.2")

    def allresults(self, prefix=None, start=None, redirects="all", end=None):
        self.allresults_calls.append(prefix)
        if prefix == "Fedora 43 RC 1.2 ":
            return iter(self.current_pages)
        return iter(())

    def login(self, *args, **kwargs):
        self.login_calls += 1
        self.call_log.append("login")
        if self.login_error is not None:
            raise self.login_error
        if self.login_mode == "forbid":
            raise AssertionError("this command must not log in")
        if self.login_mode == "fail":
            raise mwclient.errors.APIError("login", "Cannot log in", {})
        self.username = "fakeuser"


def _spy_page(page):
    """Record ``get_resultrows`` outputs and ``add_result`` calls on a page."""
    add_calls = []
    row_parses = []
    real_get_resultrows = page.get_resultrows
    real_add_result = page.add_result

    def get_resultrows(*args, **kwargs):
        rows = real_get_resultrows(*args, **kwargs)
        row_parses.append(list(rows))
        return rows

    def add_result(result, row, env, allowdupe=False, **kwargs):
        add_calls.append((result, row, env, allowdupe))
        return real_add_result(result, row, env, allowdupe=allowdupe, **kwargs)

    page.get_resultrows = get_resultrows
    page.add_result = add_result
    return add_calls, row_parses


def _write_config(path, user=None, result=None, extra=None):
    """Write a ``[report]`` config file with the requested keys."""
    lines = ["[report]"]
    if user is not None:
        lines.append(f"user = {user}")
    if result is not None:
        lines.append(f"result = {result}")
    for item in extra or {}:
        lines.append(f"{item} = {extra[item]}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _isolated_home(monkeypatch, tmp_path, config=None, xdg=True):
    """Point HOME and XDG_CONFIG_HOME at tmp_path so no real user config
    can influence a test; optionally write a config file (returns path)."""
    home = tmp_path / "isolated-home"
    xdg_dir = tmp_path / "isolated-xdg"
    home.mkdir(parents=True, exist_ok=True)
    xdg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    if xdg:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_dir))
    else:
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    if config:
        base = xdg_dir if xdg else home / ".config"
        config_dir = base / "rere"
        config_dir.mkdir(parents=True, exist_ok=True)
        path = config_dir / "config.ini"
        _write_config(
            path, user=config.get("user"), result=config.get("result"),
            extra=config.get("extra"),
        )
        return path
    return None


def _report(monkeypatch, capsys, wiki, argv, hosts=None):
    """Run the CLI against a fake wiki; collect host args when asked."""
    def wiki_factory(*args, **kwargs):
        if hosts is not None:
            hosts.extend(
                arg for arg in args if isinstance(arg, str)
            )
            if "host" in kwargs:
                hosts.append(kwargs["host"])
        return wiki

    monkeypatch.setattr(cli, "Wiki", wiki_factory)
    try:
        code = cli.main(argv)
    except SystemExit as exc:
        code = exc.code
    return code, capsys.readouterr()


def _dry(monkeypatch, capsys, tmp_path, argv, wiki=None, hosts=None):
    """Run one isolated dry-run-style invocation; returns (wiki, code, out)."""
    wiki = wiki or ReportWiki()
    _isolated_home(monkeypatch, tmp_path)
    code, captured = _report(monkeypatch, capsys, wiki, argv, hosts=hosts)
    return wiki, code, captured


def _expect_usage_error(monkeypatch, capsys, argv):
    """argv must fail with exit 2 before any wiki is constructed."""
    def no_wiki(*args, **kwargs):
        raise AssertionError("argument validation must happen before constructing Wiki")

    monkeypatch.setattr(cli, "Wiki", no_wiki)
    try:
        code = cli.main(argv)
    except SystemExit as exc:
        code = exc.code
    captured = capsys.readouterr()
    assert code == 2, f"expected exit 2, got {code!r}: {captured.err}"
    assert captured.out == ""
    assert captured.err
    return captured.err


def _assert_no_edit(wiki):
    """Nothing was logged in, saved, or changed anywhere."""
    assert wiki.login_calls == 0
    assert wiki.saves == []
    assert wiki.text_store == wiki.initial_store


def _argv(
    matrix="base",
    section="blocking-x86",
    section_id=None,
    test="QA:Testcase_boot",
    test_name="Boot default",
    column_option=("--type", "Workstation"),
    user="testuser",
    result="fail",
    bugs=("123456",),
    ref="My note",
    dry_run=True,
):
    """Build a ``rere report`` argv; the defaults target one empty cell."""
    argv = ["report", "--matrix", matrix]
    if section is not None:
        argv += ["--section", section]
    if section_id is not None:
        argv += ["--section-id", str(section_id)]
    argv += ["--test", test]
    if test_name is not None:
        argv += ["--test-name", test_name]
    if column_option is not None:
        argv += list(column_option)
    if user is not None:
        argv += ["--user", user]
    if result is not None:
        argv += ["--result", result]
    for bug in bugs or ():
        argv += ["--bug", str(bug)]
    if ref is not None:
        argv += ["--ref", ref]
    if dry_run:
        argv.append("--dry-run")
    return argv


def _template_regex(status, user, bugs=(), note=None):
    """Match the library ``{{result}}`` template, optionally with a note."""
    parts = ["{{result|", re.escape(status), "|", re.escape(user)]
    for bug in bugs:
        parts += ["|", re.escape(str(bug))]
    parts += ["}}"]
    pattern = re.escape("".join(parts))
    if note is not None:
        pattern += r"\s*<ref>" + re.escape(note) + r"</ref>"
    return re.compile(pattern)


UNKNOWN_AUTHOR_TEMPLATE = re.compile(r"\{\{result\|fail\|[^}|]+\}\}")


# Command-line shape: required arguments, exclusivity, no pinning options.


@pytest.mark.parametrize(
    "argv, topic",
    [
        (["report"], "matrix"),
        (["report", "--test", "QA:Testcase_boot"], "matrix"),
        (["report", "--matrix", "base"], "test"),
    ],
)
def test_report_requires_matrix_and_test(monkeypatch, capsys, tmp_path, argv, topic):
    _isolated_home(monkeypatch, tmp_path)
    err = _expect_usage_error(monkeypatch, capsys, argv)
    assert "usage:" in err.lower()
    assert topic in err.lower()


def test_report_rejects_section_and_section_id_together(monkeypatch, capsys, tmp_path):
    _isolated_home(monkeypatch, tmp_path)
    argv = [
        "report", "--matrix", "base", "--section", "blocking-x86", "--section-id", "2",
        "--test", "QA:Testcase_boot", "--type", "Workstation",
        "--user", "testuser", "--result", "fail", "--dry-run",
    ]
    err = _expect_usage_error(monkeypatch, capsys, argv)
    assert "usage:" in err.lower()
    assert "section" in err.lower()


@pytest.mark.parametrize(
    "pinning, topic",
    [
        (["--cid", "Fedora-43-20260610.n.0"], "cid"),
        (["--dist", "Fedora-IoT"], "dist"),
        (["--release", "42", "--milestone", "RC", "--compose", "1.1"], "release"),
    ],
)
def test_report_has_no_compose_or_stream_pinning_options(
    monkeypatch, capsys, tmp_path, pinning, topic
):
    """This slice targets only the current event; no pinned compose/stream."""
    _isolated_home(monkeypatch, tmp_path)
    argv = [
        "report", "--matrix", "base", "--test", "QA:Testcase_boot",
        "--type", "Workstation", "--user", "testuser", "--result", "fail",
        *pinning, "--dry-run",
    ]
    err = _expect_usage_error(monkeypatch, capsys, argv)
    assert topic in err.lower()


# Metadata validation, all before any wiki access.


def test_report_invalid_result_choice_is_a_usage_error(monkeypatch, capsys, tmp_path):
    _isolated_home(monkeypatch, tmp_path)
    err = _expect_usage_error(
        monkeypatch, capsys, _argv(result="skipme")
    )
    assert "result" in err.lower()


def test_report_without_result_has_no_implicit_default(monkeypatch, capsys, tmp_path):
    _isolated_home(monkeypatch, tmp_path)
    err = _expect_usage_error(monkeypatch, capsys, _argv(result=None))
    assert "result" in err.lower()


@pytest.mark.parametrize(
    "unsafe",
    ["bad user", "Uživatel", "user@host", "user,name", "u/ser", "-lead", "_lead", "  ", ""],
)
def test_report_rejects_unsafe_authors(monkeypatch, capsys, tmp_path, unsafe):
    _isolated_home(monkeypatch, tmp_path)
    err = _expect_usage_error(monkeypatch, capsys, _argv(user=unsafe))
    assert "user" in err.lower()


@pytest.mark.parametrize(
    "bugs",
    [
        ("abc",),
        ("0",),
        ("-5",),
        ("12.5",),
        ("123#c7",),
        ("123456", "oops"),
    ],
)
def test_report_rejects_non_numeric_or_non_positive_bugs(
    monkeypatch, capsys, tmp_path, bugs
):
    _isolated_home(monkeypatch, tmp_path)
    err = _expect_usage_error(monkeypatch, capsys, _argv(bugs=bugs))
    assert "bug" in err.lower()


@pytest.mark.parametrize(
    "separator", ["\n", "\r", "\x0b", "\u2028", "\x85"]
)
def test_report_rejects_multiline_ref_notes(monkeypatch, capsys, tmp_path, separator):
    _isolated_home(monkeypatch, tmp_path)
    err = _expect_usage_error(
        monkeypatch, capsys, _argv(ref=f"first line{separator}second line")
    )
    assert "line" in err.lower()


@pytest.mark.parametrize("note", ["x" * 251, "y" * 300])
def test_report_rejects_overlong_ref_notes(monkeypatch, capsys, tmp_path, note):
    _isolated_home(monkeypatch, tmp_path)
    err = _expect_usage_error(monkeypatch, capsys, _argv(ref=note))
    assert "250" in err


# The optional configuration file.


@pytest.mark.parametrize(
    "config_kwargs, topic",
    [
        ({"extra": {"language": "czech"}}, "language"),
        ({"result": "excellent"}, "result"),
        ({"user": "not one word"}, "user"),
    ],
)
def test_invalid_config_content_is_a_usage_error(
    monkeypatch, capsys, tmp_path, config_kwargs, topic
):
    path = tmp_path / "config.ini"
    _write_config(path, **config_kwargs)
    _isolated_home(monkeypatch, tmp_path)
    err = _expect_usage_error(
        monkeypatch, capsys,
        [*_argv(user=None, result=None), "--config", str(path)],
    )
    assert topic in err.lower()


def test_unparseable_or_missing_explicit_config_is_a_usage_error(
    monkeypatch, capsys, tmp_path
):
    """An explicit --config must exist and parse; never a silent fallback."""
    _isolated_home(monkeypatch, tmp_path)

    garbage = tmp_path / "config.ini"
    garbage.write_text("this is not an ini file {{{", encoding="utf-8")
    err = _expect_usage_error(
        monkeypatch, capsys,
        [*_argv(user=None, result=None), "--config", str(garbage)],
    )
    assert "config" in err.lower()

    missing = tmp_path / "no-such-config.ini"
    err = _expect_usage_error(
        monkeypatch, capsys,
        [*_argv(user=None, result=None), "--config", str(missing)],
    )
    assert "config" in err.lower()


def test_dry_run_config_defaults_with_cli_overrides(monkeypatch, capsys, tmp_path):
    """Config supplies user/result defaults; each CLI option wins over it."""
    _isolated_home(
        monkeypatch, tmp_path, config={"user": "cfgauthor", "result": "fail"}
    )
    wiki = ReportWiki()

    code, captured = _report(
        monkeypatch, capsys, wiki, _argv(user=None, result=None)
    )
    assert code == 0, captured.err
    assert captured.err == ""
    assert Result(status="fail", user="cfgauthor").result_template in captured.out

    code, captured = _report(monkeypatch, capsys, wiki, _argv(user="flaguser", result="warn"))
    assert code == 0, captured.err
    assert _template_regex("warn", "flaguser").search(captured.out)
    assert "cfgauthor" not in captured.out
    assert "|fail" not in captured.out

    _assert_no_edit(wiki)


@pytest.mark.parametrize("user, xdg", [("xdguser", True), ("homeuser", False)])
def test_default_config_location_without_explicit_config(
    monkeypatch, capsys, tmp_path, user, xdg
):
    """Defaults come from $XDG_CONFIG_HOME, or ~/.config without it."""
    _isolated_home(
        monkeypatch, tmp_path, config={"user": user, "result": "warn"}, xdg=xdg
    )
    wiki = ReportWiki()
    code, captured = _report(monkeypatch, capsys, wiki, _argv(user=None, result=None))
    assert code == 0, captured.err
    assert _template_regex("warn", user).search(captured.out)
    _assert_no_edit(wiki)


def test_relative_xdg_config_home_is_ignored(monkeypatch, capsys, tmp_path):
    """The XDG spec makes relative XDG_CONFIG_HOME values invalid; only an
    absolute path is honored, and a relative one falls back to ~/.config."""
    _isolated_home(
        monkeypatch, tmp_path, config={"user": "homeuser", "result": "warn"}, xdg=False
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/config/path")
    wiki = ReportWiki()
    code, captured = _report(monkeypatch, capsys, wiki, _argv(user=None, result=None))
    assert code == 0, captured.err
    assert _template_regex("warn", "homeuser").search(captured.out)


def test_config_default_section_is_rejected(monkeypatch, capsys, tmp_path):
    """[DEFAULT] keys are inherited into every section, so a config using
    one is never a clean [report]-only file."""
    path = tmp_path / "config.ini"
    path.write_text("[DEFAULT]\nuser = ghost\n[report]\nresult = fail\n")
    _isolated_home(monkeypatch, tmp_path)
    err = _expect_usage_error(
        monkeypatch, capsys,
        [*_argv(user=None, result=None), "--config", str(path)],
    )
    assert "config" in err.lower()


def test_list_never_reads_config_files(monkeypatch, capsys, tmp_path):
    """A broken or hostile config must not affect the list command."""
    _isolated_home(
        monkeypatch, tmp_path,
        config={"user": "anyone", "result": "nonsense", "extra": {"ghost": "key"}},
    )
    fake_wiki = MatrixWiki()
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: fake_wiki)

    exit_code = cli.main(["list"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "Available matrices" in captured.out
    assert captured.err == ""
    assert fake_wiki.login_calls == 0


# Dry-run preview: exact target, library template, no login, no edit.


@pytest.mark.parametrize(
    "column_option, expected_column",
    [
        (("--type", "workstation"), "Workstation"),
        (("--type", "x86_64 bios"), "x86_64 BIOS"),
        (("--env", "WORKSTATION"), "Workstation"),
    ],
)
def test_dry_run_preview_shows_target_and_library_template(
    monkeypatch, capsys, tmp_path, column_option, expected_column
):
    hosts = []
    wiki, code, captured = _dry(
        monkeypatch, capsys, tmp_path, _argv(column_option=column_option), hosts=hosts
    )

    assert code == 0, captured.err
    assert captured.err == ""
    # The library-built Result template with status, bugs and the note.
    assert _template_regex(
        "fail", "testuser", bugs=["123456"], note="My note"
    ).search(captured.out)
    # Host, the concrete page (never "Current"), section, test, row and column.
    assert HOST in captured.out
    assert STAGING_HOST not in captured.out
    assert BASE_TITLE in captured.out
    assert "Test Results:Current" not in captured.out
    assert "Release-blocking environments (x86_64)" in captured.out
    assert "QA:Testcase_boot" in captured.out
    assert "Boot default" in captured.out
    assert expected_column in captured.out
    assert all(host == HOST for host in hosts)
    # A preview neither logs in nor edits anything.
    _assert_no_edit(wiki)


def test_dry_run_accepts_the_list_selector_forms(monkeypatch, capsys, tmp_path):
    """Report shares list's selectors: full heading with underscores, an
    uppercase matrix, a test alias and a section ID."""
    wiki, code, captured = _dry(monkeypatch, capsys, tmp_path, _argv(
        matrix="BASE",
        section="release-blocking_environments_(x86_64)",
        user="headinguser",
    ))
    assert code == 0, captured.err
    assert captured.err == ""
    assert _template_regex("fail", "headinguser", bugs=["123456"]).search(captured.out)

    code, captured = _report(
        monkeypatch, capsys, wiki,
        _argv(section=None, section_id=2, test="boot", test_name=None, user="aliasuser"),
    )
    assert code == 0, captured.err
    assert captured.err == ""
    assert _template_regex("fail", "aliasuser", bugs=["123456"]).search(captured.out)
    _assert_no_edit(wiki)


def test_dry_run_without_user_marks_the_author_as_unknown(
    monkeypatch, capsys, tmp_path
):
    wiki, code, captured = _dry(monkeypatch, capsys, tmp_path, _argv(user=None))
    assert code == 0, captured.err
    assert captured.err == ""
    # The preview still shows a template with a visible placeholder author...
    assert UNKNOWN_AUTHOR_TEMPLATE.search(captured.out)
    assert "unknown" in captured.out.lower()
    # ...but a dry run must never log in to find the real username.
    _assert_no_edit(wiki)


def test_dry_run_overrides_padded_option_values(monkeypatch, capsys, tmp_path):
    wiki, code, captured = _dry(
        monkeypatch, capsys, tmp_path,
        _argv(user="  testuser  ", section="  blocking-x86  "),
    )
    assert code == 0, captured.err
    assert _template_regex("fail", "testuser", bugs=["123456"]).search(captured.out)


def test_dry_run_staging_switches_the_wiki_host(monkeypatch, capsys, tmp_path):
    hosts = []
    wiki, code, captured = _dry(
        monkeypatch, capsys, tmp_path, [*_argv(user="stager"), "--staging"], hosts=hosts
    )
    assert code == 0, captured.err
    assert captured.err == ""
    assert hosts == [STAGING_HOST]
    assert STAGING_HOST in captured.out
    assert _template_regex("fail", "stager", bugs=["123456"]).search(captured.out)
    _assert_no_edit(wiki)


# Dry-run duplicate reporting for known authors.


def test_dry_run_reports_known_duplicates_for_configured_or_flag_authors(
    monkeypatch, capsys, tmp_path
):
    """A known author (flag or config) hitting an existing casefold-equal
    result is reported as a duplicate, never written past."""
    wiki, code, captured = _dry(monkeypatch, capsys, tmp_path, _argv(
        section=None, section_id=3, test="boot", test_name=None,
        column_option=None, user="existing", result="pass",
    ))
    assert code == 4
    assert re.search(r"(?i)duplicate", captured.err)
    _assert_no_edit(wiki)

    _isolated_home(
        monkeypatch, tmp_path, config={"user": "existing", "result": "pass"}
    )
    code, captured = _report(
        monkeypatch, capsys, wiki,
        _argv(
            section=None, section_id=3, test="boot", test_name=None,
            column_option=None, user=None, result=None,
        ),
    )
    assert code == 4
    assert re.search(r"(?i)duplicate", captured.err)
    _assert_no_edit(wiki)


# Ref note length, trimming and escaping.


def test_dry_run_ref_note_boundaries(monkeypatch, capsys, tmp_path):
    wiki = ReportWiki()
    _isolated_home(monkeypatch, tmp_path)

    # 250 characters exactly, and 250 including a trimmed trailing space.
    for note in ("x" * 250, "x" * 249 + " "):
        code, captured = _report(monkeypatch, capsys, wiki, _argv(ref=note))
        assert code == 0, captured.err
        assert "<ref>" in captured.out

    # Whitespace-only notes are treated as empty: no <ref> inserted at all;
    # real notes are trimmed before they are wrapped.
    code, captured = _report(monkeypatch, capsys, wiki, _argv(ref="   "))
    assert code == 0, captured.err
    assert "<ref>" not in captured.out
    code, captured = _report(monkeypatch, capsys, wiki, _argv(ref="  My note  "))
    assert code == 0, captured.err
    assert _template_regex(
        "fail", "testuser", bugs=["123456"], note="My note"
    ).search(captured.out)


def test_dry_run_escapes_unsafe_markup_in_ref_notes(monkeypatch, capsys, tmp_path):
    wiki, code, captured = _dry(
        monkeypatch, capsys, tmp_path, _argv(ref="<b>bold and unsafe</b>")
    )
    assert code == 0, captured.err
    # The note text stays visible but is never inserted verbatim.
    assert "bold and unsafe" in captured.out
    assert "<b>bold and unsafe</b>" not in captured.out


@pytest.mark.parametrize(
    "ref",
    [
        "\nMy note",
        "My note\n",
        "\rMy note",
        "  \n  ",
        "\u2028My note",
        "My note\x85",
    ],
)
def test_dry_run_rejects_line_breaks_in_original_ref_string(
    monkeypatch, capsys, tmp_path, ref
):
    """Newlines and control characters are rejected in the input as given,
    even when trimming would have removed them at the edges."""
    wiki = ReportWiki()
    _isolated_home(monkeypatch, tmp_path)
    code, captured = _report(monkeypatch, capsys, wiki, _argv(dry_run=True, ref=ref))
    assert code == 2
    assert captured.out == ""
    assert "line" in captured.err.lower()


def test_dry_run_ref_escapes_underscores_urls_and_list_marks(
    monkeypatch, capsys, tmp_path
):
    """Underscore magic words, autolinked URLs and list marks never survive."""
    wiki, code, captured = _dry(
        monkeypatch, capsys, tmp_path,
        _argv(ref="see __TOC__ and *http://example.com#frag; plain words"),
    )
    assert code == 0, captured.err
    assert "plain words" in captured.out
    assert "__TOC__" not in captured.out
    assert "http://example.com" not in captured.out
    assert "*http" not in captured.out
    assert "#frag" not in captured.out


# Target resolution: ambiguity and missing targets are exit 3, never edits.


def test_dry_run_auto_selects_the_single_remaining_cell(
    monkeypatch, capsys, tmp_path
):
    """With exactly one row/column cell left, no --type is needed."""
    wiki, code, captured = _dry(monkeypatch, capsys, tmp_path, _argv(
        section=None, section_id=3, test="boot", test_name=None,
        column_option=None, user="quietuser", result="warn",
    ))
    assert code == 0, captured.err
    assert captured.err == ""
    assert "Minimal" in captured.out
    assert "Release-blocking environments (aarch64)" in captured.out
    assert _template_regex("warn", "quietuser").search(captured.out)
    _assert_no_edit(wiki)


def test_dry_run_requires_a_column_when_two_cells_remain(
    monkeypatch, capsys, tmp_path
):
    wiki, code, captured = _dry(monkeypatch, capsys, tmp_path, _argv(
        test="QA:Testcase_install", test_name="install default", column_option=None
    ))
    assert code == 3
    assert captured.out == ""
    assert "Workstation" in captured.err
    assert "x86_64 BIOS" in captured.err
    # Only the selected row's columns are offered.
    assert "Minimal" not in captured.err
    _assert_no_edit(wiki)


def test_dry_run_ambiguous_rows_for_one_test_are_exit_3(monkeypatch, capsys, tmp_path):
    wiki, code, captured = _dry(
        monkeypatch, capsys, tmp_path,
        _argv(test="QA:Testcase_install", test_name=None, column_option=("--type", "workstation")),
    )
    assert code == 3
    assert captured.out == ""
    assert "Install default" in captured.err
    assert "Install minimal" in captured.err
    _assert_no_edit(wiki)


def test_dry_run_column_filter_narrows_rows_across_sections(
    monkeypatch, capsys, tmp_path
):
    """QA:Testcase_boot exists in both sections, but only one row has the column."""
    wiki, code, captured = _dry(
        monkeypatch, capsys, tmp_path,
        _argv(section=None, test_name=None, column_option=("--type", "workstation")),
    )
    assert code == 0, captured.err
    assert "Boot default" in captured.out
    assert "(aarch64)" not in captured.out
    assert _template_regex("fail", "testuser", bugs=["123456"]).search(captured.out)
    _assert_no_edit(wiki)


@pytest.mark.parametrize("column", ["bios", "work", "x86 64 bios", "Workstations"])
def test_dry_run_unknown_column_lists_real_columns_without_guessing(
    monkeypatch, capsys, tmp_path, column
):
    wiki, code, captured = _dry(
        monkeypatch, capsys, tmp_path, _argv(column_option=("--type", column))
    )
    assert code == 3
    assert captured.out == ""
    assert "Workstation" in captured.err
    assert "x86_64 BIOS" in captured.err
    assert "Minimal" not in captured.err
    _assert_no_edit(wiki)


@pytest.mark.parametrize(
    "case",
    [
        {"matrix": "cloud", "topic": "Base"},
        {"section": "no such section", "topic": "Release-blocking"},
        {"test": "QA:Testcase_missing", "topic": "QA:Testcase_install"},
        {"test_name": "No such variant", "topic": None},
    ],
)
def test_dry_run_unknown_selectors_are_exit_3(monkeypatch, capsys, tmp_path, case):
    argv = _argv(
        matrix=case.get("matrix", "base"),
        section=case.get("section", "blocking-x86"),
        test=case.get("test", "QA:Testcase_boot"),
        test_name=case.get("test_name", "Boot default"),
    )
    wiki, code, captured = _dry(monkeypatch, capsys, tmp_path, argv)
    assert code == 3
    assert captured.out == ""
    assert captured.err
    if case["topic"] is not None:
        assert case["topic"] in captured.err


def test_dry_run_narrowed_section_does_not_fall_back_to_another_section(
    monkeypatch, capsys, tmp_path
):
    wiki, code, captured = _dry(monkeypatch, capsys, tmp_path, _argv(
        section=None,
        section_id=3,
        test="QA:Testcase_install",
        test_name=None,
        column_option=("--type", "minimal"),
    ))
    assert code == 3
    assert captured.out == ""
    # The candidates offered come from the selected section only; the
    # message itself may echo the requested (unknown) test name.
    candidates = [line for line in captured.err.splitlines() if line.startswith("  ")]
    assert candidates
    assert any("QA:Testcase_boot" in line for line in candidates)
    assert all("QA:Testcase_install" not in line for line in candidates)


def test_dry_run_without_current_event_is_exit_3(monkeypatch, capsys, tmp_path):
    wiki = ReportWiki()
    wiki.has_current_event = False
    _isolated_home(monkeypatch, tmp_path)
    code, captured = _report(monkeypatch, capsys, wiki, _argv())
    assert code == 3
    assert captured.out == ""
    assert "current" in captured.err.lower()
    _assert_no_edit(wiki)


# A live-Desktop-style target: space-delimited prefix, two columns.


def test_dry_run_resolves_space_delimited_shortcut_in_a_two_column_section(
    monkeypatch, capsys, tmp_path
):
    """A live-Desktop-style section 2: the canonical title spells the
    QA:Testcase prefix with a space, and the row has two result columns
    (Workstation and KDE), so --test window_manager must still resolve
    and the column must be named, never guessed."""
    wiki = ReportWiki(
        title=DESKTOP_TITLE, text=DESKTOP_TEXT, headings=DESKTOP_HEADINGS
    )
    _isolated_home(monkeypatch, tmp_path)

    argv = [
        "report", "--matrix", "desktop", "--section-id", "2",
        "--test", "window_manager", "--type", "Workstation",
        "--user", "lruzicka", "--result", "pass", "--dry-run",
    ]
    code, captured = _report(monkeypatch, capsys, wiki, argv)
    assert code == 0, captured.err
    assert captured.err == ""
    assert "Test: QA:Testcase window manager" in captured.out
    assert "Variant: Window manager" in captured.out
    assert "Column: Workstation" in captured.out
    assert _template_regex("pass", "lruzicka").search(captured.out)
    _assert_no_edit(wiki)

    # Two result cells remain, so a column is required, never auto-selected.
    code, captured = _report(monkeypatch, capsys, wiki, [
        "report", "--matrix", "desktop", "--section-id", "2",
        "--test", "window_manager", "--user", "lruzicka",
        "--result", "pass", "--dry-run",
    ])
    assert code == 3
    assert captured.out == ""
    assert "Workstation" in captured.err
    assert "KDE" in captured.err
    _assert_no_edit(wiki)
