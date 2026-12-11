"""Offline CLI tests for the ``rere report`` write path.

``ReportWiki`` (from ``test_report``) is a per-title text store behind
real ``wikitcms`` pages; only the API edges (text, parse sections, save,
login) are faked, so the real library does the parsing, the
``allowdupe=False`` write and the ``{{result}}`` replacement.  No
credentials exist and no edit ever leaves the local store.
"""

from __future__ import annotations

import re

import mwclient.errors
import pytest
from wikitcms.result import Result, ResultRow

from test_report import (
    BASE_TITLE,
    HOST,
    ReportWiki,
    _argv,
    _isolated_home,
    _report,
    _spy_page,
    _template_regex,
)


def _run_write(monkeypatch, capsys, tmp_path, argv, wiki=None, config=None):
    """Run a real (non-dry-run) report against a logged-in fake wiki."""
    wiki = wiki or ReportWiki()
    if wiki.login_mode == "forbid":
        wiki.login_mode = "ok"
    _isolated_home(monkeypatch, tmp_path, config=config)
    code, captured = _report(monkeypatch, capsys, wiki, argv)
    return code, captured


def _read_results(wiki, title=BASE_TITLE):
    """Independently re-read the page through the pages boundary."""
    page = wiki.pages[title]
    mapping = {}
    for row in page.get_resultrows():
        mapping[(str(row.secid), str(row.testcase), str(row.name))] = dict(row.results)
    return mapping


def _cell(mapping, secid, testcase, name, column):
    key = (str(secid), testcase, name)
    assert key in mapping, f"missing row {key!r}; have {sorted(mapping)}"
    results = mapping[key]
    assert column in results, f"missing column {column!r}; have {list(results)}"
    return results[column]


def _users(mapping, secid, testcase, name, column):
    return [result.user for result in _cell(mapping, secid, testcase, name, column)]


def test_write_reports_success_after_fresh_page_confirmation(
    monkeypatch, capsys, tmp_path
):
    wiki = ReportWiki()
    add_calls, row_parses = _spy_page(wiki.current_pages[0])

    argv = _argv(
        dry_run=False, user="reportuser", bugs=("123456", "234567"), ref="My note"
    )
    code, captured = _run_write(monkeypatch, capsys, tmp_path, argv, wiki=wiki)

    assert code == 0, captured.err
    assert captured.err == ""
    # The success output shows host, concrete page, section, row, column, status.
    for expected in (
        HOST,
        BASE_TITLE,
        "Release-blocking environments (x86_64)",
        "QA:Testcase_boot",
        "Boot default",
        "Workstation",
    ):
        assert expected in captured.out

    # Exactly one login happens, and it happens before resolving the current event.
    assert wiki.login_calls == 1
    assert wiki.call_log[:2] == ["login", "current_event"]
    assert wiki.current_event_calls == 1

    # add_result is called exactly once with the real parsed row and the
    # real column key, never the case-variant the user typed.
    assert len(add_calls) == 1
    result, row, env, allowdupe = add_calls[0]
    assert allowdupe is False
    assert env == "Workstation"
    assert isinstance(result, Result)
    assert result.status == "fail"
    assert result.user == "reportuser"
    assert result.bugs == ["123456", "234567"]
    assert "<ref>My note</ref>" in (result.comment or "")
    assert isinstance(row, ResultRow)
    assert (row.secid, row.testcase, row.name) == (2, "QA:Testcase_boot", "Boot default")
    assert any(
        row is parsed for rows in row_parses for parsed in rows
    ), "add_result did not receive one of the page's own parsed rows"

    # One save, and the exact result template landed in the stored page.
    assert len(wiki.saves) == 1
    assert wiki.saves[0]["title"] == BASE_TITLE
    assert _template_regex(
        "fail", "reportuser", bugs=["123456", "234567"], note="My note"
    ).search(wiki.text_store[BASE_TITLE])

    # The edit is confirmed by re-reading the concrete page fresh via
    # wiki.pages (after the save), not by rediscovering the current event.
    save_positions = [i for i, entry in enumerate(wiki.call_log) if entry == "save"]
    read_positions = [
        i for i, entry in enumerate(wiki.call_log) if entry == ("pages", BASE_TITLE)
    ]
    assert save_positions and read_positions
    assert min(read_positions) > max(save_positions)
    assert all(title == BASE_TITLE for title in wiki.page_reads)

    # Parsed from the fresh page: the exact cell holds the exact result,
    # and nobody else's results were touched.
    mapping = _read_results(wiki)
    cell = _cell(mapping, 2, "QA:Testcase_boot", "Boot default", "Workstation")
    assert any(
        result.status == "fail"
        and result.user == "reportuser"
        and result.bugs == ["123456", "234567"]
        and "My note" in result.comment
        for result in cell
    )
    assert _users(
        mapping, 2, "QA:Testcase_install", "Install minimal", "Workstation"
    ) == ["alice"]
    assert _users(mapping, 3, "QA:Testcase_boot", "QA:Testcase_boot", "Minimal") == [
        "Existing"
    ]


def test_write_uses_logged_in_user_when_user_omitted(monkeypatch, capsys, tmp_path):
    wiki = ReportWiki()
    add_calls, _ = _spy_page(wiki.current_pages[0])

    code, captured = _run_write(
        monkeypatch, capsys, tmp_path, _argv(dry_run=False, user=None), wiki=wiki
    )

    assert code == 0, captured.err
    assert wiki.login_calls == 1
    assert wiki.username == "fakeuser"
    # The author fell back to the logged-in wiki username.
    assert add_calls[0][0].user == "fakeuser"
    assert _template_regex(
        "fail", "fakeuser", bugs=["123456"], note="My note"
    ).search(wiki.text_store[BASE_TITLE])


def test_write_uses_config_user_unless_overridden_by_flag(
    monkeypatch, capsys, tmp_path
):
    config = {"user": "cfgauthor", "result": "fail"}

    wiki = ReportWiki()
    add_calls, _ = _spy_page(wiki.current_pages[0])
    code, captured = _run_write(
        monkeypatch, capsys, tmp_path, _argv(dry_run=False, user=None, result=None),
        wiki=wiki, config=config,
    )
    assert code == 0, captured.err
    assert add_calls[0][0].user == "cfgauthor"
    assert _template_regex(
        "fail", "cfgauthor", bugs=["123456"], note="My note"
    ).search(wiki.text_store[BASE_TITLE])

    wiki = ReportWiki()
    code, captured = _run_write(
        monkeypatch, capsys, tmp_path, _argv(dry_run=False, user="flaguser"),
        wiki=wiki, config=config,
    )
    assert code == 0, captured.err
    assert _template_regex(
        "fail", "flaguser", bugs=["123456"], note="My note"
    ).search(wiki.text_store[BASE_TITLE])
    assert "cfgauthor" not in wiki.text_store[BASE_TITLE]


def test_write_precheck_catches_casefold_duplicate_without_edit(
    monkeypatch, capsys, tmp_path
):
    """An existing result by ``Existing`` must block ``EXISTING`` before any edit."""
    wiki = ReportWiki()
    add_calls, _ = _spy_page(wiki.current_pages[0])

    argv = _argv(
        dry_run=False, section=None, section_id=3, test="boot", test_name=None,
        column_option=None, user="EXISTING", result="fail",
    )
    code, captured = _run_write(monkeypatch, capsys, tmp_path, argv, wiki=wiki)

    assert code == 4
    assert re.search(r"(?i)duplicate", captured.err)
    # Logged in for the write attempt, but nothing was ever edited.
    assert wiki.login_calls == 1
    assert add_calls == []
    _assert_no_edit_after_login(wiki)


def _assert_no_edit_after_login(wiki):
    assert wiki.saves == []
    assert wiki.text_store == wiki.initial_store


def test_write_reports_duplicates_returned_by_add_result(
    monkeypatch, capsys, tmp_path
):
    """A non-empty duplicate list from the library must surface as exit 4."""
    wiki = ReportWiki()
    add_calls, _ = _spy_page(wiki.current_pages[0])

    def stale_add(result, row, env, allowdupe=False, **kwargs):
        add_calls.append((result, row, env, allowdupe))
        return [(row, env, result)]

    wiki.current_pages[0].add_result = stale_add
    code, captured = _run_write(monkeypatch, capsys, tmp_path, _argv(dry_run=False), wiki=wiki)

    assert code == 4
    assert re.search(r"(?i)duplicate", captured.err)
    assert len(add_calls) == 1
    _assert_no_edit_after_login(wiki)


def test_write_unconfirmed_edit_says_check_the_wiki(monkeypatch, capsys, tmp_path):
    """An empty duplicate list alone must not count as a completed edit."""
    wiki = ReportWiki()
    add_calls, _ = _spy_page(wiki.current_pages[0])

    def noop_add(result, row, env, allowdupe=False, **kwargs):
        add_calls.append((result, row, env, allowdupe))
        return []

    wiki.current_pages[0].add_result = noop_add
    code, captured = _run_write(monkeypatch, capsys, tmp_path, _argv(dry_run=False), wiki=wiki)

    assert code == 1
    assert re.search(r"(?i)check[^.]{0,40}wiki", captured.err), captured.err
    # The CLI did try to verify by reading the page again before giving up.
    assert wiki.page_reads
    _assert_no_edit_after_login(wiki)


def test_write_save_failure_is_a_communication_error(monkeypatch, capsys, tmp_path):
    wiki = ReportWiki()
    wiki.save_mode = "fail"
    add_calls, _ = _spy_page(wiki.current_pages[0])

    code, captured = _run_write(monkeypatch, capsys, tmp_path, _argv(dry_run=False), wiki=wiki)

    assert code == 1
    assert "ratelimited" in captured.err
    assert len(add_calls) == 1
    _assert_no_edit_after_login(wiki)


def test_write_login_failure_is_a_communication_error(monkeypatch, capsys, tmp_path):
    wiki = ReportWiki()
    wiki.login_mode = "fail"

    code, captured = _run_write(monkeypatch, capsys, tmp_path, _argv(dry_run=False), wiki=wiki)

    assert code == 1
    assert "Cannot log in" in captured.err
    assert wiki.login_calls == 1
    assert wiki.saves == []
    assert wiki.text_store == wiki.initial_store
    assert wiki.call_log == ["login"]


def test_write_current_event_failure_is_a_communication_error(
    monkeypatch, capsys, tmp_path
):
    wiki = ReportWiki()
    wiki.event_error = mwclient.errors.APIError(
        "readapidenied", "Read API denied", {}
    )

    code, captured = _run_write(monkeypatch, capsys, tmp_path, _argv(dry_run=False), wiki=wiki)

    assert code == 1
    assert "Read API denied" in captured.err
    # Login happened first; then resolution failed without any edit.
    assert wiki.call_log == ["login", "current_event"]
    _assert_no_edit_after_login(wiki)


def test_write_auto_selects_single_cell_without_overwriting_others(
    monkeypatch, capsys, tmp_path
):
    """Writing to a cell that already has someone's result appends, never replaces."""
    wiki = ReportWiki()
    add_calls, _ = _spy_page(wiki.current_pages[0])

    argv = _argv(
        dry_run=False, section=None, section_id=3, test="boot", test_name=None,
        column_option=None, user="reportuser", result="warn", bugs=None, ref=None,
    )
    code, captured = _run_write(monkeypatch, capsys, tmp_path, argv, wiki=wiki)

    assert code == 0, captured.err
    assert len(add_calls) == 1
    assert add_calls[0][2] == "Minimal"
    mapping = _read_results(wiki)
    users = _users(mapping, 3, "QA:Testcase_boot", "QA:Testcase_boot", "Minimal")
    assert sorted(users) == ["Existing", "reportuser"]
    statuses = [
        result.status
        for result in _cell(mapping, 3, "QA:Testcase_boot", "QA:Testcase_boot", "Minimal")
        if result.user == "reportuser"
    ]
    assert statuses == ["warn"]


# Reviewer regressions: confirmation precision, unsafe targets, auth edge cases.


def test_write_confirms_same_label_rows_with_disjoint_columns(
    monkeypatch, capsys, tmp_path
):
    """Two section-4 rows share secid, test and variant name but expose
    different columns; the Server row is a valid, confirmable target."""
    wiki = ReportWiki()
    add_calls, _ = _spy_page(wiki.current_pages[0])

    argv = _argv(
        dry_run=False, section=None, section_id=4, test="QA:Testcase_install_images",
        test_name="Image boot", column_option=("--type", "server"),
        user="reportuser", result="fail", bugs=None, ref=None,
    )
    code, captured = _run_write(monkeypatch, capsys, tmp_path, argv, wiki=wiki)

    assert code == 0, captured.err
    assert captured.err == ""
    assert len(add_calls) == 1
    assert add_calls[0][2] == "Server"

    fresh = wiki.pages[BASE_TITLE]
    by_columns = {
        tuple(row.results.keys()): row for row in fresh.get_resultrows()
        if row.testcase == "QA:Testcase_install_images"
    }
    server_row = by_columns[("Server",)]
    minimal_row = by_columns[("Minimal",)]
    assert any(
        result.user == "reportuser" and result.status == "fail"
        for result in server_row.results["Server"]
    )
    assert not any(result.user for result in minimal_row.results["Minimal"])


def test_write_confirm_fails_when_author_has_two_results(
    monkeypatch, capsys, tmp_path
):
    """A confirmation is not one identical result amid two by the author."""
    wiki = ReportWiki()
    add_calls, _ = _spy_page(wiki.current_pages[0])
    spy_add = wiki.current_pages[0].add_result

    def racey_add(result, row, env, allowdupe=False, **kwargs):
        dupes = spy_add(result, row, env, allowdupe=allowdupe, **kwargs)
        # Simulate a racing/broken write that also left a second result
        # by the same author in the same cell.
        extra = "{{result|pass|" + result.user + "}}"
        wiki.text_store[BASE_TITLE] = wiki.text_store[BASE_TITLE].replace(
            result.result_template, result.result_template + extra, 1
        )
        return dupes

    wiki.current_pages[0].add_result = racey_add
    code, captured = _run_write(monkeypatch, capsys, tmp_path, _argv(dry_run=False), wiki=wiki)

    assert len(add_calls) == 1
    assert code == 1
    assert re.search(r"(?i)check[^.]{0,40}wiki", captured.err), captured.err


@pytest.mark.parametrize(
    "read_error",
    [
        mwclient.errors.APIError("readapidenied", "Read API denied", {}),
        KeyError("Test Results:Fedora 43 RC 1.2 Base"),
    ],
)
def test_write_confirm_read_failure_is_a_check_wiki_error(
    monkeypatch, capsys, tmp_path, read_error
):
    """Failures while re-reading the fresh page must carry the
    check-wiki-before-retry advice, not a plain communication error."""
    wiki = ReportWiki()
    wiki.page_read_error = read_error
    add_calls, _ = _spy_page(wiki.current_pages[0])

    code, captured = _run_write(monkeypatch, capsys, tmp_path, _argv(dry_run=False), wiki=wiki)

    # The edit itself happened and may well be on the wiki already.
    assert len(add_calls) == 1
    assert wiki.saves
    assert code == 1
    assert re.search(r"(?i)check[^.]{0,40}wiki", captured.err), captured.err


def test_write_confirm_declines_a_redirecting_page(monkeypatch, capsys, tmp_path):
    """A moved page whose fresh read reports a redirect is not a safe
    confirmation target."""
    wiki = ReportWiki()
    wiki.redirect_titles = {BASE_TITLE}
    add_calls, _ = _spy_page(wiki.current_pages[0])

    code, captured = _run_write(monkeypatch, capsys, tmp_path, _argv(dry_run=False), wiki=wiki)

    assert len(add_calls) == 1
    assert wiki.saves
    assert code == 1
    assert re.search(r"(?i)check[^.]{0,40}wiki", captured.err), captured.err


DUPCOL_TEXT = """Intro.
== Test Areas ==
{| class="wikitable"
! Milestone !! Test !! Minimal !! Minimal
|-
| Basic
| [[QA:Testcase_dupcol]]
| {{result|none}}
| {{result|pass|someoneelse}}
|}
"""


def test_write_refuses_repeated_header_columns(monkeypatch, capsys, tmp_path):
    """wikitcms edits the FIRST header with a duplicated name, even though
    the parsed results come from the last such column; rere refuses."""
    wiki = ReportWiki(text=DUPCOL_TEXT, headings=[("Test Areas", 2)])
    add_calls, _ = _spy_page(wiki.current_pages[0])

    argv = _argv(
        dry_run=False, section=None, test="QA:Testcase_dupcol", test_name=None,
        column_option=("--type", "minimal"), user="reportuser", result="fail",
        bugs=None, ref=None,
    )
    code, captured = _run_write(monkeypatch, capsys, tmp_path, argv, wiki=wiki)

    assert code == 3
    assert "Minimal" in captured.err
    assert re.search(r"(?i)more than once|repeated|duplicate", captured.err)
    assert add_calls == []
    _assert_no_edit_after_login(wiki)
    assert wiki.saves == []


def test_write_refuses_non_numeric_section_ids(monkeypatch, capsys, tmp_path):
    """wikitcms sorts rows by int(secid); non-numeric section IDs (template
    artifacts like 'T-1') are not editable targets."""
    wiki = ReportWiki()
    wiki.headings[BASE_TITLE] = [
        ("Release-blocking environments (x86_64)", 2),
        ("Release-blocking environments (aarch64)", "T-1"),
    ]
    add_calls, _ = _spy_page(wiki.current_pages[0])

    argv = _argv(
        dry_run=False, section=None, section_id="T-1", test="boot", test_name=None,
        column_option=("--type", "minimal"), user="reportuser", result="fail",
        bugs=None, ref=None,
    )
    code, captured = _run_write(monkeypatch, capsys, tmp_path, argv, wiki=wiki)

    assert code == 3
    assert "T-1" in captured.err
    assert add_calls == []
    assert wiki.saves == []


def test_writable_column_needs_one_real_header():
    """Defensive backstop for a result column with no real table header."""
    from types import SimpleNamespace

    from rere.report import TargetError, validate_editable_cell

    row = SimpleNamespace(
        columns=["Milestone", "Test"], results={"Ghost": []},
        secid=2, testcase="QA:Testcase_x", name="QA:Testcase_x",
    )
    with pytest.raises(TargetError) as exc:
        validate_editable_cell(row, "Ghost")
    assert "header" in str(exc.value).lower()


@pytest.mark.parametrize(
    "login_error, topic",
    [
        (ImportError("python-openidc-client is needed for OIDC"), "openidc-client"),
        (RuntimeError("No token received"), "No token received"),
    ],
)
def test_write_login_dependency_failures_are_clean_exit_1(
    monkeypatch, capsys, tmp_path, login_error, topic
):
    """openidc-client import failures (it is a required dependency, but a
    broken environment can still lack it) and token errors surface as a
    clear login failure, never a traceback."""
    wiki = ReportWiki()
    wiki.login_error = login_error

    code, captured = _run_write(monkeypatch, capsys, tmp_path, _argv(dry_run=False), wiki=wiki)

    assert code == 1
    assert topic in captured.err
    assert wiki.login_calls == 1
    assert wiki.call_log == ["login"]
    _assert_no_edit_after_login(wiki)


def test_write_still_logs_in_with_configured_author(monkeypatch, capsys, tmp_path):
    """A named author does not bypass authentication: writes still need it."""
    wiki = ReportWiki()
    wiki.login_error = RuntimeError("No token received")

    code, captured = _run_write(
        monkeypatch, capsys, tmp_path, _argv(dry_run=False, user="reportuser"), wiki=wiki
    )

    assert code == 1
    assert "No token received" in captured.err
    assert wiki.login_calls == 1


def test_write_declines_when_session_is_not_logged_in(monkeypatch, capsys, tmp_path):
    """If the wiki object reports logged_in False after login, refuse
    cleanly instead of writing with a doomed session."""
    wiki = ReportWiki()
    wiki.logged_in = False

    code, captured = _run_write(monkeypatch, capsys, tmp_path, _argv(dry_run=False), wiki=wiki)

    assert code == 1
    assert "logged-in" in captured.err.lower() or "logged in" in captured.err.lower()
    _assert_no_edit_after_login(wiki)
