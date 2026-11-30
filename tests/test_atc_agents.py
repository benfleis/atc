#!/usr/bin/env -S python3 -I
"""End-to-end test of `atc agents` against a throwaway task-notes repo and a fake herdr.
Run: python3 tests/test_atc_agents.py"""

import json
import os
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

ATC = Path(__file__).resolve().parent.parent / "bin" / "atc"
# `atc note` dates an entry by the real local day (ATC_NOW fixes only times).
DAY = date.today().isoformat()
FAILS, COUNT = [], [0]


def check(name, cond):
    COUNT[0] += 1
    if not cond:
        print("FAIL " + name)
        FAILS.append(name)


def main():
    tmp = Path(tempfile.mkdtemp())
    repo, state = tmp / "tasks", tmp / "state"
    repo.mkdir()
    env = {
        **os.environ,
        "TASKS_DIR": str(repo),
        "ATC_STATE_DIR": str(state),
        "ATC_NOW": "2026-11-18T12:00:00Z",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "GIT_AUTHOR_DATE": "2026-11-18T11:00:00Z",
        "GIT_COMMITTER_DATE": "2026-11-18T11:00:00Z",
    }

    def sh(*a, cwd=repo):
        return subprocess.run(["git", "-C", str(cwd), *a], capture_output=True, text=True, check=True, env=env).stdout

    def atc(*a, stdin=""):
        r = subprocess.run([str(ATC), *a], input=stdin, capture_output=True, text=True, env=env, check=False)
        return r.returncode, r.stdout, r.stderr

    sh("init", "-q", "-b", "main")
    (repo / "atc").mkdir()
    (repo / "atc" / "claims.log").write_text("")
    sh("add", "atc")
    sh("commit", "-qm", "init")
    atc("create", "web", "--as", "ME-SETUP")
    atc("note", "web", "Login fails", "--as", "LOGIN-FIX", stdin="")
    atc("claim", f"web/{DAY}: Login fails", "--as", "LOGIN-FIX")
    atc("note", "web", "Which proxy?", "--as", "ASKER", stdin="")
    todo = repo / "web" / "TODO.md"
    todo.write_text(
        todo.read_text().replace(
            f"## {DAY}: Which proxy?\n\nStatus: open\n",
            f"## {DAY}: Which proxy?\n\nStatus: open\nKind: question\n",
        )
    )
    atc("commit", "web/TODO.md", "-m", "chore: question kind", "--as", "ASKER")
    atc("note", "web", "Old work", "--as", "OLD-AGENT", stdin="")
    # a plan on branch workboard, written by PLANNER
    sh("switch", "-q", "-c", "workboard")
    (repo / "board" / "outbox").mkdir(parents=True)
    (repo / "board" / "outbox" / "plan.json").write_text("{}\n")
    sh("add", "board")
    sh("commit", "-qm", "board: plan\n\nAgent: PLANNER")
    sh("switch", "-q", "main")
    atc("note", "web", "Plan for web", "--as", "PLANNER", stdin="")

    herdr = tmp / "herdr"
    agents = [
        {
            "name": "login-fix",
            "agent_status": "working",
            "pane_id": "w1:p1",
            "tab_id": "w1:t1",
            "workspace_id": "w1",
            "cwd": "/w",
            "agent_session": {"value": "/s/LOGIN-FIX.jsonl"},
        },
        {"name": "asker", "agent_status": "idle", "pane_id": "w1:p2", "tab_id": "w1:t2", "workspace_id": "w1"},
        {"name": "planner", "agent_status": "idle", "pane_id": "w1:p3", "tab_id": "w1:t3", "workspace_id": "w1"},
        {"name": "fresh", "agent_status": "idle", "pane_id": "w1:p4", "tab_id": "w1:t4", "workspace_id": "w1"},
        {"name": "finished", "agent_status": "done", "pane_id": "w1:p5", "tab_id": "w1:t5", "workspace_id": "w1"},
    ]
    herdr.write_text(
        f"#!{sys.executable}\nimport json\nprint(json.dumps({{'result': {{'agents': {json.dumps(agents)}}}}}))\n"
    )
    herdr.chmod(0o755)
    env["ATC_HERDR"] = str(herdr)

    code, out, _err = atc("agents", "--json")
    rows = {r["name"]: r for r in map(json.loads, out.splitlines())}
    check("agents --json: exit 0", code == 0)
    check(
        "herdr names joined case-insensitively to --as names",
        rows["LOGIN-FIX"]["herdr"] == "login-fix"
        and rows["LOGIN-FIX"]["pane"] == "w1:p1"
        and rows["LOGIN-FIX"]["session"] == "/s/LOGIN-FIX.jsonl",
    )
    check("working: herdr working", rows["LOGIN-FIX"]["group"] == "working" and rows["LOGIN-FIX"]["state"] == "working")
    check("claims listed", rows["LOGIN-FIX"]["claims"] == [f"web/{DAY}: Login fails"])
    check(
        "needs you: an open question it filed, its title as text",
        rows["ASKER"]["group"] == "needs_you"
        and rows["ASKER"]["questions"] == [f"web/{DAY}: Which proxy?"]
        and rows["ASKER"]["text"] == "Which proxy?"
        and rows["ASKER"]["text_from"] == "question"
        and rows["ASKER"]["right"] == "1 q",
    )
    check("ready: the board plan's author", rows["PLANNER"]["group"] == "ready" and rows["PLANNER"]["right"] == "plan")
    check("a pane with no events: idle, no text, dropped by default (nothing today)", "FRESH" not in rows)
    check("a done pane stays in the default list", rows["FINISHED"]["group"] == "done")
    check(
        "no pane, no claim: done; recent, so shown",
        rows["OLD-AGENT"]["group"] == "done"
        and rows["OLD-AGENT"]["herdr"] is None
        and rows["OLD-AGENT"]["text_from"] == "event",
    )
    keys = {
        "name",
        "herdr",
        "pane",
        "tab",
        "workspace",
        "state",
        "group",
        "text",
        "text_from",
        "claims",
        "questions",
        "right",
        "last",
        "session",
        "cwd",
    }
    check("the agreed JSON keys, exactly", all(set(r) == keys for r in rows.values()))
    order = [json.loads(line)["group"] for line in out.splitlines()]
    groups = ["needs_you", "ready", "working", "idle", "done"]
    check("ordered by group", order == sorted(order, key=groups.index))
    code, out, _ = atc("agents", "--json", "--all")
    check("--all adds the quiet idle pane", "FRESH" in {json.loads(x)["name"] for x in out.splitlines()})
    env["ATC_NOW"] = "2026-11-20T12:00:00Z"
    code, out, _ = atc("agents", "--json")
    names = {json.loads(x)["name"] for x in out.splitlines()}
    check(
        "two days later: the reaped agent drops out, open work stays",
        "OLD-AGENT" not in names and {"ASKER", "PLANNER", "LOGIN-FIX", "FINISHED"} <= names,
    )
    env["ATC_NOW"] = "2026-11-18T12:00:00Z"
    # a status line wins over question and event text
    (state / "status").mkdir(parents=True)
    (state / "status" / "LOGIN-FIX.json").write_text(
        json.dumps({"text": "fixing the proxy", "at": "2026-11-18T11:30:00Z"})
    )
    code, out, _ = atc("agents", "--json")
    r = next(json.loads(x) for x in out.splitlines() if json.loads(x)["name"] == "LOGIN-FIX")
    check(
        "status line text wins; its time counts as last",
        r["text"] == "fixing the proxy" and r["text_from"] == "status" and r["last"] == "2026-11-18T11:30:00Z",
    )
    code, out, _ = atc("agents")
    check(
        "text view: groups and glyphs",
        code == 0
        and "Needs you" in out
        and "? asker" in out
        and "⋯ login-fix" in out
        and all(len(line) <= 100 for line in out.splitlines()),
    )
    env["ATC_HERDR"] = str(tmp / "no-herdr")
    code, out, _ = atc("agents", "--json")
    rows = {json.loads(x)["name"]: json.loads(x) for x in out.splitlines()}
    check(
        "no herdr: rows from the task notes alone",
        code == 0 and rows["ASKER"]["herdr"] is None and rows["LOGIN-FIX"]["group"] == "idle",
    )

    print(f"{COUNT[0]} checks, {len(FAILS)} failed" if FAILS else f"{COUNT[0]} checks, all ok")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
