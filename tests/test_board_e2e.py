#!/usr/bin/env -S python3 -I
"""Offline end-to-end test of the upward flow: board pull -> local edits on workboard ->
board plan -> sync-state (with a fake gh that changes a fake GitHub) -> board pull --landed ->
a second plan is empty. Also sync-state's allowlist. Run: python3 tests/test_board_e2e.py"""

import builtins
import copy
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin"


def load(name, file):
    loader = importlib.machinery.SourceFileLoader(name, str(BIN / file))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


b = load("board", "board")
ss = load("sync_state", "push-board")
_conf = Path(tempfile.mkdtemp()) / "sync-state.toml"
_conf.write_text(
    'repos = ["example-org/tracker"]\n\n[project]\nnumber = 7\nowner = "example-org"\ntitle = "Workboard"\n'
)
os.environ["SYNC_STATE_CONF"] = str(_conf)
ss.CONF = _conf
ss.REPOS, ss.PROJECT = ss.read_conf()
FAILS, COUNT = [], [0]
R = "example-org/tracker"
PID = "PVT_example"


def check(name, cond):
    COUNT[0] += 1
    if not cond:
        print("FAIL " + name)
        FAILS.append(name)


SOURCES = f"""
user = "me"
reader = "gh-benfleis-ro"

[[source]]
name = "internal"
repo = "{R}"
project = "example-org/7"
writer = "laptop:gh"
visibility = "org"
push = "owner"
scope = ["is:open assignee:{{user}}"]
follow = true
fields = ["Status", "Subdomain", "Customer?", "Milestone?", "Priority?"]
"""

# ---- a fake GitHub ------------------------------------------------------------------------------
GH = {}


def mk(n, title, typ=None, body="", fields=None, assignees=("me",), parent=None, state="OPEN"):
    GH[n] = {
        "number": n,
        "title": title,
        "state": state,
        "body": body,
        "updatedAt": "2026-11-13T00:00:00Z",
        "issueType": {"name": typ} if typ else None,
        "assignees": list(assignees),
        "labels": [],
        "milestone": None,
        "parent": {"number": parent, "title": "", "state": "OPEN", "repository": {"nameWithOwner": R}}
        if parent
        else None,
        "subs": [],
        "projects": [{"org": "example-org", "number": 7, "title": "Workboard", "fields": dict(fields or {})}],
    }
    if parent:
        GH[parent]["subs"].append(n)


mk(10, "Epic Q3", "Epic", body="tasks: #20", fields={"Status": "Long-running", "Subdomain": "CustomerA"})
mk(20, "Types generic", None, body="old text", fields={"Status": "In Progress"})
mk(
    21,
    "Interval",
    None,
    body="intervals\n\n## Notable Outstanding Issues\n\n- one\n- two",
    fields={"Status": "In Progress"},
    parent=20,
)


def issue_view(n):
    i = copy.deepcopy(GH[n])
    i["subIssues"] = [
        {
            "number": s,
            "title": GH[s]["title"],
            "state": GH[s]["state"],
            "updatedAt": "t",
            "issueType": GH[s]["issueType"],
            "repository": {"nameWithOwner": R},
            "assignees": [],
        }
        for s in i.pop("subs")
    ]
    return i


def fake_ro(reader, *args):
    if args[0] == "search":
        return [{"number": n} for n, i in GH.items() if i["state"] == "OPEN" and "me" in i["assignees"]]
    if args[0] == "issue-fields":
        return issue_view(int(args[2]))
    if args[0] == "project-fields":
        opts = lambda *xs: [{"id": x, "name": x} for x in xs]
        return {
            "id": PID,
            "title": "Workboard",
            "fields": {
                "nodes": [
                    {"name": "Status", "options": opts("Backlog", "TODO", "In Progress", "Long-running", "Done")},
                    {"name": "Subdomain", "options": opts("CustomerA", "Azure")},
                    {"name": "Customer", "options": opts("CustomerA")},
                    {"name": "Priority", "options": []},
                ]
            },
        }
    raise AssertionError(args)


GH_CALLS = []


def fake_gh(argv, stdin=None):
    """Enough of gh for the plan's commands; changes GH."""
    GH_CALLS.append(argv)
    num = lambda t: int(re.search(r"(\d+)$", t).group(1))
    flag = lambda f: [argv[i + 1] for i, a in enumerate(argv) if a == f]
    if argv[:2] == ["issue", "view"]:
        return GH[int(argv[2])]["body"]
    if argv[:2] == ["issue", "create"]:
        n = max(GH) + 1
        typ = (flag("--type") or [None])[0]
        mk(
            n,
            flag("--title")[0],
            typ,
            body=stdin,
            assignees=flag("--assignee"),
            parent=num(flag("--parent")[0]) if flag("--parent") else None,
        )
        GH[n]["projects"] = (
            [{"org": "example-org", "number": 7, "title": "Workboard", "fields": {}}]
            if flag("--project") == ["Workboard"]
            else []
        )
        GH[n]["milestone"] = {"title": flag("--milestone")[0]} if flag("--milestone") else None
        return f"https://github.com/{R}/issues/{n}"
    if argv[:2] == ["issue", "edit"]:
        i = GH[num(argv[2])]
        if flag("--type"):
            i["issueType"] = {"name": flag("--type")[0]}
        if flag("--title"):
            i["title"] = flag("--title")[0]
        i["assignees"] += flag("--add-assignee")
        if flag("--body-file"):
            i["body"] = stdin
        for p in flag("--parent"):
            i["parent"] = {"number": num(p), "title": "", "state": "OPEN", "repository": {"nameWithOwner": R}}
            GH[num(p)]["subs"].append(i["number"])
        for s in flag("--add-sub-issue"):
            GH[int(s)]["parent"] = {
                "number": i["number"],
                "title": "",
                "state": "OPEN",
                "repository": {"nameWithOwner": R},
            }
            i["subs"].append(int(s))
        return ""
    if argv[:2] == ["issue", "close"]:
        GH[num(argv[2])]["state"] = "CLOSED"
        GH[num(argv[2])]["projects"][0]["fields"]["Status"] = "Done"
        return ""
    if argv[:2] == ["project", "item-add"]:
        i = GH[num(flag("--url")[0])]
        i["projects"] = i["projects"] or [{"org": "example-org", "number": 7, "title": "Workboard", "fields": {}}]
        return ""
    if argv[:2] == ["project", "item-edit"]:
        if not argv[2].isdigit() or "--project-id" in argv:  # what gh 2.102 says about by-name edits
            raise SystemExit("gh failed (1): provide the project number as an argument when using `--url`, `--field`")
        GH[num(flag("--url")[0])]["projects"][0]["fields"][flag("--field")[0]] = flag("--value")[0]
        return ""
    raise AssertionError(argv)


FAIL_ONCE = {}  # what -> error text, for one call


def fake_run_gh(argv, stdin=None):
    """gh as a process: (code, stdout, stderr), with the failures GitHub showed."""
    if argv[:2] == ["issue", "create"] and FAIL_ONCE.pop("create-partial", None):
        url = fake_gh(argv, stdin)
        n = int(url.rsplit("/", 1)[1])
        if GH[n]["parent"]:
            GH[GH[n]["parent"]["number"]]["subs"].remove(n)
        GH[n]["parent"], GH[n]["issueType"] = None, None  # gh stopped half way (#12016)
        return 1, "", "GraphQL: Content already exists in this project (add_000)"
    if argv[:2] == ["issue", "list"]:
        return (
            0,
            json.dumps([{"url": f"https://github.com/{R}/issues/{n}", "body": i["body"]} for n, i in GH.items()]),
            "",
        )
    if argv[:2] == ["project", "item-add"] and FAIL_ONCE.pop("already", None):
        fake_gh(argv, stdin)
        return 1, "", "GraphQL: Content already exists in this project (add_000)"
    try:
        return 0, fake_gh(argv, stdin) + "\n", ""
    except SystemExit as e:
        return 1, "", str(e)


def run_main(mod, argv):
    o, e = io.StringIO(), io.StringIO()
    old = sys.argv
    sys.argv = argv
    try:
        with redirect_stdout(o), redirect_stderr(e):
            code = mod.main()
    except SystemExit as x:
        code = x.code
    finally:
        sys.argv = old
    return code, o.getvalue(), e.getvalue()


def main():
    tmp = Path(tempfile.mkdtemp())
    os.environ["SYNC_STATE_DIR"] = str(Path(tempfile.mkdtemp()) / "sync-state")
    os.environ.update(
        {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    )
    repo = tmp / "tasks"
    repo.mkdir()
    sh = lambda *a, cwd=repo: (
        subprocess.run(["git", "-C", str(cwd), *a], capture_output=True, text=True, check=True).stdout
    )
    sh("init", "-q", "-b", "main")
    sh("commit", "-q", "--allow-empty", "-m", "init")
    b.TASKS, b.WORKTREE = repo, tmp / "workboard"
    wt = b.WORKTREE
    b.ro = fake_ro
    ss.run_gh = fake_run_gh
    sf = tmp / "sources.toml"
    sf.write_text(SOURCES)

    def board(*argv):
        o, e = io.StringIO(), io.StringIO()
        with redirect_stdout(o), redirect_stderr(e):
            c = b.main(list(argv))
        return c, o.getvalue(), e.getvalue()

    # 1. first pull
    code, o, _e = board("pull", "--sources", str(sf))
    check("pull 1: ok, 3 cards", code == 0 and len(sh("ls-files", "board", cwd=wt).split()) == 3)
    c20 = wt / f"board/{R}/issue-20--types-generic.md"

    # 2. the owner's change on workboard: #20 becomes an epic, two new local cards under it
    t = c20.read_text()
    t = t.replace("# Types generic", "# Types, per type")
    t = t.replace("Type: task", "Type: epic").replace("Status: In Progress", "Status: Long-running")
    t = t.replace("Subdomain: -", "Subdomain: CustomerA")
    t = t.replace("(local; written by the owner or the agents)", "Split per type.")
    t = t.replace(
        f"- [ ] github:{R}#21 (task, sub-issue) Interval",
        f"- [ ] github:{R}#21 (task, sub-issue) Interval\n- [x] local:done-one (task, sub-issue, new) Done one",
    )
    c20.write_text(t)
    (wt / "board/local").mkdir()
    (wt / "board/local/done-one.md").write_text(
        f"# Done one\n\nType: task\nBoard: new github:{R}\nStatus: Done\nSubdomain: CustomerA\nAssignees: me\n"
        f"Parent: github:{R}#20\n\n## tl;dr\n\nIt is done.\n"
    )
    (wt / "board/local/later.md").write_text(
        f"# Later\n\nType: task\nBoard: new github:{R}\nStatus: Backlog\nPriority: 3 - Goal\nSubdomain: CustomerA\n"
        f"Parent: github:{R}#20\n\n## tl;dr\n\nNot now.\n"
    )
    (wt / "board/local/grandchild.md").write_text(
        f"# Grandchild\n\nType: task\nBoard: new github:{R}\nStatus: Backlog\nMilestone: v2.0.1\n"
        f"Parent: local:done-one\n\n## tl;dr\n\nUnder done-one.\n"
    )
    (wt / "board/local/orphan.md").write_text(
        f"# Orphan\n\nType: task\nBoard: new github:{R}\nStatus: Backlog\nParent: local:nowhere\n\n## tl;dr\n\nx\n"
    )
    (wt / "board/local/waiting.md").write_text(
        f"# Waiting\n\nType: task\nBoard: held github:{R} (wave 2)\nStatus: TODO\nParent: local:done-one\n\n"
        "## tl;dr\n\nLater.\n"
    )
    c21 = next(wt.glob(f"board/{R}/issue-21--*.md"))
    c21.write_text(c21.read_text().replace("(local; written by the owner or the agents)", "Interval status."))
    (wt / "board/local/prop.md").write_text(
        f"# Proposal X\n\nType: proposal\nBoard: new github:{R}\nStatus: In Progress\nAssignees: me\n\n"
        "## tl;dr\n\nShort.\n\n## Body\n\n### Goals\n\nThe whole PRD text.\n"
    )
    sh("add", "board", cwd=wt)
    sh("commit", "-qm", "split", cwd=wt)

    # 3. plan (refused while a card is uncommitted: it refers to committed cards)
    c20.write_text(c20.read_text() + "\n")
    code, o, e = board("plan", "--sources", str(sf))
    check("plan refuses uncommitted cards", code == 1 and "commit the card changes first" in e)
    sh("checkout", "--", str(c20.relative_to(wt)), cwd=wt)
    code, o, _e = board("plan", "--sources", str(sf))
    plan_path = wt / "board/outbox/plan.json"
    plan = json.loads(plan_path.read_text())
    whys = [op["why"] for op in plan["ops"]]
    check("plan: creates the four plannable local cards", sum(w.startswith("create local/") for w in whys) == 4)
    check(
        "plan: #20 type, Status, Subdomain, body",
        any("#20: type" in w for w in whys)
        and any("#20: Status In Progress -> Long-running" in w for w in whys)
        and any("#20: Subdomain" in w for w in whys)
        and any("#20: body" in w for w in whys),
    )
    check("plan: a title change is planned", any(w == "#20: title -> Types, per type" for w in whys))
    check(
        "plan: Done = close, after the fields",
        whys.index("local/done-one: Done = closed (the board moves it)")
        > whys.index("local/done-one: Subdomain - -> CustomerA"),
    )
    check("plan: Priority by hand", any("Priority" in m for m in plan["manual"]))
    gc_op = next(op for op in plan["ops"] if op.get("capture") == "local/grandchild")
    gi = plan["ops"].index(gc_op)
    check(
        "plan: Milestone at create; no --project at create, item-add right after",
        "--milestone" in gc_op["gh"]
        and "--project" not in gc_op["gh"]
        and plan["ops"][gi + 1]["gh"][:2] == ["project", "item-add"]
        and not any("Milestone" in m for m in plan["manual"]),
    )
    check("plan: one step per card", len({op["step"] for op in plan["ops"]}) == 6)
    e21 = next(op for op in plan["ops"] if op.get("expect", {}).get("number") == 21)
    full = "intervals\n\n## Notable Outstanding Issues\n\n- one\n- two"
    check("plan: a body with ## headings is guarded whole", e21["expect"]["body_sha256"] == b.body_sha(full))
    prop = next(op for op in plan["ops"] if op.get("capture") == "local/prop")
    check("plan: a card with ## Body posts it whole", prop["body"].get("long") is True)
    creates = [op["capture"] for op in plan["ops"] if op.get("capture")]
    gc = next(op for op in plan["ops"] if op.get("capture") == "local/grandchild")
    check(
        "plan: a local parent is created first, the child gets --parent {local/...}",
        creates.index("local/done-one") < creates.index("local/grandchild")
        and gc["gh"][gc["gh"].index("--parent") + 1] == "{local/done-one}",
    )
    check(
        "plan: a card whose local parent is not in the plan is held, with a note",
        "local/orphan" not in creates and any("local/orphan: held" in n for n in plan["notes"]),
    )
    check(
        "plan: a held card is not created, with a note",
        "local/waiting" not in creates and any("local/waiting: held (wave 2)" in n for n in plan["notes"]),
    )
    check("plan: touches lists the cards", len(plan["touches"]) == 6)
    check(
        "plan: no content, bodies by card blob",
        "Split per type." not in plan_path.read_text()
        and all(
            op["body"]["blob"] == sh("rev-parse", f"HEAD:{op['body']['card']}", cwd=wt).strip()
            for op in plan["ops"]
            if "body" in op
        ),
    )
    sh("add", "board", cwd=wt)
    sh("commit", "-qm", "plan", cwd=wt)

    code, o, _e = board("pull", "--sources", str(sf), "--landed")
    check(
        "pull --landed before the run: refused, plan stays", code == 1 and "has not landed" in _e and plan_path.exists()
    )
    # 4. sync-state, on "the laptop": its own copy of the plan (progress file next to it)
    laptop_plan = tmp / "laptop" / "plan.json"
    laptop_plan.parent.mkdir()
    laptop_plan.write_text(plan_path.read_text())
    code, o, _e = run_main(ss, ["sync-state", "--repo", str(repo), str(laptop_plan)])
    check("sync-state dry: passes the allowlist, runs nothing", code == 0 and "all commands pass" in o and not GH_CALLS)
    empty = tmp / "empty.git"
    sh("init", "-q", "--bare", str(empty))
    code, o, _e = run_main(ss, ["sync-state", "--repo", str(empty), str(laptop_plan)])
    check("sync-state refuses when the card blobs are not in the local repo", code == 1 and "fetch workboard" in o)
    builtins_input = builtins.input
    prompts = []
    builtins.input = lambda prompt="": prompts.append(prompt) or "y"
    FAIL_ONCE.update({"create-partial": True, "already": True})  # what #12016 did, and the Epic auto-add
    try:
        code, o, _e = run_main(ss, ["sync-state", "--run", "--repo", str(repo), str(laptop_plan)])
        made = [n for n in GH if n > 21]
        check(
            "a create that fails half way: issue recorded as done, stop with a repair hint",
            code != 0
            and len(made) == 1
            and "recorded as done" in str(code)
            and "gh issue edit" in str(code)
            and f"/issues/{made[0]}"
            in (Path(os.environ["SYNC_STATE_DIR"]) / f"{plan['workboard'][:12]}.done").read_text(),
        )
        msg = str(code)  # the SystemExit text
        hint = next(line.strip() for line in msg.splitlines() if line.strip().startswith("gh issue edit"))
        fake_gh(hint.split()[1:])  # the owner runs the hint
        check("repair hint sets the parent the create lost", GH[made[0]]["parent"]["number"] == 20)
        code, o, _e = run_main(ss, ["sync-state", "--run", "--repo", str(repo), str(laptop_plan)])
    finally:
        builtins.input = builtins_input
    check(
        "re-run: no second issue; item-add 'already exists' counts as done",
        code == 0 and len([n for n in GH if n > 21]) == 4 and not FAIL_ONCE,
    )
    check("sync-state asks once per step", len(prompts) == 7 and all("step" in p for p in prompts))
    nops = len(plan["ops"])
    check(
        "sync-state run: the rest ran, the one recorded by the failed run skipped",
        code == 0 and f"{nops - 1} run, 1 skipped (already run)" in o,
    )
    # the stale plan, as the owner met it on 11-30: every operation already ran
    code, o, _e = run_main(ss, ["sync-state", "--repo", str(repo), str(laptop_plan)])
    lines = o.splitlines()
    check(
        "dry run of a plan that already ran: header says 0 to do, with the date",
        re.search(
            rf"^plan \w+ \(made [^)]+\): {nops} operations, {nops} already run on \d{{4}}-\d\d-\d\d, 0 to do$", lines[0]
        ),
    )
    check(
        "dry run: each operation marked 'already run <time>', not 'done'",
        sum("already run 20" in x for x in lines) == nops and not any(re.match(r"^\s*\d+\. done ", x) for x in lines),
    )
    check(
        "dry run: one line says nothing is new, and where the checkout is",
        "Nothing new: all" in o and "Is tasks pulled? Your checkout" in o and lines[-1].startswith("✅ 0 to do"),
    )
    code, o, _e = run_main(ss, ["sync-state", "--run", "--repo", str(repo), str(laptop_plan)])
    check(
        "--run of a plan that already ran: 0 run, nothing asked",
        code == 0 and "0 to do" in o and "run this step" not in o,
    )
    # a progress file from before the times were kept: the file's time stands in
    sd = Path(os.environ["SYNC_STATE_DIR"])
    pf = next(sd.glob("*.done"))
    st = json.loads(pf.read_text())
    st.pop("at", None)
    pf.write_text(json.dumps(st))
    code, o, _e = run_main(ss, ["sync-state", "--repo", str(repo), str(laptop_plan)])
    check("an old progress file: still says already run, with the file's date", f"{nops} already run on 20" in o)
    check(
        "GitHub: #20 is an epic, Long-running, body has the section",
        GH[20]["issueType"] == {"name": "Epic"}
        and GH[20]["projects"][0]["fields"]["Status"] == "Long-running"
        and "<!-- atc:card -->" in GH[20]["body"]
        and "old text" in GH[20]["body"],
    )
    new = [n for n in GH if n > 21]
    check(
        "GitHub: four new issues, two under #20, one under done-one, one closed",
        len(new) == 4
        and sorted((GH[n]["parent"] or {}).get("number", 0) for n in new) == sorted([0, 20, 20, min(new)])
        and sorted(GH[n]["state"] for n in new) == ["CLOSED", "OPEN", "OPEN", "OPEN"],
    )
    code, o, _e = run_main(ss, ["sync-state", "--run", "--repo", str(repo), str(laptop_plan)])
    check(
        "sync-state rerun: nothing repeated",
        code == 0 and len([c for c in GH_CALLS if c[:2] == ["issue", "create"]]) == 4,
    )
    # a plan made again (new identity) before the box pulled: the create finds its issue by the marker
    redo = tmp / "laptop" / "redo.json"
    rp = json.loads(laptop_plan.read_text())
    rp["workboard"] = "f" * 40
    redo.write_text(json.dumps(rp))
    builtins.input = lambda prompt="": "a"
    try:
        n_before = len(GH)
        code, o, _e = run_main(ss, ["sync-state", "--run", "--repo", str(repo), str(redo)])
    finally:
        builtins.input = builtins_input
    check(
        "a re-made plan does not create the issues again (found by marker)",
        len(GH) == n_before and "already exists" in o,
    )

    # the closed one is not assigned-open any more; give the open one an assignee so it is in scope
    # through #20's sub-issues either way (follow from the epic)
    # 5. pull --landed
    code, o, _e = board("pull", "--sources", str(sf), "--landed")
    check("pull --landed: ok", code == 0)
    check(
        "## body splice: headings kept, summary on top",
        "## Notable Outstanding Issues" in GH[21]["body"]
        and "- two" in GH[21]["body"]
        and "Interval status." in GH[21]["body"],
    )
    pn = next(n for n, i in GH.items() if "atc:card local/prop" in (i["body"] or ""))
    check(
        "long body posted whole, summary in its section",
        "The whole PRD text." in GH[pn]["body"] and b.card_tldr(GH[pn]["body"]) == "Short.",
    )
    pc = next(wt.glob(f"board/{R}/issue-{pn}--*.md")).read_text()
    check(
        "landed proposal card: tl;dr is the summary, the PRD in the board body",
        "## tl;dr\n\nShort.\n" in pc and "The whole PRD text." in pc.split("## Board body", 1)[1],
    )
    files = sh("ls-files", "board", cwd=wt).split()
    left = sorted(p.name for p in (wt / "board/local").glob("*.md")) if (wt / "board/local").exists() else []
    check("only the unplanned local cards stay", left == ["orphan.md", "waiting.md"])
    w = (wt / "board/local/waiting.md").read_text()
    check(
        "held card's local Parent rewritten to the landed issue, still held",
        re.search(rf"^Parent: github:{re.escape(R)}#\d+$", w, re.MULTILINE) and "Board: held" in w,
    )
    gcard = next(wt.glob(f"board/{R}/issue-*--grandchild.md")).read_text()
    check("grandchild landed under done-one", re.search(rf"^Parent: github:{re.escape(R)}#\d+$", gcard, re.MULTILINE))
    check(
        "landed local cards gone, issue cards there",
        sum(f.startswith("board/local/") for f in files) == 2
        and sum(f.startswith(f"board/{R}/issue-") for f in files) == 7,
    )
    t20 = c20.read_text()
    check(
        "#20 card: refs to the new issues, no local: left",
        "local:" not in t20
        and all(f"github:{R}#{n}" in t20 for n in new if (GH[n]["parent"] or {}).get("number") == 20),
    )
    later = next(wt.glob(f"board/{R}/issue-*--later.md")).read_text()
    check("new card carries its tl;dr from the issue body", "## tl;dr\n\nNot now." in later)
    check(
        "progress kept outside the checkout",
        not list(laptop_plan.parent.glob("*.done")) and list(Path(os.environ["SYNC_STATE_DIR"]).glob("*.done")),
    )
    check("plan moved to landed-*.json", not plan_path.exists() and list((wt / "board/outbox").glob("landed-*.json")))
    check("workboard clean", sh("status", "--porcelain", cwd=wt) == "")

    # 6. nothing left to push
    _code, _o, _e = board("plan", "--sources", str(sf))
    check("second plan: nothing to post, no plan.json written", not plan_path.exists() and "nothing to post" in _o)
    if plan_path.exists():
        print("   left:", [op["why"] for op in json.loads(plan_path.read_text())["ops"]])

    # 7. board update: the card-update skill's one call (retire, pull, plan, push)
    pushr = tmp / "remote.git"
    sh("init", "-q", "--bare", str(pushr))
    b.PUSH_REMOTE = str(pushr)
    (repo / "atc").mkdir(exist_ok=True)
    (repo / "atc" / "TODO.md").write_text("# atc TODO\n\n---\n")
    sh("add", "atc/TODO.md")
    sh("commit", "-qm", "atc topic")
    c21 = next(wt.glob(f"board/{R}/issue-21--*.md"))
    c21.write_text(c21.read_text().rstrip("\n") + "\n\n## TODO (@owner)\n\n- one more thing\n")
    code, o, _e = board(
        "update", str(c21.relative_to(wt)), "-m", "#21: a TODO section in the body", "--sources", str(sf)
    )
    plan = json.loads(plan_path.read_text()) if plan_path.exists() else {"ops": []}
    full = [op for op in plan["ops"] if op.get("body", {}).get("mode") == "full"]
    check(
        "update: card committed, a plan rebuilt with a full-body edit, pushed (ls-remote matches)",
        code == 0
        and "plan " in o
        and len(full) == 1
        and "ls-remote matches" in o
        and sh("rev-parse", "workboard").strip() == sh("ls-remote", str(pushr), "refs/heads/workboard").split()[0],
    )
    p1 = plan["workboard"]
    # a second update retires the first plan
    c20.write_text(c20.read_text().replace("## tl;dr\n\n", "## tl;dr\n\nNow with more.\n", 1))
    code, o, _e = board("update", str(c20.relative_to(wt)), "-m", "#20: tl;dr", "--sources", str(sf))
    check(
        "a second update: the first plan is superseded (kept), a new plan made",
        (wt / f"board/outbox/superseded/{p1[:7]}.json").exists()
        and "superseded" in o
        and json.loads(plan_path.read_text())["workboard"] != p1,
    )
    # run the full-body plan on the laptop: GitHub's body becomes the card's Board body
    laptop_plan.write_text(plan_path.read_text())
    builtins.input = lambda prompt="": "a"
    try:
        code, o, _e = run_main(ss, ["sync-state", "--run", "--repo", str(repo), str(laptop_plan)])
    finally:
        builtins.input = builtins_input
    check(
        "full body: the issue body is now the card's Board body (TODO section in, tl;dr spliced)",
        code == 0
        and "## TODO (@owner)" in GH[21]["body"]
        and "- one more thing" in GH[21]["body"]
        and "## Notable Outstanding Issues" in GH[21]["body"],
    )
    # a collision: GitHub and the card change the same line; the update lands, the plan does not
    board("pull", "--sources", str(sf))
    GH[20]["title"] = "Remote title"
    c20.write_text(c20.read_text().replace(c20.read_text().splitlines()[0], "# Local title", 1))
    head = sh("rev-parse", "workboard").strip()
    code, o, _e = board("update", str(c20.relative_to(wt)), "-m", "#20: title", "--sources", str(sf))
    todo = (repo / "atc" / "TODO.md").read_text()
    check(
        "collision: the card edit is committed, no plan, a question for the owner, exit 0",
        code == 0
        and "collision" in o
        and not plan_path.exists()
        and sh("rev-parse", "workboard").strip() != head
        and "# Local title" in c20.read_text()
        and "met a collision" in todo
        and "Kind: question" in todo,
    )
    check(
        "the old name sync-state still runs push-board",
        (BIN / "sync-state").is_symlink() and os.readlink(BIN / "sync-state") == "push-board",
    )

    # ---- sync-state allowlist ---------------------------------------------------------------
    blob = "a" * 40

    def refused(argv, body=None, captured=frozenset(), expect=None):
        op = {"why": "x", "gh": argv}
        if body is not None:
            op["body"] = body
        if expect:
            op["expect"] = expect
        return bool(ss.check(op, set(captured)))

    check("allow: issue edit type", not refused(["issue", "edit", "5", "-R", R, "--type", "Epic"]))
    check(
        "allow: item-edit Status",
        not refused(
            [
                "project",
                "item-edit",
                "7",
                "--owner",
                "example-org",
                "--url",
                f"https://github.com/{R}/issues/5",
                "--field",
                "Status",
                "--value",
                "TODO",
            ]
        ),
    )
    for argv, why in (
        (["api", "repos/x/y/issues/1", "-X", "DELETE"], "gh api"),
        (["issue", "delete", "5", "-R", R], "issue delete"),
        (["issue", "edit", "5", "-R", "other/repo", "--type", "Epic"], "another repo"),
        (["issue", "edit", "5", "--type", "Epic"], "a number without -R"),
        (["issue", "edit", "https://github.com/other/repo/issues/5", "--type", "Epic"], "a URL of another repo"),
        (["issue", "edit", "5", "-R", R, "--remove-sub-issue", "6"], "a flag not on the list"),
        (["issue", "edit", "5", "-R", R, "--body-file", "/etc/passwd"], "a body from a file"),
        (["issue", "create", "-R", R, "--title", "x", "--web"], "--web"),
        (
            [
                "project",
                "item-edit",
                "--project-id",
                PID,
                "--url",
                f"https://github.com/{R}/issues/5",
                "--field",
                "Status",
                "--value",
                "x",
            ],
            "--project-id with names (gh refuses it)",
        ),
        (
            [
                "project",
                "item-edit",
                "7",
                "--url",
                f"https://github.com/{R}/issues/5",
                "--field",
                "Status",
                "--value",
                "x",
            ],
            "no --owner",
        ),
        (
            [
                "project",
                "item-edit",
                "44",
                "--owner",
                "example-org",
                "--url",
                f"https://github.com/{R}/issues/5",
                "--field",
                "Status",
                "--value",
                "x",
            ],
            "another project",
        ),
        (
            [
                "project",
                "item-edit",
                "7",
                "--owner",
                "example-org",
                "--url",
                f"https://github.com/{R}/issues/5",
                "--field",
                "Title",
                "--value",
                "x",
            ],
            "a field not on the list",
        ),
        (
            ["project", "item-add", "44", "--owner", "example-org", "--url", f"https://github.com/{R}/issues/5"],
            "project 44",
        ),
        (["issue", "close", "{local/nope}", "-R", R], "a placeholder nobody created"),
        (["issue", "close", "5", "-R", R, "--reason", "duplicate"], "a close reason off the list"),
    ):
        splice = {"card": "board/x.md", "blob": blob, "mode": "splice"}
        check(f"refuse: {why}", refused(argv, body=splice if "--body-file" in argv else None, expect={"x": 1}))
    edit_body = ["issue", "edit", "5", "-R", R, "--body-file", "-"]
    check(
        "allow: a body splice with a card blob and expect",
        not refused(edit_body, {"card": "board/x.md", "blob": blob, "mode": "splice"}, expect={"x": 1}),
    )
    check(
        "refuse: a body ref without --body-file",
        refused(
            ["issue", "edit", "5", "-R", R, "--type", "Epic"], {"card": "board/x.md", "blob": blob, "mode": "splice"}
        ),
    )
    check("refuse: --body-file without a body ref", refused(edit_body))
    mk_child = ["issue", "create", "-R", R, "--title", "c", "--parent", "{local/p}"]
    check(
        "refuse: --project of another board",
        refused(["issue", "create", "-R", R, "--title", "x", "--project", "DevRel"]),
    )
    check(
        "allow: --project Workboard and --milestone at create",
        not refused(["issue", "create", "-R", R, "--title", "x", "--project", "Workboard", "--milestone", "v2.0.1"]),
    )
    check("allow: --parent of an issue created earlier in the plan", not refused(mk_child, captured={"local/p"}))
    check("refuse: --parent of an issue not created in the plan", refused(mk_child))
    check(
        "refuse: --add-sub-issue with a placeholder",
        refused(["issue", "edit", "5", "-R", R, "--add-sub-issue", "{local/p}"], captured={"local/p"}),
    )
    check("refuse: a splice without expect", refused(edit_body, {"card": "board/x.md", "blob": blob, "mode": "splice"}))
    check(
        "refuse: a body ref that is not a blob id",
        refused(edit_body, {"card": "board/x.md", "blob": "HEAD", "mode": "splice"}, expect={"x": 1}),
    )
    check(
        "refuse: a body ref outside board/",
        refused(edit_body, {"card": "/etc/passwd", "blob": blob, "mode": "splice"}, expect={"x": 1}),
    )
    check(
        "refuse: mode new on an edit",
        refused(edit_body, {"card": "board/x.md", "blob": blob, "mode": "new", "marker": "local/x"}, expect={"x": 1}),
    )
    # the laptop's body assembly reads back as the same tl;dr on the box (round trip)
    card = "# T\n\nType: task\n\n## tl;dr\n\nLine one.\nLine two.\n\n## Children\n\n- x\n"
    check("laptop tl;dr extraction", ss.tldr(card) == "Line one.\nLine two.")
    spliced = f"{ss.START}\n### Summary\n\nLine one.\n{ss.END}\n\nold"
    marker_form = "Old summary.\n\n<!-- atc:card local/x -->"
    op = {"body": {"card": "board/x.md", "blob": "0" * 40, "mode": "splice"}}
    real_run = ss.subprocess.run
    ss.subprocess.run = lambda *a, **k: type("R", (), {"returncode": 0, "stdout": card, "stderr": ""})()
    try:
        new_body = ss.body_for(op, "/nonexistent", marker_form)
    finally:
        ss.subprocess.run = real_run
    check(
        "splice on a marker-form body: one summary, the old one gone, marker kept",
        new_body.count("### Summary") == 1
        and "Old summary." not in new_body
        and new_body.endswith("<!-- atc:card local/x -->")
        and b.card_tldr(new_body) == "Line one.\nLine two.",
    )
    check("box splice agrees on a marker-form body", b.with_section(marker_form, "Line one.\nLine two.") == new_body)
    check(
        "splice reads back on the box",
        b.card_tldr(spliced) == "Line one." and b.with_section("old", "Line one.") == spliced,
    )
    home = tmp / "home"
    (home / "atc").mkdir(parents=True)
    fake_co = tmp / "checkout"  # ~/atc/tasks: the owner's checkout (here: the same objects, the plan as he got it)
    (fake_co / "board" / "outbox").mkdir(parents=True)
    (fake_co / "board" / "outbox" / "plan.json").write_text(laptop_plan.read_text())
    os.symlink(repo / ".git", fake_co / ".git")
    os.symlink(fake_co, home / "atc" / "tasks")
    old_home = os.environ.get("HOME")
    os.environ["HOME"] = str(home)
    try:
        code, o, _e = run_main(ss, ["sync-state"])
    finally:
        os.environ["HOME"] = old_home or ""
    check("defaults: ~/atc/tasks and its board/outbox/plan.json", code == 0 and "operations" in o)
    old_main = ss.main
    ss.main = lambda: (_ for _ in ()).throw(SystemExit("  gh failed (1): boom"))
    o = io.StringIO()
    with redirect_stdout(o):
        code = ss.run_main()
    ss.main = old_main
    check("a stop ends with a ❌ line", code == 1 and o.getvalue().strip().splitlines()[-1].startswith("❌"))
    code, o, _e = run_main(ss, ["sync-state", "--repo", str(repo), str(laptop_plan)])
    check("a clean dry run ends with a ✅ line", o.strip().splitlines()[-1].startswith("✅"))
    os.environ["SYNC_STATE_CONF"] = str(tmp / "no-such.toml")
    code, o, _e = run_main(ss, ["sync-state", "--repo", str(repo), str(laptop_plan)])
    check("no config: refused (the plan cannot name its own repos)", code != 0 and "no config" in str(code))
    bad = tmp / "bad.toml"
    for text, why in (
        ('repos = "x"\n', "repos not a list"),
        ('repos = ["a/b"]\n[project]\nnumber = "43"\nowner = "o"\ntitle = "t"\n', "number not an int"),
        ("repos = [\n", "not TOML"),
    ):
        bad.write_text(text)
        os.environ["SYNC_STATE_CONF"] = str(bad)
        try:
            ss.read_conf()
            check(f"config refused: {why}", False)
        except SystemExit:
            check(f"config refused: {why}", True)
    # the old line file, read once with a hint, when there is no .toml and no $SYNC_STATE_CONF
    del os.environ["SYNC_STATE_CONF"]
    old_conf, old_home = ss.CONF, os.environ.get("HOME")
    ohome = tmp / "ohome"
    (ohome / "atc").mkdir(parents=True)
    (ohome / "atc" / "sync-state.conf").write_text("repo example-org/tracker\nproject 7 example-org Workboard\n")
    ss.CONF, ss.OLD_CONF = ohome / "atc" / "sync-state.toml", ohome / "atc" / "sync-state.conf"
    e = io.StringIO()
    with redirect_stderr(e):
        got = ss.read_conf()
    check(
        "old .conf read as a fallback, with a hint",
        got == ({"example-org/tracker"}, ("7", "example-org", "Workboard")) and "as TOML" in e.getvalue(),
    )
    ss.CONF = old_conf
    os.environ["HOME"] = old_home or ""
    os.environ["SYNC_STATE_CONF"] = str(_conf)
    ss.CONF = _conf
    other = tmp / "other-repo.json"
    other.write_text(
        json.dumps(
            {
                "workboard": "abc",
                "ops": [
                    {
                        "why": "x",
                        "gh": ["issue", "close", "5", "-R", "example-org/public-repo", "--reason", "completed"],
                    }
                ],
            }
        )
    )
    code, o, _e = run_main(ss, ["sync-state", "--repo", str(repo), str(other)])
    check(
        "a repo off the allowlist: refused, with the exact repos line to add",
        code == 1
        and 'repos = ["example-org/public-repo", "example-org/tracker"]' in o
        and o.strip().splitlines()[-1].startswith("❌"),
    )
    bad_plan = tmp / "bad.json"
    bad_plan.write_text(json.dumps({"workboard": "abc", "ops": [{"why": "x", "gh": ["api", "user"]}]}))
    code, o, _e = run_main(ss, ["sync-state", "--run", "--repo", str(repo), str(bad_plan)])
    check("a plan with one bad command runs nothing", code == 1 and "nothing runs" in o)

    print(f"{COUNT[0]} checks, {len(FAILS)} failed" if FAILS else f"{COUNT[0]} checks, all ok")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
