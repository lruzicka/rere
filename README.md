# rere

Read-only inspection of Fedora release validation pages on the Fedora wiki.

## Scope

This first slice provides only `rere list`. By default it shows:

- the validation matrices that actually exist for the wiki's current Fedora
  compose, in wiki order; and
- the deduplicated release/milestone/compose targets that have validation
  pages for the same Fedora release, with the current target marked.

`rere list --matrix <name>` shows the result-table sections of one existing
matrix instead.

The command reads from the public Fedora wiki and never logs in, edits, or
creates pages.

## Usage

```sh
rere list
rere list --matrix Installation
```

The overview output starts with the selected stream and release, followed by
`Available matrices:` and `Available composes:` sections. The current compose
is marked `(current)`.

With `--matrix`, the full matrix name is matched case-insensitively; surrounding
whitespace is ignored and underscores are treated as spaces. The output shows
the canonical matrix name, the concrete page title, and one line per wiki
section that contains parsed test-result rows, in page order. Sections are
deduplicated by wiki section ID, so a repeated heading remains visible as
separate sections. A valid matrix without result tables still succeeds and says
`No test-result tables found.` The matrix lookup uses only the current event's
existing validation pages; it does not scan all composes for the release.

Exit codes for this slice:

- `0` — listing completed;
- `1` — wiki communication failure;
- `2` — command-line usage error, including a bare `rere`;
- `3` — no current event, the current event has no validation matrices, or the
  requested `--matrix` name is unknown or ambiguous.

## Requirements and tests

Requires Python 3.9 or newer, `wikitcms>=2.6.23`, `mwclient`, and `requests`
(installed as direct dependencies). The test extra installs pytest:

```sh
pip install -e '.[test]'
pytest
```

The tests are offline: they replace the wiki connection boundary with real
`wikitcms` page objects constructed from explicit information, and they do not
contact a wiki.
