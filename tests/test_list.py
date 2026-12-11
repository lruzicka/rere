"""Offline CLI tests for ``rere list``.

The test never contacts a wiki.  It replaces only the ``Wiki`` constructor
used by the CLI with a fake whose ``get_current_event`` and ``allresults``
return real ``wikitcms`` page objects.  Page objects are constructed with
explicit ``info`` dictionaries, just as the wikitcms page generator does,
so no network round trip is needed.
"""

from __future__ import annotations

import re

import pytest
from mwclient.errors import APIError

import rere.cli as cli
from wikitcms.event import ComposeEvent
from wikitcms.page import ComposePage, ResultPage

CURRENT = ("43", "RC", "1.2")
OLDER = ("43", "RC", "1.1")


def _compose_page(site, release, milestone, compose, testtype, redirect=False):
    """Build a real ComposePage without hitting the wiki API."""
    title = f"Test Results:Fedora {release} {milestone} {compose} {testtype}"
    info = {
        "ns": 116,
        "title": title,
        "pageid": 1000 + len(testtype),
        "lastrevid": 7,
    }
    if redirect:
        info["redirect"] = ""
    return ComposePage(
        site,
        release=release,
        testtype=testtype,
        milestone=milestone,
        compose=compose,
        info=info,
    )


def _plain_page(site, title):
    """A real wikitcms result page that is *not* a ValidationPage."""
    return ResultPage(
        site,
        title,
        info={
            "ns": 10 if title.startswith("Template:") else 116,
            "title": title,
            "pageid": 2000,
            "lastrevid": 8,
        },
    )


class FakeWiki:
    """The only mocked boundary: the wiki construction/connection layer."""

    def __init__(self):
        self.current_dist = None
        self.event = None
        self.allresults_calls = []
        self.login_calls = 0
        self.has_current_event = True

        # Two pages from the current compose.  Their order is the order the
        # CLI must preserve.  The redirect is still a ValidationPage but must
        # not be listed as a matrix.
        self.current_pages = [
            _compose_page(self, *CURRENT, "Installation"),
            _compose_page(self, *CURRENT, "Base"),
            _compose_page(self, *CURRENT, "Redirected", redirect=True),
            _plain_page(self, "Test Results:Fedora 43 RC 1.2 Summary"),
        ]

        # Older pages for the same release, including a matrix that does
        # not exist for the current compose, repeated pages for one compose,
        # a redirect for another compose, and a template that must be filtered
        # out.
        self.older_pages = [
            _compose_page(self, *OLDER, "Workstation"),
            _compose_page(self, *OLDER, "Installation"),
            _compose_page(self, "43", "RC", "0.9", "Installation", redirect=True),
            _plain_page(self, "Template:Installation test matrix"),
        ]
        self.release_pages = [*self.current_pages, *self.older_pages]

    def get_current_event(self, dist="Fedora"):
        self.current_dist = dist
        if not self.has_current_event:
            return None
        self.event = ComposeEvent(self, release="43", milestone="RC", compose="1.2")
        return self.event

    def allresults(self, prefix=None, start=None, redirects="all", end=None):
        self.allresults_calls.append({"prefix": prefix, "redirects": redirects})
        if prefix == "Fedora 43 RC 1.2 ":
            return iter(self.current_pages)
        if prefix == "Fedora 43 ":
            return iter(self.release_pages)
        return iter(())

    def login(self, *args, **kwargs):
        self.login_calls += 1
        raise AssertionError("`rere list` must not log in")


class CommunicationFailureWiki(FakeWiki):
    def get_current_event(self, dist="Fedora"):
        raise APIError("readapidenied", "Read API denied", {})


def _section_items(output, heading):
    """Return the indented item lines under a labelled output section."""
    lines = output.splitlines()
    heading_re = re.compile(r"^\s*" + re.escape(heading) + r"\s*:?\s*$", re.IGNORECASE)
    for index, line in enumerate(lines):
        if heading_re.match(line):
            break
    else:
        pytest.fail(f"missing {heading!r} section in output:\n{output}")

    items = []
    for line in lines[index + 1 :]:
        stripped = line.strip()
        if not stripped:
            if items:
                break
            continue
        if stripped.endswith(":"):
            break
        items.append(stripped)
    return items


def test_list_shows_current_matrices_and_deduplicated_composes(monkeypatch, capsys):
    fake_wiki = FakeWiki()
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: fake_wiki)

    exit_code = cli.main(["list"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""

    matrices = _section_items(captured.out, "Available matrices")
    assert matrices == ["Installation", "Base"]

    composes = _section_items(captured.out, "Available composes")
    assert len(composes) == 2, f"composes were not deduplicated: {composes!r}"

    current = [line for line in composes if re.search(r"\bcurrent\b", line, re.IGNORECASE)]
    assert len(current) == 1, f"exactly one compose must be marked current: {composes!r}"
    assert "Fedora 43 RC 1.2" in current[0]

    older = next(line for line in composes if line != current[0])
    assert "Fedora 43 RC 1.1" in older
    assert not re.search(r"\bcurrent\b", older, re.IGNORECASE)

    assert sum("1.2" in line for line in composes) == 1
    assert sum("1.1" in line for line in composes) == 1
    assert "0.9" not in captured.out
    assert "Template:" not in captured.out
    assert "Summary" not in captured.out

    assert fake_wiki.current_dist == "Fedora"
    assert fake_wiki.login_calls == 0
    assert any(
        call["prefix"] == "Fedora 43 " and call["redirects"] == "nonredirects"
        for call in fake_wiki.allresults_calls
    ), fake_wiki.allresults_calls


def test_list_keeps_current_compose_when_release_scan_omits_it(monkeypatch, capsys):
    """result_pages already proved the current event exists; keep it listed."""
    fake_wiki = FakeWiki()
    fake_wiki.release_pages = list(fake_wiki.older_pages)
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: fake_wiki)

    exit_code = cli.main(["list"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.err == ""

    composes = _section_items(captured.out, "Available composes")
    current = [line for line in composes if re.search(r"\bcurrent\b", line, re.IGNORECASE)]
    assert len(current) == 1, f"exactly one compose must be marked current: {composes!r}"
    assert "Fedora 43 RC 1.2" in current[0]
    assert any("Fedora 43 RC 1.1" in line for line in composes)


def test_bare_rere_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main([])

    captured = capsys.readouterr()
    assert exc.value.code == 2
    assert captured.out == ""
    assert "usage:" in captured.err.lower()


def test_list_missing_current_event_returns_3(monkeypatch, capsys):
    fake_wiki = FakeWiki()
    fake_wiki.has_current_event = False
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: fake_wiki)

    exit_code = cli.main(["list"])
    captured = capsys.readouterr()

    assert exit_code == 3
    assert captured.out == ""
    assert captured.err
    assert "current" in captured.err.lower()
    assert "Fedora" in captured.err


def test_list_current_event_without_matrices_returns_3(monkeypatch, capsys):
    fake_wiki = FakeWiki()
    fake_wiki.current_pages = []
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: fake_wiki)

    exit_code = cli.main(["list"])
    captured = capsys.readouterr()

    assert exit_code == 3
    assert captured.out == ""
    assert captured.err
    assert "matrix" in captured.err.lower() or "matrices" in captured.err.lower()
    assert "43 RC 1.2" in captured.err


def test_list_wiki_communication_failure_returns_1(monkeypatch, capsys):
    fake_wiki = CommunicationFailureWiki()
    monkeypatch.setattr(cli, "Wiki", lambda *args, **kwargs: fake_wiki)

    exit_code = cli.main(["list"])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert captured.out == ""
    assert captured.err
    assert "Read API denied" in captured.err
