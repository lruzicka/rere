# rere

Read-only inspection of Fedora release validation pages on the Fedora wiki.

## Scope

This first slice provides only `rere list`. It shows:

- the validation matrices that actually exist for the wiki's current Fedora
  compose, in wiki order; and
- the deduplicated release/milestone/compose targets that have validation
  pages for the same Fedora release, with the current target marked.

The command reads from the public Fedora wiki and never logs in, edits, or
creates pages.

## Usage

```sh
rere list
```

The output starts with the selected stream and release, followed by
`Available matrices:` and `Available composes:` sections. The current compose
is marked `(current)`.

Exit codes for this slice:

- `0` — listing completed;
- `1` — wiki communication failure;
- `2` — command-line usage error, including a bare `rere`;
- `3` — no current event, or the current event has no validation matrices.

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
