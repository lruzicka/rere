"""Command-line interface for ``rere``."""

from __future__ import annotations

import argparse
import sys

import mwclient.errors
import requests.exceptions
from wikitcms.page import ValidationPage
from wikitcms.wiki import Wiki

EXIT_OK = 0
EXIT_WIKI_ERROR = 1
EXIT_NO_TARGET = 3


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for the read-only listing slice."""
    parser = argparse.ArgumentParser(
        prog="rere",
        description=(
            "Inspect Fedora release validation results. "
            "This command is read-only and does not log in."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    list_parser = subparsers.add_parser(
        "list",
        help="list current validation matrices and available composes",
        description=(
            "Show the validation matrices for the current Fedora event and "
            "deduplicated composes for the same release. With --matrix, show "
            "the result-table sections of one matrix instead."
        ),
    )
    list_parser.add_argument(
        "--matrix",
        metavar="MATRIX",
        help=(
            "list result-table sections for this validation matrix; the full "
            "name is matched case-insensitively, ignoring surrounding "
            "whitespace and treating underscores as spaces"
        ),
    )
    return parser


def _triple_text(dist: str, triple: tuple[str, str, str]) -> str:
    """Format a release/milestone/compose triple with its stream."""
    return " ".join(part for part in (dist, *triple) if part)


def _event_triple(event) -> tuple[str, str, str]:
    """Return the current event's release/milestone/compose triple."""
    return (str(event.release), str(event.milestone), str(event.compose))


def _current_pages(event) -> list[ValidationPage]:
    """Return current validation pages in wiki order, ignoring redirects."""
    return [
        page
        for page in event.result_pages
        if isinstance(page, ValidationPage) and not page.redirect
    ]


def _normalized_matrix_name(name: str) -> str:
    """Normalize a matrix name for complete, wiki-like matching."""
    return " ".join(str(name).replace("_", " ").split()).casefold()


def _matrix_sections(page) -> list[tuple[object, str]]:
    """Return distinct result sections in first-seen wiki order."""
    sections = []
    seen = set()
    for row in page.get_resultrows():
        if row.secid in seen:
            continue
        seen.add(row.secid)
        heading = str(row.section).strip() if row.section is not None else ""
        sections.append((row.secid, heading or "(untitled section)"))
    return sections


def _report_matrix_choices(requested: str, pages, ambiguous: bool) -> int:
    """Report matrix candidates on stderr and return the no-target exit."""
    if ambiguous:
        print(
            f"rere list: matrix name {requested!r} is ambiguous; "
            "matching candidates:",
            file=sys.stderr,
        )
    else:
        print(
            f"rere list: no validation matrix matches {requested!r}; "
            "available matrices:",
            file=sys.stderr,
        )
    for page in pages:
        print(f"  {page.testtype}", file=sys.stderr)
    return EXIT_NO_TARGET


def _list_matrix(pages, requested: str) -> int:
    """List the result sections of one selected matrix page."""
    wanted = _normalized_matrix_name(requested)
    matches = [
        page for page in pages if _normalized_matrix_name(page.testtype) == wanted
    ]
    if not matches:
        return _report_matrix_choices(requested, pages, ambiguous=False)
    if len(matches) > 1:
        return _report_matrix_choices(requested, matches, ambiguous=True)

    page = matches[0]
    sections = _matrix_sections(page)

    print(f"Matrix: {page.testtype}")
    print(f"Page: {page.name}")
    if not sections:
        print("No test-result tables found.")
        return EXIT_OK

    print("Test-result sections:")
    for secid, heading in sections:
        print(f"  [{secid}] {heading}")
    return EXIT_OK


def _available_composes(wiki, event, current) -> list[tuple[str, str, str]]:
    """Return deduplicated composes for the release, current first."""
    prefix = f"{event.dist} {event.release} "
    seen = {current}
    composes = [current]
    for page in wiki.allresults(prefix=prefix, redirects="nonredirects"):
        if not isinstance(page, ValidationPage) or page.redirect:
            continue
        triple = (str(page.release), str(page.milestone), str(page.compose))
        if triple not in seen:
            seen.add(triple)
            composes.append(triple)
    return composes


def _list(wiki, matrix: str | None = None) -> int:
    """Perform the read-only ``list`` operation."""
    event = wiki.get_current_event(dist="Fedora")
    if event is None:
        print(
            "rere list: no current Fedora validation event is available",
            file=sys.stderr,
        )
        return EXIT_NO_TARGET

    pages = _current_pages(event)
    current = _event_triple(event)
    if not pages:
        target = _triple_text(event.dist, current)
        print(
            f"rere list: current validation event {target} has no validation matrices",
            file=sys.stderr,
        )
        return EXIT_NO_TARGET

    if matrix is not None:
        return _list_matrix(pages, matrix)

    composes = _available_composes(wiki, event, current)

    print(f"Stream: {event.dist}")
    print(f"Release: {event.release}")
    print("Available matrices:")
    for page in pages:
        print(f"  {page.testtype}")
    print()
    print("Available composes:")
    for triple in composes:
        marker = " (current)" if triple == current else ""
        print(f"  {_triple_text(event.dist, triple)}{marker}")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return its process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        return _list(Wiki(), matrix=args.matrix)
    except (
        mwclient.errors.MwClientError,
        requests.exceptions.RequestException,
    ) as err:
        print(f"rere list: wiki communication failed: {err}", file=sys.stderr)
        return EXIT_WIKI_ERROR
