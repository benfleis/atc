# Task notes format

`bin/atc` reads a tree of plain Markdown TODO files and treats them as a work queue. This file
describes that format, the commit rule for the tree, and the commands. People and agents edit the
files by hand or through `atc`; each `atc` command that writes also commits what it wrote.

## Layout

```
$TASKS_DIR/                 a git work tree; default /opt/workspace/state/tasks
  <topic>/TODO.md           one per long-lived topic
  atc/claims.log            who holds which entry
  reviews/<date>/<name>/    agent output, by date and agent (a convention; atc does not read it)
$ATC_STATE_DIR/             not in git; default /opt/workspace/state/atc
  cursors/<name>            `atc log --cursor` positions, one per consumer
```

A topic is the name of its directory: `[A-Za-z0-9_.-]+`. Only `*/TODO.md` one level down is read.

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
- `## ` lines are entry headings only after `---`; use `###` or lower inside an entry.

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
| `atc check` | reports entries without a `Status:` line, `blocked-by` refs that do not resolve, priority items that match no entry, and claims on refs that no longer resolve. Exits 1 if it finds any. Run it after each edit to a TODO file. |
| `atc claim REF --as NAME` | claims an entry. Do this before you start on it. |
| `atc release REF --as NAME` | gives a claim back. |
| `atc done REF WHY... --as NAME` | sets `Status: done WHY`. Refuses a closed entry. |
| `atc drop REF WHY... --as NAME` | sets `Status: dropped WHY`. |
| `atc block REF REF2... --as NAME` | sets `Status: blocked-by REF2; ...`, with the full refs. |
| `atc note TOPIC TITLE [--status S] --as NAME` | appends `## <today>: TITLE`, `Status: S` (default `open`) and a body from stdin to `TOPIC/TODO.md`. Refuses a title that exists for today. Use `</dev/null` for no body. |
| `atc create TOPIC --as NAME` | makes `TOPIC/` and a `TODO.md` with a title, an empty priority list and the `---` line. Refuses a topic that has one. |
| `atc commit PATH... -m MSG --as NAME` | `git add` and commit only these paths, with the `Agent:` trailer. Refuses the whole tree (`.`), paths outside it and option-like paths; takes paths literally (no globs); retries while another process holds the index lock. |
| `atc log [--cursor NAME] [--now] [--wait \| --follow] [--json \| --brief]` | prints events; see below. |

`done`, `drop`, `block` and `note` write the TODO file as a whole (temporary file, then rename)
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
- `kind`: `claim`, `release`, `done`, `drop`, `block`, `note` or `create` for commits made by
  those commands (subject `chore(tasks): <kind> <ref>`, or `<topic>` for `create`); `commit` for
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
