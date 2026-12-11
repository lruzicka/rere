# rere

Read and report Fedora release validation results on the Fedora wiki.

## Scope

`rere list` inspects the wiki read-only. It shows:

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
the same heading. Both options require `--matrix` and are mutually exclusive.

`--test <title>` shows the concrete result columns of the selected test rows.
It accepts the exact canonical wiki title or the shortcut suffix advertised by
the section listing, and requires `--matrix`. With `--section` or
`--section-id`, only that section is searched; without either, the whole matrix
is searched. There is no fuzzy matching.

`rere report` reports exactly one result for the current Fedora validation
event. It reuses the `list` selectors exactly, so anything you can point at in
the listing can be written into:

```sh
rere report --matrix Base --section blocking-x86 --test QA:Testcase_boot \
    --type Workstation --result fail --bug 123456 --bug 234567 \
    --ref 'My note' --user lruzicka
```

- `--matrix` and `--test` are required. `--section`, `--section-id` and
  `--test-name` narrow the target the same way as in `list`; `--type` (alias
  `--env`) picks the result column. Columns match case-insensitively, but
  spaces and underscores stay distinct (`x86_64 BIOS` is not `x86 64 bios`),
  nothing is guessed, and omitting `--type` only works when exactly one
  row/column cell remains after all filters.
- `--result` is one of `pass`, `fail`, `warn` and is always required in some
  form: there is no implicit default. Optional defaults for `--user` and
  `--result` may come from the config file (below); command-line options
  always win.
- `--user` names the author shown in the result; it is never a login
  credential. Without it, a real report uses the logged-in wiki account
  name; a dry run cannot know it and says so.
- `--bug` is repeatable and accepts strictly positive numeric Bugzilla IDs.
- `--ref` is an optional single-line note of at most 250 characters after
  trimming; control characters and line breaks are rejected — in the input
  as given, so even edge padding cannot smuggle a newline in — and wikitext
  and HTML punctuation (`& { } [ ] < > | ' = ~ _ : * # ;`) are written as
  numeric character references, so a note can never change the page
  structure, summon a magic word, auto-link a URL, or start a list. An
  empty note inserts no `<ref>` at all.
- `--dry-run` previews the report: it shows the wiki host, the concrete page
  (never `Current`), the section, test, variant, column, status, and the
  planned `{{result}}` template, and never logs in or edits. With an unknown
  author the preview uses a visible placeholder author and marks the
  duplicate check as incomplete. A known duplicate (from `--user` or the
  config) is still reported in a dry run, with exit code `4`.
- `--staging` switches the target from `fedoraproject.org` to
  `stg.fedoraproject.org`.
- This slice always targets the current Fedora event; there are no options to
  pin a compose or another stream.

One invocation writes at most one new result, only through
`wikitcms`'s `page.add_result(result, row, env, allowdupe=False)`. A result by
the same author (compared case-insensitively) already in the cell is never
duplicated or overwritten: `rere` refuses before editing and exits `4`. After
writing, the same concrete page is re-read fresh and the exact result
(author, status, bugs, note) must be confirmed in the exact cell; if the
edit cannot be confirmed, or the write call fails after being attempted,
`rere` tells you to check the wiki before retrying and exits `1`.

## Configuration

`rere report` reads optional defaults from `$XDG_CONFIG_HOME/rere/config.ini`
or, without `XDG_CONFIG_HOME`, `~/.config/rere/config.ini`:

```ini
[report]
user = lruzicka
result = pass
```

Only the `[report]` section exists, with only the `user` and `result` keys;
anything else — including inherited `[DEFAULT]` keys — is a usage error. A
relative `XDG_CONFIG_HOME` value is invalid per the XDG spec and is ignored,
falling back to `~/.config`. `--config PATH` selects one explicit file
instead — a missing or broken explicit file is reported, never silently
ignored. `rere list` never reads any configuration. No credentials are ever
read or stored by `rere`; `user` is only the author text shown in results.

## Authentication

Reading (including `--dry-run`) is anonymous and never logs in. A real
`rere report` calls `Wiki.login()` before it resolves the current event, so
the target is resolved on the logged-in connection — a configured `--user`
never bypasses authentication. Fedora wiki logins use OpenID Connect
through `openidc-client>=0.4`, the minimum `wikitcms 2.6.23` works with for
token auth, and it is a normal required dependency of `rere`: Poetry and
PyPI installs bring it automatically, so an existing checkout only needs
one `poetry install` to pick it up — there is no separate step and nothing
is installed at run time.

The first login may open a browser for Fedora auth; the wiki then stores a
token for later runs. Token handling belongs to the wiki login, not to
`rere`. A failed login — for instance a failed token exchange, or a missing
`openidc-client` library in an environment installed before it became a
dependency — is reported as a clear login failure with exit code `1`, never
a traceback.

Exit codes:

- `0` — listing, preview, or a written *and confirmed* result;
- `1` — wiki communication failure, a failed write attempt, or an edit that
  could not be confirmed (check the wiki before retrying);
- `2` — command-line usage error, including invalid `--user`, `--bug`,
  `--ref`, `--config` content, or a missing `--result` when no default is
  configured;
- `3` — no current event, or an unknown or ambiguous matrix, section, test,
  variant, or result column;
- `4` — the result would duplicate one already in the cell.

Errors and suggested refinements go to stderr; output goes to stdout.

## Usage examples

```sh
rere list
rere list --matrix Installation
rere list --matrix Base --section blocking-x86
rere list --matrix Base --test QA:Testcase_some_test_name
rere report --matrix Base --test QA:Testcase_boot --dry-run   # preview, no login
rere report --matrix Base --section blocking-x86 --test QA:Testcase_boot \
    --type Workstation --result pass
rere report --matrix desktop --section-id 2 --test window_manager \
    --type Workstation --result pass --dry-run
```

The `desktop` example targets a row whose canonical wiki title is spelled
`QA:Testcase window manager` — a space after the prefix, as some live rows
are — and `--test window_manager` resolves it through the shortcut the
listing advertises. That row has two result columns, Workstation and KDE,
so `--type` must name one; `rere` never guesses between them.

See the `list` sections above for the details of matrix, section, alias, and
test-title matching; `report` accepts the same identifiers.

## Requirements and tests

Requires Python 3.9 or newer, `wikitcms>=2.6.23`, `mwclient`, `requests`, and
`openidc-client>=0.4` (all installed as direct dependencies; `openidc-client`
is what `wikitcms` uses for Fedora's OIDC wiki login). The test extra
installs pytest:

```sh
poetry install --extras test
poetry run pytest
```

The tests are offline: they replace only the wiki connection boundary with
objects backed by a local text store, so real `wikitcms` parsing and the real
`{{result}}`-writing machinery run against faked API edges. No test contacts
a wiki, logs in, or stores credentials.
