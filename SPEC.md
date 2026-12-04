# Task notes format

`bin/atc` reads a tree of plain Markdown TODO files and treats them as a work queue. This file
describes that format, the commit rule for the tree, and the commands. People and agents edit the
files by hand or through `atc`; each `atc` command that writes also commits what it wrote.

## Layout

```
$TASKS_DIR/                 a git work tree; default /opt/workspace/state/tasks
  <topic>/TODO.md           one per long-lived topic
  atc/claims.log            who holds which entry
  archive/<name>/TODO.md    finished topics, moved there by `atc archive` (see Archive)
  reviews/<date>/<name>/    agent output, by date and agent (a convention; atc does not read it)
$ATC_STATE_DIR/             not in git; default /opt/workspace/state/atc
  cursors/<name>            `atc log --cursor` positions, one per consumer
  attention.json            pins, mutes and hides (see Attention)
```

A topic is the name of its directory: `[A-Za-z0-9_.-]+`; `archive` is reserved. Only `*/TODO.md`
one level down is read as a topic; `archive/*/TODO.md` only to resolve refs.

The tree holds text: notes, reports, small patches and repro scripts. Generated or downloaded
artifacts (build output, site bundles, fixtures, anything beyond a few MB) live outside it, in a
scratch area the report points to; a `.gitignore` is not a substitute, the files still sit in
every checkout.

## TODO.md

A TODO file has two parts, split by a line that is exactly `---`:

1. **Priorities.** A dated list of what to do next, newest thinking only. Rewrite it when the
   priorities change.
2. **Log.** A running list of entries, oldest first. New entries go at the bottom. Entries stay
   in the file when they close.

### Priorities

- A line that starts with `**P<n>**` (n = 0..9) opens priority level n. P0 is the highest.
- Any other line that starts with `**` closes the level.
- Under a level, each item is `- <date> <words>`, optionally followed by ` -- <note>`.
- An item names a log entry loosely: the entry with the same date and the most words in common
  with the item's text (`atc check` reports an item that matches no entry). Use the entry's
  title, or a short form of it.

Everything else above `---` (headings, prose) is ignored.

### Log entries

```
## <date>: <title>

Status: <status>

<free text: source, context, findings, links>
```

- `<date>` is `YYYY-MM-DD`, `YYYY-MM`, or `undated`. Use the date of the finding.
- The first non-empty line after the heading must be the `Status:` line.
- `Key: value` lines directly under `Status:` (no blank line between) are fields. `Kind: question`
  marks an entry that waits for the owner's answer: the ATC view shows it as a question card, and
  it is the one thing that wakes a muted topic (see [Attention](#attention)). Other fields (e.g.
  `Parent:`) are the view's; `atc` keeps them but reads only `Kind:`.
- `## ` lines are entry headings only after `---`; use `###` or lower inside an entry.
- A `Kind: question` entry lists its options as `- [n] text` lines, one per option (`- [3]
  other…` for free text); the view answers by number. Options written inline in prose ("a, or b")
  cannot be picked.
- `To: NAME[, NAME]` addresses an entry to agents (`atc tell`); an appended line that starts
  `@NAME:` addresses that line. Agents get both through `atc inbox`; they answer on the entry.
- A question that stops work names it in a `Blocks: <what>` field (e.g. `Blocks: merge
  delta#418--nested-interval-abort`); the view shows it (⛔), puts it first and jumps to it (`]b`).

### Text

Write prose at most 79 columns wide (`WIDTH` in the tool): smaller diffs, and the files read
well raw. Code blocks, indented code, tables, headings and lines that end in one long token
from column 79 on (a URL, a path) are exempt, as in markdownlint's MD013 with the shared
config (`~/.config/markdownlint/.markdownlint.yaml`, dotfiles). The ATC view reflows
text to its own width, so a paragraph may be wrapped anywhere within the limit. `atc note` and
`atc append` wrap the text they are given (paragraphs and list items rewrapped, code and tables
kept); for text edited by hand, `atc check` reports what is over.

### Status

| value | meaning |
| --- | --- |
| `open` | work to do |
| `blocked-by <ref>[; <ref>]` | waits for the named entries; ready again when all of them close |
| `done <commit, PR or why>` | closed |
| `dropped <why>` | closed without doing it |

Change the status when the work changes it. Do not delete closed entries.

## Refs

A ref names one log entry across all topics:

```
<topic>/<date>: <title>
```

A case-insensitive prefix of the title is enough if it matches exactly one entry of that topic
and date; an exact title wins over prefixes. Refs appear in `blocked-by` and in the claims log.
A ref into an archived topic still resolves, by the topic's old name, as closed.

## PR and issue refs

A GitHub issue or PR is written `<repo>#<n>--<slug>` (`uc#150--ccv2-default-schema`), or as a
link that shows the same text: `[uc#150--ccv2-default-schema](https://github.com/duckdb/unity_catalog/issues/150)`
(GitHub links the whole text; `issues/<n>` redirects to the PR when `<n>` is one). The double
dash parts the ref from its words at a glance, as in the board's `issue-<N>--<slug>.md`; a slug
starts with a letter (`delta#420-423` is a range, not a ref). Files whose
text syncs to GitHub (board cards) use the link form; elsewhere either form.

Two tables, tab-separated, each with a header row, joined on `repo` (`owner/repo`):

| file | columns | what | written by |
| --- | --- | --- | --- |
| `atc/repos.tsv` | `short`, `repo` | the short names refs use (`uc`, `az`): an alias table | hand; `--backfill` adds rows from `$ATC_SRC` |
| `atc/slugs.tsv` | `repo`, `number`, `slug` | the one slug of each issue or PR | `atc slug`; a hand edit renames a slug |

```
short	repo
uc	duckdb/unity_catalog
```

```
repo	number	slug
duckdb/unity_catalog	150	ccv2-default-schema
delta-io/delta-kernel-rs	612	kernel-scan-bug
```

A slug belongs to the issue, not to the short name: renaming a short name touches no slug. A repo
with no short name goes by its GitHub name (`delta-kernel-rs#612--kernel-scan-bug`) and needs no
`repos.tsv` row; its slugs make it known. A repo is known by its short name, its GitHub name
(`unity_catalog`, `duckdb-delta`) and `owner/repo`. A new number gets the first four words of its
GitHub title, stop words dropped (old text keeps whatever slug it was written with). The tables
read as they are in DuckDB:

```sql
select coalesce(r.short, split_part(s.repo, '/', 2)) || '#' || s.number || '-' || s.slug as ref
from 'atc/slugs.tsv' s left join 'atc/repos.tsv' r using (repo);
```

`note`, `append`, `tell` and `commit` refuse text that adds, outside code, `>` quotes and URLs:
- a bare `<repo>#<n>` of a known repo,
- a long repo name (`duckdb-delta#57--...` for `delta#57--...`),
- the old single dash (`uc#150-ccv2-default-schema`),
- another slug than the registry's.

The message names the ref the registry has (or `atc slug <ref>` to make one); `--allow-bare`
overrides. `commit` checks only the lines added vs `HEAD` in `.md` files; `atc check` reports
the same for the uncommitted lines of the whole tree, uncounted. GitHub's own syntax
(`owner/repo#n`, `#n`) and repos the registry does not name are left alone: there is no list of
words to skip. Old text predates the rule and is not checked.

## Claims

Claims are not in the TODO files. `atc/claims.log` is an append-only log, one event per line:

```
<utc-timestamp> <agent> claim|release <ref>
```

The last event for a ref wins. The tool writes the full title, takes a file lock while it
appends, commits the append, and refuses:

- a claim on an entry another agent holds, or on a closed entry;
- a release by an agent that does not hold the entry.

Lines that do not have this shape (e.g. a `#` header) are ignored.

## Commits

Any agent may commit in the task-notes repo, by path only:

- Commit only your own output (`reviews/<date>/<name>/`, or your task dir) and the files `atc`
  manages (TODO files, `atc/claims.log`).
- Never `git add -A`, `git add .` or `git commit -a`. The tree is shared: it holds other agents'
  half-written files and the user's edits.
- Write a conventional commit message, with a trailer `Agent: <name>`. Every agent sets its
  name, the orchestrator too (`Agent: ATC`). The human commits without the trailer: no trailer
  means the human.
- Do not change the repo's git config or hooks.

`atc commit` does all of this. The commands that write use it too.

Why agents commit and not only the host: the host already runs code that sandboxed agents wrote
(builds, tests), so host-only commits add no safety. They only cost round trips, and they turn
the log into one author's batches, so it no longer tells who did what and when. With per-agent
commits, the log is the event stream (see [Events](#events)).

## Commands

The tool is `atc`; `tasks`, its old name, still runs it for a while. The agent name comes from
`--as NAME` or `$TASKS_AGENT`; it must not contain spaces. The commands that write refuse to run
without it. Paths are absolute or relative to `$TASKS_DIR`.

| command | does |
| --- | --- |
| `atc ready [-p N] [--all]` | lists priority items at level ≤ N (default 1) that are not claimed, blocked or closed, by level then topic. `--all` also shows the others, with their state. |
| `atc check` | reports entries without a `Status:` line, `blocked-by` refs that do not resolve, priority items that match no entry, and claims on refs that no longer resolve. Exits 1 if it finds any. Run it after each edit to a TODO file. Also prints `style:` lines, which do not change the exit status: per TODO file, how many prose lines are over 79 columns (as markdownlint MD013 counts them, see [Text](#text)), and each open question without `- [n]` options. |
| `atc claim REF --as NAME` | claims an entry. Do this before you start on it. |
| `atc release REF --as NAME` | gives a claim back. |
| `atc done REF WHY... --as NAME` | sets `Status: done WHY`. Refuses a closed entry. |
| `atc drop REF WHY... --as NAME` | sets `Status: dropped WHY`. |
| `atc block REF REF2... --as NAME` | sets `Status: blocked-by REF2; ...`, with the full refs. |
| `atc note TOPIC TITLE [--status S] --as NAME` | appends `## <today>: TITLE`, `Status: S` (default `open`) and a body from stdin, wrapped at 79 columns (see [Text](#text)), to `TOPIC/TODO.md`. Refuses a title that exists for today. Use `</dev/null` for no body. |
| `atc append REF [TEXT...] --as NAME` | adds one line, `- <YYYY-MM-DD HH:MM>Z TEXT` (UTC), at the end of the entry's body; TEXT from the arguments, else stdin, wrapped at 79 columns with later lines indented two spaces. Open and closed entries both take it; an archived one does not. For the record of an exchange on the entry, e.g. what the owner said and where it went. |
| `atc create TOPIC --as NAME` | makes `TOPIC/` and a `TODO.md` with a title, an empty priority list and the `---` line. Refuses a topic that has one. |
| `atc commit PATH... -m MSG --as NAME` | `git add` and commit only these paths, with the `Agent:` trailer. Refuses the whole tree (`.`), paths outside it and option-like paths; takes paths literally (no globs); retries while another process holds the index lock. |
| `atc log [--cursor NAME] [--now] [--wait \| --follow] [--json \| --brief]` | prints events; see below. |
| `atc topics [--json] [--follow]` | topics in view order: pinned, normal, muted, hidden, each by frecency score; see [Topic order](#topic-order). |
| `atc pin TOPIC [1d\|3d\|7d]` | keeps TOPIC on top until the end of that calendar day (default `1d`, today). |
| `atc unpin TOPIC` | ends the pin. |
| `atc mute TOPIC 8h\|1d\|3d\|7d` | hides TOPIC for that long. |
| `atc hide TOPIC` | hides TOPIC with no end. |
| `atc unmute TOPIC [--why TEXT] [--as NAME]` | ends a mute or hide; with `--why`, the view shows "unmuted by NAME: TEXT" for a day. |
| `atc attention [--json]` | the live pin, mute and hide records, with their ends. |
| `atc tell NAME TITLE [--topic T] [--request] --as NAME` | a note addressed to agent NAME: `To: NAME` (and `Kind: request` with `--request`) under `Status:`, in topic T (default: the topic of NAME's claim, else `atc`); body from stdin, as for `note`. |
| `atc inbox NAME [--cursor C] [--wait] [--pending] [--json]` | messages to NAME since its cursor (`inbox-NAME`; a new one starts at now): notes with `To: NAME` (the body is the message) and appended lines `- <stamp> @NAME: text`, by anyone but NAME; `--wait` blocks until there is one. `--pending`: those of the last 14 days with no later event by NAME on that entry (not answered). Read by the agent-side pi extension `atc-inbox` (pi-atc). |
| `atc branches [REPO...] [--json]` | per repo under `$ATC_SRC` (default `/opt/workspace/src/d`, the ones with a `local/` dir): each open PR of ours (by us, from our fork, or with a local branch named like its head) with its slug (the registry's, else from the title; see [PR and issue refs](#pr-and-issue-refs)), head `owner:branch` and sha, the local push branch and its worktree (flagged if not at `local/<branch>[--pr<N>]`), `equal` / `ahead N` / `behind N` / `diverged N/M` vs GitHub (`?` if the GitHub head is not fetched), dirty files and commits behind the base (as of the last fetch); then worktree branches not tied to an open PR (`scratch` for `stack/*`, `tmp/*`). Read-only: one `gh pr list` per repo (`ATC_GH` overrides `gh`), no fetch. `--json`: one object per row. |
| `atc slug REF... [--link] [--json] [--as NAME]` | prints the slugged ref of each REF (`uc#150`, `owner/repo#150`, a GitHub URL); `--link` the link form. A number with no row gets one from its GitHub title (read-only `gh-benfleis-ro`, which sees the private repos; `ATC_GH` names a gh-like command instead), committed to `slugs.tsv` (needs `--as`). The commit line goes to stderr. See [PR and issue refs](#pr-and-issue-refs). |
| `atc slug --fix [--open] [--link] PATH...\|- [--as NAME]` | rewrites bare, long-name and other-slug refs to the registry's ref, in place (not committed) or stdin to stdout; numbers with no row get one first. `--open`: only refs to issues and PRs open on GitHub. `--link`: the link form, slugged refs too; text already inside `[...](...)` stays plain. |
| `atc slug --backfill [--dry-run] --as NAME` | adds a `repos.tsv` row for each repo under `$ATC_SRC` (upstream, else origin; the shortest dir name wins) and a `slugs.tsv` row for every number named in any `.md` file of the notes: the one the notes use most (the newer file wins a tie), else from the GitHub title. `--dry-run`: counts, fetches nothing. |
| `atc slug --dashes PATH...\|-` | the one-time move to the double dash: `<repo>#<n>-<slug>` becomes `<repo>#<n>--<slug>`, the slug as written, in place (not committed); a dir means its `.md` and `.log` files. Mechanical: everywhere but URLs (entry titles, `claims.log`, code alike, so refs to entries stay equal), known repos only. Run it over every tree at once (state/tasks, the board worktree, the docs), and with no agent mid-write. |
| `atc archive TOPIC [--name NAME] --as NAME` | moves a finished topic to `archive/NAME/`; see [Archive](#archive). |
| `atc unarchive NAME --as NAME` | moves it back to its topic. |

`pin`, `mute`, `hide`, `unpin` and `unmute` take `--as NAME` for the `by` field; without it the
record says `me`. They write `attention.json`, not the task notes, so they do not commit.

`done`, `drop`, `block`, `note` and `append` write the TODO file as a whole (temporary file, then rename)
and refuse if it changed while they edited it; run them again. `done` and `drop` also release a
claim on the entry, whoever holds it, in the same commit.

## Events

Each commit in the task-notes repo is an event. `atc log` prints one line per event, oldest
first:

```
<time>  <agent>  <kind>  <ref-or-subject>  [<files>]
```

- `time`: commit time, UTC, `YYYY-MM-DDTHH:MM:SSZ`.
- `agent`: the `Agent:` trailer; `me` (the human) if there is none. The git author is not used:
  all commits on a box often share one.
- `kind`: `claim`, `release`, `done`, `drop`, `block`, `note`, `append` or `create` for commits
  made by those commands (subject `chore(tasks): <kind> <ref>`, or `<topic>` for `create`); `commit` for
  anything else.
- `ref-or-subject`: the ref for the kinds above, the subject line for `commit`.
- `[<files>]`: the changed files, shown for `commit` only.

`--json` prints one object per line with the keys `time`, `agent`, `kind`, `ref`, `files` (a
list, for every kind) and `sha`.

`--brief` (or `--oneline`) is for a small terminal: one line per event, at most 100 columns
(`BRIEF_WIDTH` in the tool), no file list. Time (local, `YYYY-MM-DD HH:MM`), agent and kind
are fixed-width columns; the ref or subject fills the rest and ends in `…` when cut:

```
2026-10-17 12:31 me           commit  docs(atc): queue spawn, reap and respawn tools for the atc re…
2026-10-17 12:40 LOGIN-FIX    claim   web/2026-10-12: Login fails behind the proxy
2026-10-16 09:05 CI-REVIEW    done    web/2026-10-15: Move CI to the new runner
```

A **cursor** remembers the last event a consumer saw: `--cursor NAME` keeps the last-seen commit in
`$ATC_STATE_DIR/cursors/NAME` (default `/opt/workspace/state/atc/cursors/NAME`; not in git).
Without a cursor file, `log` shows all of history; each run then moves the cursor to the newest
event it printed. A cursor still at the old place, `$XDG_STATE_HOME/atc/NAME`, is copied over
the first time `atc` looks for it, so a consumer neither repeats nor skips events.

- `--now` skips the events so far, like `journalctl -b` skips earlier boots: only commits after
  the current one count. With `--cursor`, it moves the cursor to the current commit.

- `--wait` blocks until there is at least one event after the cursor, prints the events, moves
  the cursor, and exits. Without `--cursor` it waits for commits after the current one. It
  polls `HEAD` every 2 s; it does not watch files.
- `--follow` repeats `--wait` until interrupted, for a person at a terminal.

## Attention

Pins and mutes are the owner's attention, kept in `$ATC_STATE_DIR/attention.json`, outside git:
they change many times a day, and a commit per key press would flood `atc log` and wake every
`--wait`. They change what the ATC view shows, not what ATC or agents do.

| state | band in `atc topics` | ends when | command |
| --- | --- | --- | --- |
| pinned | `pinned`, top | its day ends, or `atc unpin` | `atc pin TOPIC [1d\|3d\|7d]`, default `1d` |
| normal | `normal` | n/a | default |
| muted | `muted` | its time ends, a wake-up, or `atc unmute` | `atc mute TOPIC 8h\|1d\|3d\|7d` |
| hidden | `hidden` | a wake-up, or `atc unmute` | `atc hide TOPIC` (= mute with no end) |

- **Pins count calendar days**, today being day 1: `1d` ends at local midnight tonight, `3d` at
  the end of the day after tomorrow, `7d` at the end of the 7th day. Local means `$ATC_TZ` (an
  IANA zone name; the sandbox runs in UTC), else the system zone. `pin 1d` at 23:50 lasts ten
  minutes; that is intended.
- **Mutes count wall-clock time** (`8h` = 8 hours from now).
- **Wake-up** (derived on read, nothing is written): a muted or hidden topic shows as `normal`
  when it has an open `Kind: question` entry that first reached the repo (first commit of its
  heading in `TOPIC/TODO.md`, or not committed yet) after the mute was set. Nothing else wakes it:
  not commits, notes, closed entries, a new P0 or an agent that waits. The record stays until it
  ends or the owner acts; a new `atc mute` or `hide` (a new `at`) puts the topic back to sleep.
  `atc topics` reports the wake-up as `woken: {"by": "question", "why": "<ref>"}`.
- **Manual wake-up**: `atc unmute TOPIC [--why TEXT] --as NAME` removes the record. With `--why`,
  the reason is kept for 24 h for the view to flash: `woken: {"by": NAME, "why": TEXT}`.
- One record per topic; a new command replaces the old one, whatever its kind. Expired records
  are dropped on the next write. `unpin` refuses a topic that is not pinned, `unmute` one that is
  not muted or hidden. All take a topic that has a `TODO.md`.

The file is written by `atc` only, under a lock, temporary file then rename, so parallel writers
keep each other's records. A host session reads it as data (JSON), never runs it.

```
{"version": 1,
 "topics": {
   "delta": {"set": "mute", "until": "2026-10-24T08:00:00Z", "at": "2026-10-23T16:00:00Z", "by": "me"},
   "uc":    {"set": "pin",  "until": "2026-10-23T22:00:00Z", "at": "2026-10-23T16:05:00Z", "by": "me"},
   "az":    {"set": "mute", "until": null,                   "at": "2026-10-23T16:07:00Z", "by": "me"}},
 "woken": {"colmap-writes": {"at": "2026-10-23T17:00:00Z", "by": "ATC", "why": "P3 landed, PR needs you"}}}
```

`ATC_NOW=<YYYY-MM-DDTHH:MM:SSZ>` fixes the clock, for tests.

## Topic order

`atc topics` lists every topic that has a `TODO.md`, in the order the ATC view shows them: by
band (pinned, normal, muted, hidden), inside a band by frecency score, highest first, ties by
topic name. One line per topic; `--json` gives
`{"topic", "band", "score", "until", "woken": {"by", "why"} | null}`, `until` being the end of
the pin or mute, if any. `--follow` prints the whole list again whenever it changes (a commit, an
attention write, a pin or mute that runs out; polled every 2 s), with a blank line between lists.

    score(topic) = Σ weight(e) · 2^(−age(e) / 3 d)     over the events of the last 14 days

| event | weight |
| --- | --- |
| owner commit or TODO edit in the topic (agent `me`) | 3 |
| agent `claim`, `release`, `note`, `append`, `block`, `done`, `drop`, `create` | 1 |
| agent `commit` | 0.5 |

An event belongs to a topic by its ref (the tool kinds), or by the first path component of each
file it touched (`commit`); a commit outside every topic counts for none. Nothing is stored: the
score is computed again on each call, from `atc log`. Priority is not in the score; to keep a
topic on top, pin it. The half-life and weights are first guesses, printed so they can be tuned.

## Archive

`atc archive TOPIC [--name NAME] --as NAME` moves a finished topic out of the task list:
`git mv TOPIC "archive/NAME"` in the task-notes repo, committed like the other `atc` writes
(subject `chore(tasks): archive <topic>`, event kind `archive`).

- `NAME` is `<date> - <domain> - <title>`, the date being the archive date. Example:
  `colmap-writes` → `archive/2026-10-23 - delta + unity catalog - colmap write support/`. Without
  `--name`, at a terminal, `atc` asks, with `<today> - ? - <topic>` filled in to edit; without a
  terminal it refuses. ATC gives the full name when it archives. Names contain spaces and `+`:
  quote them in shell commands.
- It refuses a topic with an open, blocked or claimed entry; a topic dir with uncommitted
  changes or stray files (the move would commit them, or leave them behind); a `NAME` that is not
  of that form, or that exists.
- It writes `Archived-from: <topic>` into the TODO head, above `---`. An old
  `<topic>/<date>: <title>` ref resolves into the archive, as closed, so `blocked-by` lines
  elsewhere stay valid. `atc check` reports an `archive/*/TODO.md` without that line.
- `atc` reads only `*/TODO.md` one level down as topics, so an archived topic drops out of
  `ready`, `topics` and the ATC view by itself. `git log --follow` keeps its history.
- `atc unarchive NAME --as NAME` moves it back to its `Archived-from` topic and removes the line.
  It refuses if that topic exists again.

## Example

`$TASKS_DIR/web/TODO.md`:

```
# web TODO

## Priorities (2026-10-17)

**P0**
- 2026-10-12 Login fails behind the proxy -- users are locked out.

**P1**
- 2026-10-15 Move CI to the new runner

---

## Log

## 2026-10-12: Login fails behind the proxy

Status: open

The proxy strips the `Authorization` header. Repro in `web/login-repro.md`.

## 2026-10-15: Move CI to the new runner

Status: blocked-by ops/2026-10-14: New runner pool

## 2026-10-16: Pin the node version

Status: done 3f2a9c1
```

```
$ atc ready --all
P0  web        ready    2026-10-12: Login fails behind the proxy
P1  web        blocked  2026-10-15: Move CI to the new runner  <- ops/2026-10-14: New runner pool
$ atc claim 'web/2026-10-12: Login fails' --as LOGIN-FIX
3f1e2d4 chore(tasks): claim web/2026-10-12: Login fails behind the proxy
$ atc log | tail -1
2026-10-17T12:30:05Z  LOGIN-FIX  claim  web/2026-10-12: Login fails behind the proxy
```
