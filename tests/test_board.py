#!/usr/bin/env -S python3 -I
"""Offline test of bin/board: body refs, slugs, scope and the dry-run cards. gh-benfleis-ro is
replaced by a fake. Run: python3 tests/test_board.py"""

import importlib.machinery
import importlib.util
import io
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "bin" / "board"
loader = importlib.machinery.SourceFileLoader("board", str(TOOL))
b = importlib.util.module_from_spec(importlib.util.spec_from_loader("board", loader))
loader.exec_module(b)
FAILS, COUNT = [], [0]


def check(name, cond):
    COUNT[0] += 1
    if not cond:
        print("FAIL " + name)
        FAILS.append(name)


R = b.REPO


def issue(n, title, typ=None, state="OPEN", body="", subs=(), board=True, parent=None):
    return {
        "number": n,
        "title": title,
        "state": state,
        "body": body,
        "updatedAt": "2026-11-13T00:00:00Z",
        "issueType": {"name": typ} if typ else None,
        "assignees": ["benfleis"],
        "parent": parent,
        "subIssues": [
            {"number": s, "title": f"t{s}", "state": "OPEN", "issueType": None, "repository": {"nameWithOwner": R}}
            for s in subs
        ],
        "projects": [{"org": "duckdblabs", "number": 43, "title": "E", "fields": {"Status": "Owned"}}] if board else [],
    }


def main():
    refs = b.body_refs(
        "see #12 and duckdb/duckdb-delta#309, [x](https://github.com/duckdb/unity_catalog/pull/159), "
        "<https://github.com/duckdblabs/duckdb-internal/issues/10120>, [#5](https://github.com/a/b/issues/5), #12 again"
    )
    check(
        "body refs: bare, cross-repo, PR url, issue url, link text ignored",
        refs
        == [
            ("duckdb/unity_catalog", 159, "pull"),
            (R, 10120, "issue"),
            ("a/b", 5, "issue"),
            (R, 12, "ref"),
            ("duckdb/duckdb-delta", 309, "ref"),
        ],
    )
    check("anchors are not refs", b.body_refs("[x](#section) heading #notanumber") == [])
    taken = set()
    check("slug", b.slug("Delta & Unity Catalog", taken) == "delta-unity-catalog")
    check("slug collision", b.slug("Delta & Unity Catalog", taken) == "delta-unity-catalog-2")

    data = {
        1: issue(1, "Proj", "Project", body="epics: #2; component #4"),
        2: issue(2, "Epic A", "Epic", body="tasks #3, community PR #99", subs=[5]),
        3: issue(3, "Task named", None),
        4: issue(4, "Comp", "Component", body="part of #1"),
        5: issue(5, "Sub task", None),
        99: issue(99, "unrelated old issue", None, state="CLOSED", board=False),
    }

    def fake(*args):
        if args[0] == "search":
            return (
                [{"number": 1}, {"number": 4}]
                if "assignee:" in args[1]
                else [
                    {"number": 1, "title": "x", "updated_at": "2026-11-13"},
                    {"number": 77, "title": "mention", "updated_at": "2026-11-12"},
                ]
            )
        if args[0] == "issue-fields":
            return data[int(args[2])]
        raise AssertionError(args)

    b.ro = fake
    issues, _why, inbox, dropped = b.pull(100)
    check("scope: assigned + body refs + sub-issues", sorted(issues) == [1, 2, 3, 4, 5])
    check("off-board bare ref dropped", dropped == {99: "named in #2"})
    check("inbox excludes the tree", [i["number"] for i in inbox] == [77])
    kids1 = [c["number"] for c in b.children_of(issues[1], issues)]
    check("ownership issue named in a body is not a child", kids1 == [2])
    check("component naming its project: no child", b.children_of(issues[4], issues) == [])
    kids2 = sorted(c["number"] for c in b.children_of(issues[2], issues))
    check("epic children: sub-issue + named task", kids2 == [3, 5])

    out = Path(tempfile.mkdtemp()) / "cards"
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = b.main(["pull", "--dry-run", "--out", str(out)])
    text = buf.getvalue()
    cards = sorted(str(c.relative_to(out)) for c in out.rglob("*.md"))
    check(
        "dry-run: exit 0, 5 cards under board/<owner>/<repo>/",
        code == 0 and len(cards) == 5 and all(c.startswith(f"board/{R}/issue-") for c in cards),
    )
    check("dry-run: file name issue-<N>--<slug>.md", f"board/{R}/issue-2--epic-a.md" in cards)
    check("tree: project root with epic under it", "- #1 Project: Proj" in text and "  - #2 Epic: Epic A" in text)
    check("dropped refs reported", "#99 named in #2" in text)
    card = (out / f"board/{R}/issue-2--epic-a.md").read_text()
    check("card header", f"Board: github:{R}#2" in card and "Status: Owned" in card and "Id:" not in card)
    check(
        "card children as github refs",
        f"github:{R}#5 (task, sub-issue)" in card and f"github:{R}#3 (task, named in body)" in card,
    )
    check("card keeps the remote body", "tasks #3, community PR #99" in card)

    # real pull into a throwaway task-notes repo: mirror branch + merge into workboard, main untouched
    import os
    import subprocess

    base = Path(tempfile.mkdtemp())
    repo = base / "tasks"
    repo.mkdir()

    def sh(*a, cwd=repo, check=True):
        return subprocess.run(["git", "-C", str(cwd), *a], capture_output=True, text=True, check=check).stdout

    os.environ.update(
        {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    )
    sh("init", "-q", "-b", "main")
    sh("commit", "-q", "--allow-empty", "-m", "init")
    main0 = sh("rev-parse", "main").strip()
    b.TASKS, b.WORKTREE = repo, base / "workboard"
    wt = b.WORKTREE

    def pull():
        o, e = io.StringIO(), io.StringIO()
        with redirect_stdout(o), redirect_stderr(e):
            c = b.main(["pull"])
        return c, o.getvalue(), e.getvalue()

    code, o, e = pull()
    check("pull: exit 0", code == 0)
    check("pull: main untouched", sh("rev-parse", "main").strip() == main0 and sh("status", "--porcelain") == "")
    check(
        "pull: workboard worktree on branch workboard",
        sh("rev-parse", "--abbrev-ref", "HEAD", cwd=wt).strip() == "workboard",
    )
    wt_files = sorted(sh("ls-files", "board", cwd=wt).split())
    mirror = sorted(sh("ls-tree", "-r", "--name-only", "remote/duckdblabs/duckdb-internal").split())
    check("pull: workboard has the mirror's cards", wt_files == mirror and len(mirror) == 5)
    check(
        "pull: merge commit with two parents and the trailer",
        len(sh("log", "-1", "--format=%P", cwd=wt).split()) == 2
        and "Agent: WORKBOARD" in sh("log", "-1", "--format=%B", cwd=wt),
    )

    code, o, e = pull()
    check(
        "second pull, nothing changed: no new mirror commit",
        code == 0
        and "no change" in o
        and sh("rev-list", "--count", "remote/duckdblabs/duckdb-internal").strip() == "1",
    )

    # a local edit to one card, a remote edit to another: both kept
    p2 = wt / f"board/{R}/issue-2--epic-a.md"
    p2.write_text(p2.read_text().replace("(local; written by the owner or the agents)", "Local tl;dr."))
    sh("commit", "-qam", "local tl;dr", cwd=wt)
    data[5]["body"] = "remote edit"
    data[5]["title"] = "Sub task renamed"
    code, o, e = pull()
    p5 = wt / f"board/{R}/issue-5--sub-task.md"
    check(
        "remote edit merged, local edit kept, slug kept after a rename",
        code == 0
        and "remote edit" in p5.read_text()
        and "Local tl;dr." in p2.read_text()
        and "# Sub task renamed" in p5.read_text(),
    )

    # both sides change the same lines: merge aborted, reported, workboard unchanged
    p5.write_text(p5.read_text().replace("remote edit", "local edit"))
    sh("commit", "-qam", "local body edit", cwd=wt)
    head = sh("rev-parse", "HEAD", cwd=wt)
    data[5]["body"] = "another remote edit"
    code, o, e = pull()
    check(
        "conflict: exit 3, file named, workboard unchanged and clean",
        code == 3
        and "issue-5--sub-task.md" in e
        and sh("rev-parse", "HEAD", cwd=wt) == head
        and sh("status", "--porcelain", cwd=wt) == "",
    )
    code, o, e = pull()
    check("the unmerged pull stays pending: the next pull reports it again", code == 3 and "no change" in o)

    print(f"{COUNT[0]} checks, {len(FAILS)} failed" if FAILS else f"{COUNT[0]} checks, all ok")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
