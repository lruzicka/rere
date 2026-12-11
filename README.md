# rere

Read-only inspection of Fedora release validation pages on the Fedora wiki.

## Scope

This first slice provides only `rere list`. By default it shows:

- the validation matrices that actually exist for the wiki's current Fedora
  compose, in wiki order; and
- the deduplicated release/milestone/compose targets that have validation
  pages for the same Fedora release, with the current target marked.

`rere list --matrix <name>` shows the result-table sections of one existing
matrix instead, with a visible heading, its wiki section ID, and a stable
usable alias where one can be assigned.

`--section <name>` shows the tests in one section, selected by the exact full
visible heading or by the alias shown in the matrix listing. `--section-id <id>`
selects by the displayed section ID, which is useful when two sections share
the same heading. Both options require `--matrix`, are mutually exclusive, and
use only the current event's pages.

The command reads from the public Fedora wiki and never logs in, edits, or
creates pages.

## Usage

```sh
rere list
rere list --matrix Installation
rere list --matrix Base
rere list --matrix Base --section blocking-x86
rere list --matrix Base --section "Release-blocking environments (x86_64)"
rere list --matrix Base --section-id 2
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

Section lines look like:

```text
  [2] Release-blocking environments (x86_64)  (alias: blocking-x86)
```

The visible heading is shown without wiki or HTML markup. An alias, when shown,
is safe to select and is derived deterministically from the visible heading:
curated names include `x86`/`aarch` shortcuts such as `blocking-x86`,
`boot-aarch`, and `ostree-aarch`, while other headings use a lower-case,
hyphenated slug. Displayed headings keep the original architecture spelling
(`x86_64`, `aarch64`). Aliases do not depend on section order or section IDs, so
they remain stable when a page is renumbered. Generated aliases depend on the
current heading wording, so editing a heading can change or remove its alias.
Section IDs are valid only for one revision of a page; use `--section-id` with
the IDs shown for that revision.

If a heading or alias is duplicated, or if an alias would collide with another
heading, the ambiguous alias is not advertised and selection by that alias
fails closed. Curated aliases are reserved within their matrix and are never
rebound to an unrelated generated slug. Use the full heading when it is unique,
or `--section-id` when IDs are needed to distinguish duplicate headings.

With `--section`, matching accepts the exact full visible heading
case-insensitively, ignoring surrounding whitespace and treating underscores as
spaces, or accepts a listed alias. The output shows the concrete matrix and
page, the selected section, and the section's tests in wiki order. Each test is
shown by `row.testcase`, with the distinct `row.name` when available; result
columns and result values are not listed.

Exit codes for this slice:

- `0` — listing completed;
- `1` — wiki communication failure;
- `2` — command-line usage error, including a bare `rere`, `--section` or
  `--section-id` without `--matrix`, or combining `--section` with
  `--section-id`;
- `3` — no current event, the current event has no validation matrices, or the
  requested matrix, section, or section ID is unknown or ambiguous.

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
