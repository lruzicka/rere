"""Helpers shared by the CLI commands over the current validation event."""

from __future__ import annotations

from wikitcms.page import ValidationPage


def event_triple(event) -> tuple[str, str, str]:
    """Return the event's release/milestone/compose triple as strings."""
    return (str(event.release), str(event.milestone), str(event.compose))


def triple_text(dist: str, triple: tuple[str, str, str]) -> str:
    """Format a stream and a release/milestone/compose triple for display."""
    return " ".join(part for part in (dist, *triple) if part)


def current_validation_pages(event) -> list[ValidationPage]:
    """Return the event's validation pages in wiki order, ignoring redirects."""
    return [
        page
        for page in event.result_pages
        if isinstance(page, ValidationPage) and not page.redirect
    ]
