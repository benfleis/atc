#!/usr/bin/env -S python3 -I
"""Offline test of `board changes` / `board seen` (bin/board_changes.py, through bin/board): a
throwaway task-notes repo with one mirror branch and a workboard worktree, seen marks in a temp
$ATC_STATE_DIR. No reader is called.
Run: python3 tests/test_board_changes.py"""

import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "bin" / "board"
loader = importlib.machinery.SourceFileLoader("board", str(TOOL))
b = importlib.util.module_from_spec(importlib.util.spec_from_loader("board", loader))
sys.modules["board"] = b
loader.exec_module(b)
FAILS, COUNT = [], [0]
R = "duckdblabs/duckdb-internal"

SOURCES = f"""
user = "me"
reader = "gh-benfleis-ro"

[[source]]
name = "internal"
repo = "{R}"
project = "duckdblabs/43"
writer = "laptop:gh"
visibility = "org"
push = "owner"
scope = ["is:open assignee:{{user}}"]
fields = ["Status"]
inbox = ["is:open involves:{{user}}"]
"""


def check(name, cond):
    COUNT[0] += 1
    if not cond:
        print("FAIL " + name)
        FAILS.append(name)


def card(n, title, typ="task", status="TODO", parent=None, children=(), body="body"):
    lines = [f"# {title}", "", f"Type: {typ}", f"Board: github:{R}#{n}", f"Status: {status}"]
    if parent:
        lines.append(f"Parent: github:{R}#{parent}")
    lines += [
        "Updated: 2026-11-13T00:00:00Z   State: open",
        "",
        "## tl;dr",
        "",
        "(local; written by the owner or the agents)",
        "",
    ]
    if children:
        lines += ["## Children", ""] + [f"- [ ] github:{R}#{c} (task, sub-issue) t{c}" for c in children] + [""]
    lines += ["## Board body", "", body, ""]
    return "\n".join(lines)


def path(n, s):
    return f"board/{R}/issue-{n}--{s}.md"


def main():
    tmp = Path(tempfile.mkdtemp())
    os.environ["ATC_STATE_DIR"] = str(tmp / "state")
    sf = tmp / "sources.toml"
    sf.write_text(SOURCES)
    src = b.load_sources(sf)[0]
    repo = tmp / "tasks"
    repo.mkdir()

    def sh(*a, cwd=repo):
        return subprocess.run(["git", "-C", str(cwd), *a], capture_output=True, text=True, check=True).stdout

    os.environ.update(
        {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    )
    sh("init", "-q", "-b", "main")
    sh("commit", "-q", "--allow-empty", "-m", "init")
    b.TASKS, b.WORKTREE = repo, tmp / "workboard"
    wt = b.WORKTREE
    A, B, C = path(1, "epic"), path(2, "task-b"), path(3, "task-c")
    files = {
        A: card(1, "Epic", "epic", "Long-running", children=[2]),
        B: card(2, "Task B"),
        C: card(3, "Task C", parent=1),
    }

    def mirror(files):
        b.record_mirror(src, dict(files), len(files))

    def merge():
        with redirect_stdout(io.StringIO()):
            return b.merge_mirror(src, len(files))

    def changes(*extra):
        o = io.StringIO()
        with redirect_stdout(o):
            code = b.main(["changes", "--json", "--sources", str(sf), *extra])
        assert code == 0, code
        rep = json.loads(o.getvalue())
        return rep, {c["path"]: c for c in rep["cards"]}

    def seen(*extra):
        with redirect_stdout(io.StringIO()):
            return b.main(["seen", "--sources", str(sf), *extra])

    mirror(files)
    check("first merge ok", merge() == 0)
    rep, cs = changes()
    check("first look: every card unseen, incoming new", all(c["unseen"] and c["incoming"]["new"] for c in cs.values()))
    check("first look: nothing outgoing or pending", not any(c["outgoing"] or c["pending"] for c in cs.values()))
    check(
        "tree: B under A (Children), C under A (Parent)",
        sorted(cs[A]["children"]) == [B, C] and cs[C]["parents"] == [A],
    )
    check("chain: C's chain is the epic", [x["path"] for x in cs[C]["chain"]] == [A] and cs[A]["chain"] == [])
    check(
        "context: title, type, status, state",
        (cs[A]["title"], cs[A]["type"], cs[A]["status"], cs[A]["state"]) == ("Epic", "epic", "Long-running", "open"),
    )
    check("inbox not recorded", rep["inbox"] == {"recorded": False, "items": []})

    check("seen without a target refuses", seen() == 1)
    check("seen --all", seen("--all") == 0 and (tmp / "state" / "board-seen.json").exists())
    rep, cs = changes()
    check(
        "after seen: quiet",
        rep["counts"]
        == {"cards": 3, "incoming": 0, "outgoing": 0, "pending": 0, "conflict": 0, "unseen": 0, "inbox_new": 0},
    )

    # remote: B's status moves and C's body changes; not merged yet
    files[B] = files[B].replace("Status: TODO", "Status: In Progress")
    files[C] = files[C].replace("\nbody\n", "\nremote body\nmore\n")
    mirror(files)
    rep, cs = changes()
    inc = cs[B]["incoming"]
    check(
        "incoming: header field change",
        inc and inc["fields"] == [{"name": "Status", "old": "TODO", "new": "In Progress"}],
    )
    check("incoming: one mirror commit since seen", inc and len(inc["commits"]) == 1)
    check("incoming: body +/-", cs[C]["incoming"]["body"] == {"added": 2, "removed": 1})
    check("pending: not merged, no conflict", cs[B]["pending"] and not cs[B]["pending"]["conflict"])
    check("pending: A untouched", cs[A]["pending"] is None and cs[A]["incoming"] is None)

    # local: C's body edited on the same line -> the pending merge would conflict on C
    (wt / C).write_text(files[C].replace("remote body\nmore", "local body"))
    rep, cs = changes()
    check("uncommitted local edit shows as outgoing + uncommitted", cs[C]["outgoing"] and cs[C]["uncommitted"])
    sh("commit", "-qam", "local C", cwd=wt)
    rep, cs = changes()
    check("conflict: C would conflict, B would not", cs[C]["pending"]["conflict"] and not cs[B]["pending"]["conflict"])
    check("conflict listed on the source", rep["sources"][0]["conflicts"] == [C])
    check("edited since seen: C", cs[C]["edited"] and not cs[B]["edited"])
    check("outgoing is against the merged mirror, not the tip: B not outgoing", cs[B]["outgoing"] is None)
    check("changes wrote no git", sh("status", "--porcelain", cwd=wt) == "")

    # resolve by taking the remote for C, then merge
    sh("reset", "-q", "--hard", "HEAD~1", cwd=wt)
    (wt / A).write_text(files[A].replace("Status: Long-running", "Status: Done"))
    sh("commit", "-qam", "local A", cwd=wt)
    check("merge ok", merge() == 0)
    rep, cs = changes()
    check("merged: nothing pending", rep["counts"]["pending"] == 0)
    check("merged: incoming stays until seen", cs[B]["incoming"] and cs[C]["incoming"])
    out = cs[A]["outgoing"]
    check(
        "outgoing: field change on A",
        out and out["fields"] == [{"name": "Status", "old": "Long-running", "new": "Done"}],
    )
    if hasattr(b, "plan_ops"):
        check("outgoing: ops from plan_ops", any("Done" in o["why"] for o in out["ops"]))

    rep, cs = changes("--card", B, "--diff")
    check("--card: one card", list(cs) == [B])
    check("--diff: incoming diff text", "+Status: In Progress" in cs[B]["incoming"]["diff"])
    o = io.StringIO()
    with redirect_stdout(o), redirect_stderr_null():
        code = b.main(["changes", "--sources", str(sf), "--card", "board/nope.md"])
    check("--card unknown: exit 1", code == 1)

    check("seen --card B", seen("--card", B) == 0)
    rep, cs = changes()
    check("seen one card: only B quiet", cs[B]["incoming"] is None and cs[C]["incoming"] is not None)

    # inbox recorded on the mirror
    files[f"board/{R}/inbox.json"] = json.dumps([{"number": 77, "title": "mention", "updated_at": "2026-11-12"}])
    mirror(files)
    rep, cs = changes()
    check("inbox: new item", rep["inbox"]["recorded"] and rep["counts"]["inbox_new"] == 1)
    seen("--inbox")
    rep, cs = changes()
    check("inbox: seen", rep["counts"]["inbox_new"] == 0)
    files[f"board/{R}/inbox.json"] = json.dumps([{"number": 77, "title": "mention", "updated_at": "2026-11-14"}])
    mirror(files)
    rep, cs = changes()
    check("inbox: new again when updated", rep["counts"]["inbox_new"] == 1)

    o = io.StringIO()
    with redirect_stdout(o):
        b.main(["changes", "--sources", str(sf)])
    check("human output: markers and counts", "# board changes: 3 cards" in o.getvalue() and "↓" in o.getvalue())

    print(f"{COUNT[0]} checks, {len(FAILS)} failed" if FAILS else f"{COUNT[0]} checks, all ok")
    return 1 if FAILS else 0


def redirect_stderr_null():
    from contextlib import redirect_stderr

    return redirect_stderr(io.StringIO())


if __name__ == "__main__":
    sys.exit(main())
