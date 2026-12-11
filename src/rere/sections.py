"""Section aliases and selection for ``rere list --matrix``.

The matrix page is parsed once by wikitcms; this module groups the resulting
rows by wiki section ID, computes stable aliases from visible headings, and
resolves a user-selected heading, alias, or displayed section ID.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from dataclasses import dataclass, field

_TAG = re.compile(r"<[^>]+>")
_LINK = re.compile(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]")
_QUOTES = re.compile(r"'{2,}")
_ARCH = re.compile(r"(?<![a-z0-9])(x86_64|aarch64)(?![a-z0-9])", re.IGNORECASE)
_SLUG_SEPARATORS = re.compile(r"[^a-z0-9]+")


def normalize_matrix_name(name: str) -> str:
    """Normalize a matrix name the same way as the CLI's matrix lookup."""
    return " ".join(str(name).replace("_", " ").split()).casefold()


def normalize_heading(text: str) -> str:
    """Normalize a heading for exact, wiki-like comparison."""
    return " ".join(str(text).replace("_", " ").split()).casefold()


def normalize_alias(text: str) -> str:
    """Normalize an alias for case-insensitive, padded selection."""
    return str(text).strip().casefold()


def visible_heading(raw: str | None) -> str:
    """Return a readable heading with wiki/HTML markup removed."""
    if raw is None:
        return ""
    text = str(raw)
    text = _TAG.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _QUOTES.sub("", text)
    text = html.unescape(text)
    return " ".join(text.split())


def _shorten_arch(match: re.Match[str]) -> str:
    return "x86" if match.group(1).casefold() == "x86_64" else "aarch"


def slugify_heading(heading: str) -> str:
    """Build a deterministic alias from visible heading text."""
    text = _ARCH.sub(_shorten_arch, heading)
    return _SLUG_SEPARATORS.sub("-", text.casefold()).strip("-")


def _curated(pairs: dict[str, str]) -> dict[str, str]:
    return {normalize_heading(heading): alias for heading, alias in pairs.items()}


# Curated aliases are scoped to one matrix.  Their aliases are reserved in
# that matrix even when the intended heading is absent from the current page.
CURATED_ALIASES = {
    "base": _curated(
        {
            "Release-blocking environments (x86_64)": "blocking-x86",
            "Release-blocking environments (aarch64)": "blocking-aarch",
            "RPM-based non-blocking environments (x86_64)": "rpm-x86",
            "RPM-based non-blocking environments (aarch64)": "rpm-aarch",
            "rpm-ostree-based non-blocking environments (x86_64)": "ostree-x86",
            "rpm-ostree-based non-blocking environments (aarch64)": "ostree-aarch",
        }
    ),
    "desktop": _curated(
        {
            "Release-blocking desktops: x86 / x86_64": "blocking-x86",
            "Release-blocking desktops: aarch64": "blocking-aarch",
            "Non release-blocking desktops: x86 / x86_64": "nonblocking-x86",
            "Non release-blocking desktops: aarch64": "nonblocking-aarch",
            "Sugar (non-blocking, all arches)": "sugar",
        }
    ),
    "installation": _curated(
        {
            "Default boot and install (x86_64)": "boot-x86",
            "Default boot and install (aarch64)": "boot-aarch",
            "AArch64 disk images": "disk-images-aarch",
            "Guided storage shrinking": "guided-storage-shrinking",
            "Fedora Media Writer": "media-writer",
        }
    ),
    "server": _curated(
        {
            "Domain joining tests: Active Directory": "join-ad",
            "Domain joining tests: FreeIPA": "join-freeipa",
            "FreeIPA server installation and functionality tests": "freeipa-server",
            "PostgreSQL server installation and functionality tests": "postgresql",
        }
    ),
}


@dataclass
class Section:
    """One distinct wiki result section and its rows, in page order."""

    secid: str
    heading: str
    rows: list = field(default_factory=list)
    alias: str | None = None

    @property
    def display_heading(self) -> str:
        return self.heading or "(untitled section)"


@dataclass
class SectionCatalog:
    """Sections plus the alias names that must fail closed in this matrix."""

    sections: list[Section]
    reserved_aliases: frozenset[str]
    blocked_aliases: frozenset[str]


def _collect_sections(page) -> list[Section]:
    sections = []
    by_id = {}
    for row in page.get_resultrows():
        secid = str(row.secid)
        section = by_id.get(secid)
        if section is None:
            section = Section(secid=secid, heading=visible_heading(row.section))
            by_id[secid] = section
            sections.append(section)
        section.rows.append(row)
    return sections


def build_catalog(matrix: str, page) -> SectionCatalog:
    """Parse a matrix once and assign only unambiguous, usable aliases."""
    sections = _collect_sections(page)
    curated = CURATED_ALIASES.get(normalize_matrix_name(matrix), {})
    reserved = frozenset(curated.values())
    heading_keys = [normalize_heading(section.heading) for section in sections]
    heading_counts = Counter(heading_keys)

    candidates = []
    curated_targets = []
    for section, heading_key in zip(sections, heading_keys):
        curated_alias = curated.get(heading_key)
        curated_targets.append(curated_alias is not None)
        candidates.append(curated_alias or slugify_heading(section.heading))

    alias_counts = Counter(alias for alias in candidates if alias)
    blocked = set()
    for section, heading_key, candidate, is_curated in zip(
        sections, heading_keys, candidates, curated_targets
    ):
        unsafe = not candidate
        if not is_curated and candidate in reserved:
            unsafe = True
        if alias_counts[candidate] > 1:
            unsafe = True
        if heading_counts[heading_key] > 1:
            unsafe = True
        other_heading_matches = heading_counts.get(candidate, 0) - int(heading_key == candidate)
        if other_heading_matches > 0:
            unsafe = True

        if unsafe:
            if candidate:
                blocked.add(candidate)
            section.alias = None
        else:
            section.alias = candidate

    return SectionCatalog(sections, reserved, frozenset(blocked))


def resolve_section(
    catalog: SectionCatalog, *, name: str | None = None, secid: str | None = None
) -> list[Section]:
    """Return sections selected by an exact displayed ID, alias, or heading."""
    if secid is not None:
        return [section for section in catalog.sections if section.secid == str(secid)]
    if name is None:
        return []

    query = normalize_alias(name)
    alias_matches = [
        section
        for section in catalog.sections
        if section.alias is not None and normalize_alias(section.alias) == query
    ]
    if alias_matches:
        return alias_matches

    # Reserved and collided aliases fail closed, even when a literal heading
    # happens to have the same spelling.  --section-id remains available.
    if query in catalog.reserved_aliases or query in catalog.blocked_aliases:
        return []

    heading_query = normalize_heading(name)
    return [
        section
        for section in catalog.sections
        if normalize_heading(section.heading) == heading_query
    ]
