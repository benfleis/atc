#!/usr/bin/env -S python3 -I
"""Offline test of bin/board: sources.toml, body refs, slugs, scope, cards, and the pull into the
workboard branch of a throwaway repo. The readers are replaced by a fake.
Run: python3 tests/test_board.py"""

import importlib.machinery
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "bin" / "board"
loader = importlib.machinery.SourceFileLoader("board", str(TOOL))
b = importlib.util.module_from_spec(importlib.util.spec_from_loader("board", loader))
loader.exec_module(b)
FAILS, COUNT = [], [0]
R = "duckdblabs/duckdb-internal"
AZ = "duckdb/duckdb-azure"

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
follow = true
fields = ["Status", "Subdomain", "Customer?"]
inbox = ["is:open involves:{{user}}"]

[[source]]
name = "azure"
repo = "{AZ}"
writer = "laptop:gh"
visibility = "public"
push = "owner"
scope = ["is:issue is:open assignee:{{user}}"]
fields = ["Milestone?", "Labels?"]
"""


def check(name, cond):
    COUNT[0] += 1
    if not cond:
        print("FAIL " + name)
        FAILS.append(name)


def issue(n, title, typ=None, state="OPEN", body="", subs=(), board=True, parent=None, repo=R, **extra):
    return {
        "number": n,
        "title": title,
        "state": state,
        "body": body,
        "updatedAt": "2026-11-13T00:00:00Z",
        "issueType": {"name": typ} if typ else None,
        "assignees": ["me"],
        "labels": extra.get("labels", []),
        "milestone": extra.get("milestone"),
        "parent": parent,
        "subIssues": [
            {"number": s, "title": f"t{s}", "state": "OPEN", "issueType": None, "repository": {"nameWithOwner": repo}}
            for s in subs
        ],
        "projects": [{"org": "duckdblabs", "number": 43, "title": "E", "fields": {"Status": "Owned"}}] if board else [],
    }


DATA = {
    R: {
        1: issue(1, "Proj", "Project", body="epics: #2; component #4"),
        2: issue(2, "Epic A", "Epic", body="tasks #3, community PR #99", subs=[5]),
        3: issue(3, "Task named", None),
        4: issue(4, "Comp", "Component", body="part of #1"),
        5: issue(5, "Sub task", None, body="- **Source:** duckdb/duckdb#25967\n\nmirrored"),
        99: issue(99, "unrelated old issue", None, state="CLOSED", board=False),
    },
    AZ: {
        171: issue(171, "Token per file", None, board=False, repo=AZ, labels=["bug"], milestone={"title": "v1.5"}),
    },
}
CALLS = []


def fake(reader, *args):
    CALLS.append((reader, *args))
    if args[0] == "search":
        q = args[1]
        repo = q.split()[0][len("repo:") :]
        if repo == R:
            if "assignee:" in q:
                return [{"number": 1}, {"number": 4}, {"number": 50, "pull_request": {}}]
            return [
                {"number": 1, "title": "x", "updated_at": "2026-11-13"},
                {"number": 77, "title": "mention", "updated_at": "2026-11-12"},
            ]
        return [{"number": 171}]
    if args[0] == "issue-fields":
        return DATA[args[1]][int(args[2])]
    raise AssertionError(args)


def main():
    b.ro = fake
    tmp = Path(tempfile.mkdtemp())
    sf = tmp / "sources.toml"
    sf.write_text(SOURCES)

    # -- sources.toml
    srcs = b.load_sources(sf)
    check("sources: two, in order", [s.name for s in srcs] == ["internal", "azure"])
    check(
        "sources: {user} substituted",
        srcs[0].scope == ["is:open assignee:me"] and srcs[0].inbox == ["is:open involves:me"],
    )
    check(
        "sources: project parsed, mirror per repo",
        srcs[0].project == ("duckdblabs", 43) and srcs[1].mirror == f"refs/heads/remote/{AZ}",
    )
    check("sources: top-level reader is the default", all(x.reader == "gh-benfleis-ro" for x in srcs))
    check("sources: writer kept", [x.writer for x in srcs] == ["laptop:gh", "laptop:gh"])
    sf2 = tmp / "over.toml"
    sf2.write_text(SOURCES.replace('name = "azure"', 'name = "azure"\nreader = "gh-benomatic42-ro"'))
    check(
        "sources: per-source reader overrides",
        [x.reader for x in b.load_sources(sf2)] == ["gh-benfleis-ro", "gh-benomatic42-ro"],
    )
    for bad, why in (
        ('reader = "gh-benomatic42"', "a read-write wrapper as reader"),
        ('writer = "gh-benfleis-ro"', "a read-only guard as writer"),
        ('writer = "gh-benomatic42"', "a bot writer with push = owner"),
        ('push = "anyone"', "unknown push policy"),
        ('visibility = "world"', "unknown visibility"),
        ('repo = "not-a-repo"', "bad repo"),
        ('project = "duckdblabs"', "bad project"),
    ):
        key = bad.split(" =")[0]
        text = "\n".join(bad if line.startswith(key + " =") else line for line in SOURCES.splitlines())
        sf2 = tmp / "bad.toml"
        sf2.write_text(text)
        try:
            b.load_sources(sf2)
            check(f"sources refuse {why}", False)
        except RuntimeError:
            check(f"sources refuse {why}", True)
    sf2.write_text("\n".join(x for x in SOURCES.splitlines() if not x.startswith("writer =")))
    check("sources refuse a source without writer", _raises(lambda: b.load_sources(sf2)))
    sf2.write_text("\n".join(x for x in SOURCES.splitlines() if not x.startswith("reader =")))
    check("sources refuse no reader at all (no default, no override)", _raises(lambda: b.load_sources(sf2)))
    sf2.write_text(SOURCES.replace('name = "azure"', 'name = "internal"'))
    try:
        b.load_sources(sf2)
        check("sources refuse a duplicate name", False)
    except RuntimeError:
        check("sources refuse a duplicate name", True)
    check("ro refuses a non-read-only reader", _raises(lambda: b_ro_real("gh-benomatic42", "whoami")))

    # -- refs and slugs
    refs = b.body_refs(
        "see #12 and duckdb/duckdb-delta#309, [x](https://github.com/duckdb/unity_catalog/pull/159), "
        "<https://github.com/duckdblabs/duckdb-internal/issues/10120>, [#5](https://github.com/a/b/issues/5), #12 again",
        R,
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
    check("anchors are not refs", b.body_refs("[x](#section) heading #notanumber", R) == [])
    check("slug", b.slug("Delta & Unity Catalog") == "delta-unity-catalog")
    check(
        "mirror-of from the bot's Source line",
        b.mirror_of("- **Source:** duckdb/duckdb#25967\n") == ("duckdb/duckdb", 25967),
    )
    check("no Source line, no mirror-of", b.mirror_of("Source: elsewhere") is None)

    # -- scope
    internal, azure = srcs
    issues, _why, inbox, dropped = b.pull(internal, 100)
    check("scope: assigned + body refs + sub-issues, PRs skipped", sorted(issues) == [1, 2, 3, 4, 5])
    check("off-project bare ref dropped", dropped == {99: "named in #2"})
    check("inbox excludes the cards", [i["number"] for i in inbox] == [77])
    check(
        "ownership issue named in a body is not a child",
        [c["number"] for c in b.children_of(internal, issues[1], issues)] == [2],
    )
    check("component naming its project: no child", b.children_of(internal, issues[4], issues) == [])
    check(
        "epic children: sub-issue + named task",
        sorted(c["number"] for c in b.children_of(internal, issues[2], issues)) == [3, 5],
    )
    az_issues, *_ = b.pull(azure, 100)
    check("no follow for a source without follow", sorted(az_issues) == [171])
    check("every read went to the source's reader", all(c[0] == "gh-benfleis-ro" for c in CALLS))

    # -- dry run: layout and cards
    out = tmp / "cards"
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = b.main(["pull", "--dry-run", "--out", str(out), "--sources", str(sf)])
    text = buf.getvalue()
    cards = sorted(str(c.relative_to(out)) for c in out.rglob("*.md"))
    check(
        "dry-run: exit 0, 6 cards in per-repo dirs",
        code == 0
        and len(cards) == 6
        and sum(c.startswith(f"board/{R}/issue-") for c in cards) == 5
        and f"board/{AZ}/issue-171--token-per-file.md" in cards,
    )
    check(
        "tree per source",
        "## internal:" in text
        and "## azure:" in text
        and "- #1 Project: Proj" in text
        and "  - #2 Epic: Epic A" in text,
    )
    check("dropped refs reported", "#99 named in #2" in text)
    card = (out / f"board/{R}/issue-2--epic-a.md").read_text()
    check(
        "card header: fields in order, optional omitted",
        "Status: Owned\nSubdomain: -\nAssignees: me" in card and "Customer" not in card,
    )
    check(
        "card children as github refs",
        f"github:{R}#5 (task, sub-issue)" in card and f"github:{R}#3 (task, named in body)" in card,
    )
    check("card keeps the remote body", "tasks #3, community PR #99" in card)
    m = (out / f"board/{R}/issue-5--sub-task.md").read_text()
    check("mirrored issue gets Mirror-of", "Mirror-of: github:duckdb/duckdb#25967" in m)
    az = (out / f"board/{AZ}/issue-171--token-per-file.md").read_text()
    check(
        "public card: milestone and labels from the issue", "Milestone: v1.5\nLabels: bug" in az and "Status" not in az
    )
    buf = io.StringIO()
    with redirect_stdout(buf):
        b.main(["pull", "--dry-run", "--out", str(tmp / "c2"), "--sources", str(sf), "--source", "azure"])
    check("--source picks one", "## azure:" in buf.getvalue() and "## internal:" not in buf.getvalue())
    with redirect_stderr(io.StringIO()) as err:
        code = b.main(["pull", "--dry-run", "--out", str(tmp / "c3"), "--sources", str(sf), "--source", "nope"])
    check("--source unknown: exit 1", code == 1 and "unknown source" in err.getvalue())

    # -- real pull into a throwaway task-notes repo
    base = tmp / "git"
    repo = base / "tasks"
    repo.mkdir(parents=True)

    def sh(*a, cwd=repo):
        return subprocess.run(["git", "-C", str(cwd), *a], capture_output=True, text=True, check=True).stdout

    os.environ.update(
        {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    )
    sh("init", "-q", "-b", "main")
    sh("commit", "-q", "--allow-empty", "-m", "init")
    main0 = sh("rev-parse", "main").strip()
    b.TASKS, b.WORKTREE = repo, base / "workboard"
    wt = b.WORKTREE

    def pull(*extra):
        o, e = io.StringIO(), io.StringIO()
        with redirect_stdout(o), redirect_stderr(e):
            c = b.main(["pull", "--sources", str(sf), *extra])
        return c, o.getvalue(), e.getvalue()

    code, o, e = pull()
    check("pull: exit 0", code == 0)
    check("pull: main untouched", sh("rev-parse", "main").strip() == main0 and sh("status", "--porcelain") == "")
    check("pull: worktree on branch workboard", sh("rev-parse", "--abbrev-ref", "HEAD", cwd=wt).strip() == "workboard")
    for src in srcs:
        mirror = sorted(sh("ls-tree", "-r", "--name-only", f"remote/{src.repo}").split())
        check(
            f"pull: mirror remote/{src.repo} holds only its repo's cards",
            mirror and all(p.startswith(f"board/{src.repo}/") for p in mirror),
        )
    inbox_json = sh("show", f"remote/{R}:board/{R}/inbox.json")
    check("pull: the mirror records the inbox hits", '"number": 77' in inbox_json and '"updated_at"' in inbox_json)
    check("pull: workboard holds both sources", len(sh("ls-files", "board/*.md", cwd=wt).split()) == 6)
    check(
        "pull: one merge per source, with the trailer",
        sh("log", "--merges", "--format=%s", cwd=wt).count("merge the pull of") == 2
        and "Agent: WORKBOARD" in sh("log", "-1", "--format=%B", cwd=wt),
    )

    sh("switch", "-q", "-c", "proposal-x", cwd=wt)
    DATA[R][3]["body"] = "changed while on a proposal branch"
    code, o, e = pull("--source", "internal")
    check("pull refuses a worktree on another branch", code == 1 and "not workboard" in e)
    sh("switch", "-q", "workboard", cwd=wt)
    DATA[R][3]["body"] = ""
    code, o, e = pull()
    check(
        "second pull, nothing changed",
        code == 0 and o.count("no change") == 2 and sh("rev-list", "--count", f"remote/{R}").strip() == "1",
    )

    # a local edit to one card, a remote edit to another: both kept; a title change keeps the slug
    p2 = wt / f"board/{R}/issue-2--epic-a.md"
    p2.write_text(p2.read_text().replace("(local; written by the owner or the agents)", "Local tl;dr."))
    sh("commit", "-qam", "local tl;dr", cwd=wt)
    DATA[R][5]["body"] = "remote edit"
    DATA[R][5]["title"] = "Sub task renamed"
    code, o, e = pull("--source", "internal")
    p5 = wt / f"board/{R}/issue-5--sub-task.md"
    check(
        "remote edit merged, local edit kept, slug kept after a rename",
        code == 0
        and "remote edit" in p5.read_text()
        and "Local tl;dr." in p2.read_text()
        and "# Sub task renamed" in p5.read_text(),
    )

    # both sides change the same lines: merge aborted, reported, workboard unchanged; stays pending
    p5.write_text(p5.read_text().replace("remote edit", "local edit"))
    sh("commit", "-qam", "local body edit", cwd=wt)
    head = sh("rev-parse", "HEAD", cwd=wt)
    DATA[R][5]["body"] = "another remote edit"
    code, o, e = pull("--source", "internal")
    check(
        "conflict: exit 3, file named, workboard unchanged and clean",
        code == 3
        and "issue-5--sub-task.md" in e
        and sh("rev-parse", "HEAD", cwd=wt) == head
        and sh("status", "--porcelain", cwd=wt) == "",
    )
    code, o, e = pull("--source", "internal")
    check("the unmerged pull stays pending", code == 3 and "no change" in o)
    code, o, e = pull("--source", "azure")
    check("another source still pulls while one conflicts", code == 0)

    DATA[AZ].clear()
    sf3 = tmp / "empty.toml"
    sf3.write_text(SOURCES.replace(f'repo = "{AZ}"', 'repo = "duckdb/empty-repo"'))
    o = io.StringIO()
    with redirect_stdout(o), redirect_stderr(io.StringIO()):
        b.ro = lambda reader, *a: [] if a[0] == "search" else fake(reader, *a)
        code = b.main(["pull", "--sources", str(sf3), "--source", "azure"])
    check(
        "empty source: no mirror branch, no merge",
        code == 0
        and "nothing in scope" in o.getvalue()
        and subprocess.run(
            ["git", "-C", str(repo), "show-ref", "--verify", "--quiet", "refs/heads/remote/duckdb/empty-repo"],
            check=False,
        ).returncode
        != 0,
    )

    print(f"{COUNT[0]} checks, {len(FAILS)} failed" if FAILS else f"{COUNT[0]} checks, all ok")
    return 1 if FAILS else 0


def _raises(fn):
    try:
        fn()
    except RuntimeError:
        return True
    return False


b_ro_real = b.ro


if __name__ == "__main__":
    sys.exit(main())
