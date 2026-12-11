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
    subparsers.add_parser(
        "list",
        help="list current validation matrices and available composes",
        description=(
            "Show the validation matrices for the current Fedora event and "
            "deduplicated composes for the same release."
        ),
    )
    return parser


def _triple_text(dist: str, triple: tuple[str, str, str]) -> str:
    """Format a release/milestone/compose triple with its stream."""
    return " ".join(part for part in (dist, *triple) if part)


def _event_triple(event) -> tuple[str, str, str]:
    """Return the current event's release/milestone/compose triple."""
    return (str(event.release), str(event.milestone), str(event.compose))


def _current_matrices(event) -> list[str]:
    """Return current matrix names in wiki order, ignoring redirects."""
    return [
        page.testtype
        for page in event.result_pages
        if isinstance(page, ValidationPage) and not page.redirect
    ]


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


def _list(wiki) -> int:
    """Perform the read-only ``list`` operation."""
    event = wiki.get_current_event(dist="Fedora")
    if event is None:
        print(
            "rere list: no current Fedora validation event is available",
            file=sys.stderr,
        )
        return EXIT_NO_TARGET

    matrices = _current_matrices(event)
    current = _event_triple(event)
    if not matrices:
        target = _triple_text(event.dist, current)
        print(
            f"rere list: current validation event {target} has no validation matrices",
            file=sys.stderr,
        )
        return EXIT_NO_TARGET

    composes = _available_composes(wiki, event, current)

    print(f"Stream: {event.dist}")
    print(f"Release: {event.release}")
    print("Available matrices:")
    for testtype in matrices:
        print(f"  {testtype}")
    print()
    print("Available composes:")
    for triple in composes:
        marker = " (current)" if triple == current else ""
        print(f"  {_triple_text(event.dist, triple)}{marker}")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return its process exit code."""
    parser = build_parser()
    parser.parse_args(argv)

    try:
        return _list(Wiki())
    except (
        mwclient.errors.MwClientError,
        requests.exceptions.RequestException,
    ) as err:
        print(f"rere list: wiki communication failed: {err}", file=sys.stderr)
        return EXIT_WIKI_ERROR
