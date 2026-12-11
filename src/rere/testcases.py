"""Test-title aliases and exact selection for ``rere list --matrix``.

Only two real title families get a shortcut: the current ``QA:Testcase``
style — delimited by an underscore or a space, as live rows spell it —
and the legacy ``QA:TestCases/`` style.  Prefixes are stripped
case-insensitively, preserving the suffix exactly; namespace separators
are never flattened.
"""

from __future__ import annotations

from collections import defaultdict

# Shortcut-strippable prefixes, casefolded for matching.  The modern
# "QA:Testcase" family is delimited by an underscore or a space (live
# rows spell both, e.g. "QA:Testcase window manager"); the legacy
# "QA:TestCases/" namespace keeps its slash, which never collapses into
# the modern families.  All are ASCII, so casefolding keeps their length.
STRIPPABLE_PREFIXES = (
    "qa:testcase_",
    "qa:testcase ",
    "qa:testcases/",
)

_ALT_SELECTOR_PREFIX = "qa testcase "
_CANONICAL_SELECTOR_PREFIX = "qa:testcase "


def normalize_test_selector(text: str) -> str:
    """Normalize a title or alias for exact, case-insensitive selection.

    Underscores and whitespace are equivalent, and ``qa testcase ...`` is
    accepted as an alternative punctuation spelling of ``QA:Testcase_...``.
    Slashes are preserved so legacy namespaces stay distinct.
    """
    value = " ".join(str(text).replace("_", " ").split()).casefold()
    if value.startswith(_ALT_SELECTOR_PREFIX):
        value = _CANONICAL_SELECTOR_PREFIX + value[len(_ALT_SELECTOR_PREFIX) :]
    return value


def test_alias(title: str) -> str | None:
    """Return the exact suffix alias for a recognized title, if nonempty."""
    text = str(title)
    casefolded = text.casefold()
    for prefix in STRIPPABLE_PREFIXES:
        if casefolded.startswith(prefix) and len(text) > len(prefix):
            return text[len(prefix) :]
    return None


def advertised_aliases(rows) -> dict[str, str]:
    """Return aliases usable in a scope, keyed by exact canonical title.

    An alias is advertised only when it maps to one distinct canonical
    title in the supplied rows.  Repeating the same canonical title is fine.
    """
    alias_owners = defaultdict(set)
    exact_aliases = {}
    canonical_keys = {normalize_test_selector(row.testcase) for row in rows}
    for row in rows:
        title = str(row.testcase)
        alias = test_alias(title)
        if alias is None:
            continue
        exact_aliases[title] = alias
        alias_owners[normalize_test_selector(alias)].add(title)

    return {
        title: alias
        for title, alias in exact_aliases.items()
        if len(alias_owners[normalize_test_selector(alias)]) == 1
        and normalize_test_selector(alias) not in canonical_keys
    }


def match_test_rows(rows, selector: str) -> tuple[list, tuple[str, ...]]:
    """Return matching rows in page order plus any colliding alias titles.

    Exact canonical-title matches win over aliases.  An alias is usable only
    when it belongs to one distinct canonical title in the supplied scope.
    """
    wanted = normalize_test_selector(selector)
    canonical = [
        row for row in rows if normalize_test_selector(row.testcase) == wanted
    ]
    if canonical:
        return canonical, ()

    alias_titles = []
    seen = set()
    for row in rows:
        alias = test_alias(row.testcase)
        if alias is None or normalize_test_selector(alias) != wanted:
            continue
        title = str(row.testcase)
        if title not in seen:
            seen.add(title)
            alias_titles.append(title)

    if len(alias_titles) == 1:
        title = alias_titles[0]
        return [row for row in rows if str(row.testcase) == title], ()
    if len(alias_titles) > 1:
        return [], tuple(alias_titles)
    return [], ()


def candidate_titles(rows) -> list[tuple[str, str | None]]:
    """Return unique canonical titles in page order with usable aliases."""
    aliases = advertised_aliases(rows)
    found = []
    seen = set()
    for row in rows:
        title = str(row.testcase)
        if title in seen:
            continue
        seen.add(title)
        found.append((title, aliases.get(title)))
    return found
