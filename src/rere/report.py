"""Selection, validation and writing for ``rere report``.

``cli.py`` only parses arguments, chooses the wiki host, and maps errors
to exit codes; everything else about reporting one result lives here.

* Optional ``[report]`` defaults (author, result) come from
  :mod:`rere.config` and all metadata is validated before any wiki
  connection is made.
* Target selection reuses the ``rere list`` selectors exactly:
  :func:`rere.sections.build_catalog` for sections (visible heading,
  listed alias, or section ID) and :func:`rere.testcases.match_test_rows`
  for test titles and shortcuts.  Rows may be narrowed further by
  variant name (``--test-name``) and by result column (``--type`` or
  ``--env``, matched case-insensitively but never by folding underscores
  and spaces).  Auto-selection happens only when exactly one
  row/column cell remains; nothing is guessed.
* ``--dry-run`` previews the result with the ``wikitcms`` ``Result``
  template without logging in or editing.  A real report logs in FIRST
  (``--user`` is only the author text shown in the result, never a
  credential), then resolves the current event and target on the
  logged-in connection, refuses a duplicate by the same author compared
  case-insensitively, and writes exactly once through
  ``page.add_result(result, row, env, allowdupe=False)``.  Revision
  conflicts are the library's business; ``rere`` never retries an edit.
  The write is confirmed by re-reading the same concrete page through
  ``wiki.pages[page.name]``; a returned empty duplicate list alone is
  never treated as proof of a completed edit.
"""

from __future__ import annotations

import argparse
import re
import unicodedata
from dataclasses import dataclass, field

import mwclient.errors
import requests.exceptions
from wikitcms.result import Result, ResultRow

from .config import ConfigError, load_report_defaults
from .events import current_validation_pages, event_triple, triple_text
from .sections import build_catalog, normalize_matrix_name, resolve_section, visible_heading
from .testcases import candidate_titles, match_test_rows

EXIT_OK = 0
EXIT_WIKI_ERROR = 1
EXIT_NO_TARGET = 3
EXIT_DUPLICATE = 4

HOST = "fedoraproject.org"
STAGING_HOST = "stg.fedoraproject.org"
PLACEHOLDER_AUTHOR = "(unknown author)"

RESULT_CHOICES = ("pass", "fail", "warn")
NOTE_LIMIT = 250
_LINE_SEPARATORS = "\u2028\u2029"

_AUTHOR_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_BUG_RE = re.compile(r"[0-9]+")

# Characters MediaWiki would treat as markup or HTML are written as numeric
# character references, so a plain note can never change page structure:
# entities/list/heading/template/link/table markup and signatures.
_NOTE_ESCAPES = {
    "&": "&#38;",
    "<": "&#60;",
    ">": "&#62;",
    "{": "&#123;",
    "}": "&#125;",
    "[": "&#91;",
    "]": "&#93;",
    "|": "&#124;",
    "'": "&#39;",
    "=": "&#61;",
    "~": "&#126;",
    # underscores make wiki magic words (__TOC__ and friends), colons make
    # bare URLs auto-link, and * # ; are list and definition-list marks
    "_": "&#95;",
    ":": "&#58;",
    "*": "&#42;",
    "#": "&#35;",
    ";": "&#59;",
}


class ReportError(Exception):
    """A report failure; :attr:`exit_code` is the process exit status."""

    exit_code = EXIT_WIKI_ERROR

    def __init__(self, message, exit_code=None):
        super().__init__(message)
        if exit_code is not None:
            self.exit_code = exit_code


class UsageError(ReportError):
    """Invalid metadata or configuration, before any wiki access."""

    exit_code = 2


class TargetError(ReportError):
    """A missing or ambiguous report target."""

    exit_code = EXIT_NO_TARGET


class DuplicateError(ReportError):
    """The result would duplicate one already in the cell."""

    exit_code = EXIT_DUPLICATE


# Metadata validation, shared by CLI arguments and config defaults.


def safe_author(value: str) -> str:
    """Validate a report author name and return it stripped of padding."""
    author = str(value).strip()
    if not _AUTHOR_RE.fullmatch(author):
        raise ValueError(
            f"{value!r} is not a safe report author name (ASCII letters, "
            "digits, '_' or '-', starting with a letter or digit)"
        )
    return author


def safe_author_argument(value: str) -> str:
    """Argparse wrapper around :func:`safe_author`."""
    try:
        return safe_author(value)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err


def positive_bug_id(value: str) -> str:
    """Validate one Bugzilla ID as a strictly positive number."""
    bug = str(value).strip()
    if not _BUG_RE.fullmatch(bug) or int(bug) <= 0:
        raise ValueError(f"{value!r} is not a valid Bugzilla ID (a positive number)")
    return bug


def positive_bug_argument(value: str) -> str:
    """Argparse wrapper around :func:`positive_bug_id`."""
    try:
        return positive_bug_id(value)
    except ValueError as err:
        raise argparse.ArgumentTypeError(str(err)) from err


def validated_result(value: str) -> str:
    """Validate a result status from the config as one of the choices."""
    result = str(value).strip().lower()
    if result not in RESULT_CHOICES:
        raise UsageError(
            f"the configured default result {value!r} is invalid "
            f"(expected one of: {', '.join(RESULT_CHOICES)})"
        )
    return result


def validated_note(value: str | None) -> str | None:
    """Return a trimmed single-line note of at most 250 characters.

    Line breaks and control characters are rejected in the ORIGINAL string,
    before trimming, so padding a note with newlines cannot smuggle them
    past the check; a whitespace-only note counts as no note at all.
    """
    if value is None:
        return None
    original = str(value)
    if any(
        unicodedata.category(char) == "Cc" or char in _LINE_SEPARATORS
        for char in original
    ):
        raise UsageError("--ref must be a single line without line breaks or control characters")
    note = original.strip()
    if not note:
        return None
    if len(note) > NOTE_LIMIT:
        raise UsageError(
            f"--ref is too long: {len(note)} characters after trimming; "
            f"the limit is {NOTE_LIMIT}"
        )
    return note


def escape_note(note: str) -> str:
    """Escape wikitext/HTML structural punctuation as character references."""
    return "".join(_NOTE_ESCAPES.get(char, char) for char in note)


def _note_comment(note: str | None) -> str:
    """The ``<ref>`` comment for a note; an empty note inserts no ref tag."""
    if not note:
        return ""
    return f"<ref>{escape_note(note)}</ref>"


@dataclass
class ReportSpec:
    """One validated report request."""

    matrix: str
    test: str
    section: str | None = None
    section_id: str | None = None
    test_name: str | None = None
    column: str | None = None
    user: str | None = None
    result: str | None = None
    bugs: list[str] = field(default_factory=list)
    note: str | None = None
    dry_run: bool = False


def prepare_report(args) -> ReportSpec:
    """Apply config defaults and validate everything, before any wiki."""
    try:
        default_user, default_result = load_report_defaults(args.config)
    except ConfigError as err:
        raise UsageError(str(err)) from err

    user = args.user
    if user is None and default_user is not None:
        try:
            user = safe_author(default_user)
        except ValueError as err:
            raise UsageError(f"the configured default user: {err}") from err

    result = args.result
    if result is None and default_result is not None:
        result = validated_result(default_result)
    if result is None:
        raise UsageError(
            "--result is required unless a default result is configured "
            "in the [report] section of the configuration file"
        )

    return ReportSpec(
        matrix=args.matrix,
        test=args.test,
        section=args.section,
        section_id=args.section_id,
        test_name=args.test_name,
        column=args.column,
        user=user,
        result=result,
        bugs=list(args.bug or []),
        note=validated_note(args.ref),
        dry_run=args.dry_run,
    )


# Target resolution, sharing the list selectors.


@dataclass
class Target:
    """One uniquely selected result cell on a concrete page."""

    page: object
    row: ResultRow
    column: str


def resolve_target(event, spec: ReportSpec) -> Target:
    """Resolve the report target on an already-current validation event."""
    pages = current_validation_pages(event)
    if not pages:
        target = triple_text(event.dist, event_triple(event))
        raise TargetError(
            f"the current validation event {target} has no validation matrices"
        )
    page = _matrix_page(pages, spec.matrix)
    catalog = build_catalog(page.testtype, page)
    rows, scope = _scoped_rows(catalog, page, spec)
    rows = _matched_test_rows(rows, spec, scope)
    rows = _named_rows(rows, spec)
    cells = _selected_cells(rows, spec, scope)
    row, column = cells[0]
    validate_editable_cell(row, column, scope)
    return Target(page=page, row=row, column=column)


def _section_line(section) -> str:
    line = f"  [{section.secid}] {section.display_heading}"
    if section.alias:
        line += f"  (alias: {section.alias})"
    return line


def _test_line(title, alias) -> str:
    return f"  {title}  (alias: {alias})" if alias else f"  {title}"


def _row_line(row) -> str:
    line = f"[{row.secid}] {visible_heading(row.section)} - {row.testcase}"
    if str(row.name) != str(row.testcase):
        line += f" ({row.name})"
    return line


def _cell_line(row, column) -> str:
    return f"  {_row_line(row)} - {column}"


def _matrix_page(pages, requested: str):
    wanted = normalize_matrix_name(requested)
    matches = [
        page for page in pages if normalize_matrix_name(page.testtype) == wanted
    ]
    if not matches:
        raise TargetError(
            f"no validation matrix matches {requested!r}; available matrices:\n"
            + "\n".join(f"  {page.testtype}" for page in pages)
        )
    if len(matches) > 1:
        raise TargetError(
            f"the matrix name {requested!r} is ambiguous; matching candidates:\n"
            + "\n".join(f"  {page.testtype}" for page in matches)
        )
    return matches[0]


def _scoped_rows(catalog, page, spec: ReportSpec):
    if spec.section is None and spec.section_id is None:
        rows = [row for item in catalog.sections for row in item.rows]
        return rows, f"matrix {page.testtype}"

    selector = spec.section if spec.section is not None else spec.section_id
    option = "--section" if spec.section is not None else "--section-id"
    matches = resolve_section(catalog, name=spec.section, secid=spec.section_id)
    if not matches:
        raise TargetError(
            f"no test-result section matches {selector!r} (from {option}); "
            "available sections:\n"
            + "\n".join(_section_line(item) for item in catalog.sections)
        )
    if len(matches) > 1:
        raise TargetError(
            f"the section {selector!r} is ambiguous; matching sections:\n"
            + "\n".join(_section_line(item) for item in matches)
        )
    selected = matches[0]
    return selected.rows, f"section [{selected.secid}] {selected.display_heading}"


def _matched_test_rows(rows, spec: ReportSpec, scope: str):
    matches, colliding = match_test_rows(rows, spec.test)
    if colliding:
        raise TargetError(
            f"the test shortcut {spec.test!r} is ambiguous in {scope}; "
            "matching titles:\n"
            + "\n".join(f"  {title}" for title in colliding)
        )
    if not matches:
        raise TargetError(
            f"no test matches {spec.test!r} in {scope}; available tests:\n"
            + "\n".join(_test_line(title, alias) for title, alias in candidate_titles(rows))
        )
    return matches


def _named_rows(rows, spec: ReportSpec):
    if spec.test_name is None:
        return rows
    wanted = str(spec.test_name).strip().casefold()
    matches = [
        row for row in rows if str(row.name or "").strip().casefold() == wanted
    ]
    if not matches:
        names = []
        for row in rows:
            name = str(row.name or "").strip()
            if name and name not in names:
                names.append(name)
        raise TargetError(
            f"no selected result row is named {spec.test_name!r}; available variants:\n"
            + "\n".join(f"  {name}" for name in names)
        )
    return matches


def _selected_cells(rows, spec: ReportSpec, scope: str):
    """Exactly one row/column cell must remain; never guess a target."""
    if spec.column is None:
        cells = [(row, column) for row in rows for column in row.results]
        if len(cells) == 1:
            return cells
        if not cells:
            raise TargetError(f"the selected rows in {scope} have no result columns")
        raise TargetError(
            f"several result cells match in {scope}; narrow the choice with "
            "--type/--env and --test-name:\n"
            + "\n".join(_cell_line(row, column) for row, column in cells)
        )

    wanted = str(spec.column).strip().casefold()
    cells = [
        (row, column)
        for row in rows
        for column in row.results
        if str(column).strip().casefold() == wanted
    ]
    if len(cells) == 1:
        return cells
    if not cells:
        raise TargetError(
            f"no result column matches {spec.column!r} in {scope}; columns are "
            "never guessed. Available columns:\n"
            + "\n".join(f"  {_row_line(row)}: " + ", ".join(row.results) for row in rows)
        )
    raise TargetError(
        f"several result cells match {spec.column!r} in {scope}; narrow the "
        "choice with --test-name:\n"
        + "\n".join(_cell_line(row, column) for row, column in cells)
    )


# The wikitcms editor addresses a cell through the row's section ID and the
# position of the column header: it sorts rows by int(secid) and edits
# cells[row.columns.index(env)].  Both are only safe for a plain numbered
# section with exactly one header of that name, so anything else is refused
# before any edit.
_SECTION_ID_RE = re.compile(r"[0-9]+")


def validate_editable_cell(row: ResultRow, column: str, scope: str = "") -> None:
    """Raise :class:`TargetError` unless the cell is safely editable."""
    headers = [str(header) for header in getattr(row, "columns", None) or []]
    count = headers.count(column)
    if count == 0:
        raise TargetError(
            f"the result column {column!r} has no matching table header"
            f"{_in_scope(scope)}; rere cannot locate an editable cell for it"
        )
    if count > 1:
        raise TargetError(
            f"the result column {column!r} is repeated {count} times in the "
            f"table headers{_in_scope(scope)}; wikitcms would edit the first "
            "such column, so rere refuses to write into an ambiguous header"
        )
    secid = str(row.secid)
    if not _SECTION_ID_RE.fullmatch(secid):
        raise TargetError(
            f"the selected section ID {secid!r} is not a plain number; only "
            "numbered wiki sections are editable by rere"
        )


def _in_scope(scope: str) -> str:
    return f" in {scope}" if scope else ""


# Duplicate detection and write confirmation.


def find_author_duplicate(target: Target, author: str):
    """Return an existing result in the cell by the same author, casefolded."""
    author_key = str(author).strip().casefold()
    for result in target.row.results.get(target.column, []):
        user = getattr(result, "user", None)
        if user and str(user).strip().casefold() == author_key:
            return result
    return None


def _same_cell(row: ResultRow, target: Target) -> bool:
    """Same section ID, heading, test title, variant and column name."""
    return (
        str(row.secid) == str(target.row.secid)
        and visible_heading(row.section) == visible_heading(target.row.section)
        and str(row.testcase) == str(target.row.testcase)
        and str(row.name) == str(target.row.name)
    )


def confirmed_result(wiki, target: Target, result) -> bool:
    """Re-read the same concrete page fresh and confirm the exact result.

    The identity match requires the exact target column as well: two rows
    may share section ID, heading, test and variant name while exposing
    different columns, and only one of them is the target.  Within the
    cell there must be exactly one result by the author, and that result
    must match status, bugs and note in full.
    """
    try:
        fresh = wiki.pages[target.page.name]
        if getattr(fresh, "redirect", False):
            # The page moved or became a redirect; the re-read is not a
            # trustworthy confirmation of what was edited.
            return False
        rows = fresh.get_resultrows()
    except (
        mwclient.errors.MwClientError,
        requests.exceptions.RequestException,
        KeyError,
    ) as err:
        raise ReportError(
            f"could not confirm the edit while re-reading the page: {err}; "
            "check the wiki before retrying"
        ) from err

    identity = [
        row
        for row in rows
        if _same_cell(row, target) and target.column in row.results
    ]
    if len(identity) != 1:
        return False
    cell = identity[0].results[target.column]
    author_key = (result.user or "").strip().casefold()
    by_author = [
        parsed
        for parsed in cell
        if (parsed.user or "").strip().casefold() == author_key
    ]
    if len(by_author) != 1:
        return False
    parsed = by_author[0]
    expected_bugs = [str(bug) for bug in result.bugs or []]
    return (
        parsed.status == result.status
        and [str(bug) for bug in parsed.bugs or []] == expected_bugs
        and (parsed.comment or "").strip() == (result.comment or "").strip()
    )


# Login, preview and the single write.


def _login(wiki):
    """Log in for a real write; auth problems are reported without panic.

    ``--user`` never bypasses this: the edit needs an authenticated
    session regardless of who the result is attributed to.  ``openidc-client``
    is a required dependency, but a broken environment can still miss it:
    a missing library surfaces as an ImportError and a failed token
    exchange as RuntimeError('No token received'); both are clean exit 1.
    """
    try:
        wiki.login()
    except (
        mwclient.errors.MwClientError,
        requests.exceptions.RequestException,
        ImportError,
        RuntimeError,
    ) as err:
        raise ReportError(f"wiki login failed: {err}") from err
    if getattr(wiki, "logged_in", None) is False:
        raise ReportError(
            "wiki login finished but the session does not report a logged-in "
            "wiki account; reporting needs an authenticated session"
        )


def _login_author(wiki) -> str:
    """The author for a real write when --user/config gave none."""
    username = getattr(wiki, "username", None)
    if not username or not str(username).strip():
        raise ReportError(
            "login succeeded but the wiki account username is unknown; "
            "pass --user to attribute the result"
        )
    try:
        return safe_author(username)
    except ValueError as err:
        raise ReportError(
            f"the logged-in account cannot be used as the report author: {err}; "
            "pass --user"
        ) from err


def _current_event(wiki):
    event = wiki.get_current_event(dist="Fedora")
    if event is None:
        raise TargetError("no current Fedora validation event is available")
    return event


def _print_target_lines(host: str, target: Target, result: str):
    print(f"Host: {host}")
    print(f"Page: {target.page.name}")
    print(f"Section: [{target.row.secid}] {visible_heading(target.row.section)}")
    print(f"Test: {target.row.testcase}")
    print(f"Variant: {target.row.name}")
    print(f"Column: {target.column}")
    print(f"Status: {result}")


def _print_preview(host: str, target: Target, spec: ReportSpec, author):
    _print_target_lines(host, target, spec.result)
    comment = _note_comment(spec.note)
    if author is None:
        print("Author: unknown (no --user, no configured default; a real report")
        print("runs logged in and uses the wiki account name)")
        print("Duplicate check: incomplete, the author is not known for this dry run.")
    else:
        print(f"Author: {author}")
    display = author if author is not None else PLACEHOLDER_AUTHOR
    bare = Result(status=spec.result, user=display).result_template
    full = Result(
        status=spec.result, user=display, bugs=list(spec.bugs), comment=comment
    ).result_template
    print(f"Result template: {bare}")
    print(f"Planned wikitext: {full}")
    print("Dry run: nothing was written.")


def _print_written(host: str, target: Target, spec: ReportSpec, author: str):
    _print_target_lines(host, target, spec.result)
    print(f"Author: {author}")
    print("Result written and confirmed.")


def run_report(wiki, spec: ReportSpec, host: str) -> int:
    """Resolve the target, then preview or write one result."""
    author = spec.user
    if not spec.dry_run:
        _login(wiki)
        if author is None:
            author = _login_author(wiki)
    event = _current_event(wiki)
    target = resolve_target(event, spec)
    if author is not None:
        existing = find_author_duplicate(target, author)
        if existing is not None:
            raise DuplicateError(
                f"{author} already reported this cell "
                f"({existing.status}); a duplicate result is not written"
            )
    if spec.dry_run:
        _print_preview(host, target, spec, author)
        return EXIT_OK

    result = Result(
        status=spec.result,
        user=author,
        bugs=list(spec.bugs),
        comment=_note_comment(spec.note),
    )
    try:
        dupes = target.page.add_result(result, target.row, target.column, allowdupe=False)
    except (mwclient.errors.MwClientError, requests.exceptions.RequestException) as err:
        raise ReportError(f"the wiki edit failed: {err}; check the wiki before retrying") from err
    if dupes:
        raise DuplicateError(
            f"the wiki reports this result as a duplicate of an existing "
            f"result by {author}; nothing new was written: {dupes}"
        )
    if not confirmed_result(wiki, target, result):
        raise ReportError(
            "could not confirm that the result was saved; "
            "check the wiki before retrying"
        )
    _print_written(host, target, spec, author)
    return EXIT_OK
