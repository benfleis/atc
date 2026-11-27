# atc

ATC stands for Air (or Agent) Traffic Control: tools and conventions for a box where several
coding agents work in parallel. It has a work queue over plain Markdown TODO files, and the
conventions for one agent session that hands out the work. It does not depend on a specific
agent or terminal multiplexer.

- **`bin/atc`**: lists ready work, records claims, closes and adds entries, commits by path,
  streams those commits as events, orders topics by frecency, keeps the owner's pins and
  mutes, and archives finished topics. A single Python 3 file, standard library only; it needs
  `git`. `bin/tasks`, its old name, is a symlink to it for a while.
- **[SPEC.md](SPEC.md)**: the TODO file format that `atc` reads.
- **[ATC.md](ATC.md)**: the orchestration role: one host session delegates to agents in
  multiplexer panes and keeps the high-level talk. Ends with an example for Claude Code + herdr.

## Layout

```
bin/atc       the queue tool; bin/tasks is its old name (a symlink)
tests/        end-to-end test of bin/atc on a throwaway repo
SPEC.md       TODO.md format, Status values, refs, claims, commits, commands, events
ATC.md        how the ATC session spawns, tracks, reaps and respawns agents
```

## Install

The tool works on `$TASKS_DIR` (default `/opt/workspace/state/tasks`), a git work tree, and keeps
its own state (log cursors) under `$ATC_STATE_DIR` (default `/opt/workspace/state/atc`). Put
`bin/` on your `PATH`:

```sh
export PATH="/opt/workspace/config/atc/bin:$PATH"
```

or link the tool into a directory that is on it:

```sh
ln -s /opt/workspace/config/atc/bin/atc ~/.local/bin/atc
```

Keep the checkout where agents in a sandbox can read it but not write it: host sessions run
this code.

## Use

| command | does |
| --- | --- |
| `atc ready [-p N] [--all]` | P0 and P1 work (to PN) that nobody holds and nothing blocks |
| `atc check` | entries and refs that do not parse or resolve; run after each edit |
| `atc claim REF --as NAME` | take an entry before you start on it |
| `atc release REF --as NAME` | give it back |
| `atc done REF WHY --as NAME` | `Status: done WHY` |
| `atc drop REF WHY --as NAME` | `Status: dropped WHY` |
| `atc block REF REF2... --as NAME` | `Status: blocked-by REF2; ...` |
| `atc note TOPIC TITLE --as NAME` | a new dated log entry; body from stdin |
| `atc create TOPIC --as NAME` | a new topic dir with an empty `TODO.md` |
| `atc commit PATH... -m MSG --as NAME` | commit these paths only, with an `Agent:` trailer |
| `atc log [--cursor NAME] [--now] [--wait \| --follow] [--json \| --brief]` | commits as events since the cursor, or from now on |
| `atc topics [--json] [--follow]` | topics in view order: pinned, normal, muted, hidden; by frecency |
| `atc pin TOPIC [1d\|3d\|7d]`, `atc unpin TOPIC` | keep a topic on top until the end of that day |
| `atc mute TOPIC 8h\|1d\|3d\|7d`, `atc hide TOPIC`, `atc unmute TOPIC [--why TEXT]` | hide a topic for a while, or until a new question or an unmute |
| `atc attention [--json]` | the live pin, mute and hide records |
| `atc archive TOPIC [--name NAME] --as NAME`, `atc unarchive NAME --as NAME` | move a finished topic to `archive/NAME/` and back |

Every command that writes the task notes also commits; pins and mutes go to
`$ATC_STATE_DIR/attention.json`, outside git. For example:

```sh
atc claim 'web/2026-10-12: Login fails' --as LOGIN-FIX
atc commit reviews/2026-10-17/LOGIN-FIX -m 'docs(reviews): login proxy repro' --as LOGIN-FIX
atc done 'web/2026-10-12: Login fails' fixed in 3f2a9c1 --as LOGIN-FIX
atc log --wait --cursor atc     # in another session: blocks until the next commit
```

See [SPEC.md](SPEC.md) for the rest.

## Development

Pre-commit hooks run ruff (lint and format), gitleaks (secrets) and basic file checks. Install
the git hook with a pre-commit that has a lasting Python: one from a shared, read-only toolchain
dir if the box has it, else a uv tool install:

```sh
command -v pre-commit || uv tool install pre-commit
pre-commit install
```

The hook records the Python of the pre-commit that installed it. A pre-commit from `uvx` lives in
the uv cache, so the hook would break when the cache is cleaned. To run all hooks by hand,
without an install:

```sh
uvx pre-commit run --all-files
```

`bin/check` runs ruff and every test; run it before main moves. One test alone (a throwaway repo
in a temp dir; takes a few seconds for the `--wait` case):

```sh
python3 tests/test_atc.py
```
