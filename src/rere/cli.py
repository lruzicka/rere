"""Command-line interface for ``rere``."""

from __future__ import annotations

import argparse
import sys

import mwclient.errors
import requests.exceptions
from wikitcms.page import ValidationPage
from wikitcms.wiki import Wiki

from .sections import (
    Section,
    build_catalog,
    normalize_matrix_name,
    resolve_section,
    visible_heading,
)
from .testcases import advertised_aliases, candidate_titles, match_test_rows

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
            "the result-table sections of one matrix instead; --section, "
            "--section-id, and --test select tests or inspect one test's "
            "result columns."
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
    section_group = list_parser.add_mutually_exclusive_group()
    section_group.add_argument(
        "--section",
        metavar="NAME",
        help=(
            "with --matrix, list the tests in one section selected by its "
            "visible heading or listed alias"
        ),
    )
    section_group.add_argument(
        "--section-id",
        metavar="ID",
        help=(
            "with --matrix, list the tests in the section with this exact "
            "displayed wiki section ID; IDs are revision-local"
        ),
    )
    list_parser.add_argument(
        "--test",
        metavar="TITLE",
        help=(
            "with --matrix, show the result columns of a test selected by "
            "its exact wiki title or listed shortcut; with --section or "
            "--section-id only that section is searched, otherwise the whole "
            "matrix is searched"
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


def _section_line(section: Section) -> str:
    """Format one section listing line with its stable usable alias."""
    line = f"  [{section.secid}] {section.display_heading}"
    if section.alias:
        line += f"  (alias: {section.alias})"
    return line


def _display_name(row) -> str:
    """Return a clean, distinct row name, or an empty string."""
    testcase = str(row.testcase)
    name = "" if row.name is None else str(row.name).strip()
    if not name or name == testcase or "[[" in name:
        return ""
    return name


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


def _report_section_choices(requested, sections, matches, ambiguous: bool) -> int:
    """Report section candidates on stderr and return the no-target exit."""
    if ambiguous:
        print(
            f"rere list: section {requested!r} is ambiguous; matching sections:",
            file=sys.stderr,
        )
        candidates = matches
    else:
        print(
            f"rere list: no test-result section matches {requested!r}; "
            "available sections:",
            file=sys.stderr,
        )
        candidates = sections
    for section in candidates:
        print(_section_line(section), file=sys.stderr)
    return EXIT_NO_TARGET


def _test_candidate_line(title: str, alias: str | None) -> str:
    """Format one test-title candidate without claiming a colliding alias."""
    line = f"  {title}"
    if alias:
        line += f"  (alias: {alias})"
    return line


def _report_test_choices(
    requested: str,
    rows,
    colliding: tuple[str, ...],
    scope: str,
) -> int:
    """Report unknown or colliding test titles on stderr and return exit 3."""
    if colliding:
        print(
            f"rere list: test alias {requested!r} is ambiguous in {scope}; "
            "matching titles:",
            file=sys.stderr,
        )
        for title in colliding:
            print(f"  {title}", file=sys.stderr)
    else:
        print(
            f"rere list: no test matches {requested!r} in {scope}; "
            "available tests:",
            file=sys.stderr,
        )
        for title, alias in candidate_titles(rows):
            print(_test_candidate_line(title, alias), file=sys.stderr)
    return EXIT_NO_TARGET


def _list_test_rows(page, rows, requested: str, scope: str) -> int:
    """Print one block per selected row, using only result-cell columns."""
    matches, colliding = match_test_rows(rows, requested)
    if colliding:
        return _report_test_choices(
            requested, rows, colliding=colliding, scope=scope
        )
    if not matches:
        return _report_test_choices(requested, rows, colliding=(), scope=scope)

    print(f"Matrix: {page.testtype}")
    print(f"Page: {page.name}")
    for row in matches:
        print(f"Test: {row.testcase}")
        print(f"  Section: [{row.secid}] {visible_heading(row.section)}")
        name = _display_name(row)
        if name:
            print(f"  Name: {name}")
        print("  Result columns:")
        for column in row.results.keys():
            print(f"    {column}")
    return EXIT_OK


def _list_matrix_section(
    page,
    catalog,
    section: str | None,
    section_id: str | None,
    test: str | None = None,
) -> int:
    """List tests or one test's result columns in a selected section."""
    matches = resolve_section(catalog, name=section, secid=section_id)
    if len(matches) != 1:
        selector = section if section is not None else section_id
        return _report_section_choices(
            selector, catalog.sections, matches, ambiguous=len(matches) > 1
        )

    selected = matches[0]
    if test is not None:
        scope = f"section [{selected.secid}] {selected.display_heading}"
        return _list_test_rows(page, selected.rows, test, scope)

    print(f"Matrix: {page.testtype}")
    print(f"Page: {page.name}")
    print(f"Section: [{selected.secid}] {selected.display_heading}")
    print("Tests:")
    aliases = advertised_aliases(selected.rows)
    for row in selected.rows:
        testcase = str(row.testcase)
        name = _display_name(row)
        suffix = f"  ({name})" if name else ""
        alias = aliases.get(testcase)
        if alias:
            suffix += f"  (alias: {alias})"
        print(f"  {testcase}{suffix}")
    return EXIT_OK


def _list_matrix(
    pages,
    requested: str,
    section: str | None = None,
    section_id: str | None = None,
    test: str | None = None,
) -> int:
    """List the result sections of one selected matrix page."""
    wanted = normalize_matrix_name(requested)
    matches = [
        page for page in pages if normalize_matrix_name(page.testtype) == wanted
    ]
    if not matches:
        return _report_matrix_choices(requested, pages, ambiguous=False)
    if len(matches) > 1:
        return _report_matrix_choices(requested, matches, ambiguous=True)

    page = matches[0]
    catalog = build_catalog(page.testtype, page)
    if section is not None or section_id is not None:
        return _list_matrix_section(
            page,
            catalog,
            section=section,
            section_id=section_id,
            test=test,
        )
    if test is not None:
        rows = [row for item in catalog.sections for row in item.rows]
        return _list_test_rows(page, rows, test, f"matrix {page.testtype}")

    print(f"Matrix: {page.testtype}")
    print(f"Page: {page.name}")
    if not catalog.sections:
        print("No test-result tables found.")
        return EXIT_OK

    print("Test-result sections:")
    for item in catalog.sections:
        print(_section_line(item))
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


def _list(
    wiki,
    matrix: str | None = None,
    section: str | None = None,
    section_id: str | None = None,
    test: str | None = None,
) -> int:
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
        return _list_matrix(
            pages,
            matrix,
            section=section,
            section_id=section_id,
            test=test,
        )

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

    if (args.section is not None or args.section_id is not None) and args.matrix is None:
        parser.error("--section and --section-id require --matrix")
    if args.test is not None and args.matrix is None:
        parser.error("--test requires --matrix")

    try:
        return _list(
            Wiki(),
            matrix=args.matrix,
            section=args.section,
            section_id=args.section_id,
            test=args.test,
        )
    except (
        mwclient.errors.MwClientError,
        requests.exceptions.RequestException,
    ) as err:
        print(f"rere list: wiki communication failed: {err}", file=sys.stderr)
        return EXIT_WIKI_ERROR
