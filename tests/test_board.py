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
    check("main: exit 0, cards written", code == 0 and len(list(out.glob("*.md"))) == 5)
    check("tree: project root with epic under it", "- #1 Project: Proj" in text and "  - #2 Epic: Epic A" in text)
    check("dropped refs reported", "#99 named in #2" in text)
    card = (out / "epic-a.md").read_text()
    check("card header", "Id: epic-a" in card and f"Board: github:{R}#2" in card and "Status: Owned" in card)
    check(
        "card children", "card:sub-task (task, sub-issue)" in card and "card:task-named (task, named in body)" in card
    )
    check("card keeps the remote body", "tasks #3, community PR #99" in card)
    # --import into a throwaway task-notes repo: cards committed on main, same tree on the mirror
    import os
    import subprocess

    repo = Path(tempfile.mkdtemp()) / "tasks"
    repo.mkdir()
    sh = lambda *a: subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True).stdout
    sh("init", "-q", "-b", "main")
    sh("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
    os.environ.update(
        {
            "TASKS_DIR": str(repo),
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
        }
    )
    b.TASKS = repo
    with redirect_stdout(io.StringIO()):
        code = b.main(["pull", "--import"])
    files = sorted(sh("ls-files", "board").split())
    mirror = sorted(sh("ls-tree", "-r", "--name-only", "remote/duckdb-internal").split())
    check("import: exit 0, 5 cards committed on main", code == 0 and len(files) == 5)
    check(
        "import: mirror branch holds the same tree",
        mirror == files and sh("rev-parse", "HEAD:board") == sh("rev-parse", "remote/duckdb-internal:board"),
    )
    check("import: commit carries the agent trailer", "Agent: WORKFLOW" in sh("log", "-1", "--format=%B"))
    anc = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", "remote/duckdb-internal", "HEAD"], check=False
    )
    check("import: mirror is not in main's history", anc.returncode == 1)
    check(
        "import: HEAD still on main, worktree clean",
        sh("rev-parse", "--abbrev-ref", "HEAD").strip() == "main" and sh("status", "--porcelain") == "",
    )
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        code = b.main(["pull", "--import"])
    check("import twice refused", code == 2)

    try:
        with redirect_stderr(io.StringIO()):
            b.main(["pull"])
        check("pull without --dry-run refused", False)
    except SystemExit as e:
        check("pull without --dry-run refused", e.code == 2)

    print(f"{COUNT[0]} checks, {len(FAILS)} failed" if FAILS else f"{COUNT[0]} checks, all ok")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
