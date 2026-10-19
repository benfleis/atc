#!/usr/bin/env -S python3 -I
"""End-to-end test of bin/tasks against a throwaway task-notes repo. Run: python3 tests/test_tasks.py"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TASKS = Path(__file__).resolve().parent.parent / "bin" / "tasks"

WEB_TODO = """\
# web TODO

**P0**
- 2026-10-12 Login fails behind the proxy

**P1**
- 2026-10-15 Move CI to the new runner

---

## 2026-10-12: Login fails behind the proxy

Status: open

## 2026-10-15: Move CI to the new runner

Status: open
"""

OPS_TODO = """\
# ops TODO

---

## 2026-10-14: New runner pool

Status: open
"""


def main():
    # Local noon, in a zone the test and tool share, so a run never crosses midnight.
    os.environ["TZ"] = f"Etc/GMT{time.gmtime().tm_hour - 12:+d}"
    time.tzset()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "tasks"
        env = {
            **os.environ,
            "TASKS_DIR": str(root),
            "XDG_STATE_HOME": str(Path(tmp) / "state"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        env.pop("TASKS_AGENT", None)

        def run(*args, stdin="", ok=True):
            p = subprocess.run(
                [sys.executable, TASKS, *args], check=False, env=env, input=stdin, capture_output=True, text=True
            )
            assert (p.returncode == 0) == ok, f"tasks {' '.join(args)}: rc={p.returncode}\n{p.stdout}{p.stderr}"
            return p.stdout

        def git(*args):
            return subprocess.run(
                ["git", "-C", root, *args], env=env, check=True, capture_output=True, text=True
            ).stdout

        def events(*args):
            return [json.loads(line) for line in run("log", "--json", *args).splitlines()]

        (root / "web").mkdir(parents=True)
        (root / "ops").mkdir()
        (root / "web" / "TODO.md").write_text(WEB_TODO)
        (root / "ops" / "TODO.md").write_text(OPS_TODO)
        git("init", "-q", "-b", "main")
        git("add", "web", "ops")
        git("commit", "-q", "-m", "chore: seed")

        run("check")
        assert "Login fails" in run("ready")

        # claim / release
        run("claim", "web/2026-10-12: Login", "--as", "A1")
        run("claim", "web/2026-10-12: Login", "--as", "B2", ok=False)
        assert "Login fails" not in run("ready")
        ev = events()[-1]
        assert (ev["agent"], ev["kind"], ev["ref"]) == (
            "A1",
            "claim",
            "web/2026-10-12: Login fails behind the proxy",
        ), ev
        assert "Agent: A1" in git("log", "-1", "--format=%B")

        # note, block, done
        run("note", "ops", "Runner quota", "--as", "A1", stdin="Ask for 20 more.\n")
        today = time.strftime("%Y-%m-%d")
        assert f"## {today}: Runner quota\n\nStatus: open\n\nAsk for 20 more.\n" in (root / "ops/TODO.md").read_text()
        run("note", "ops", "Runner quota", "--as", "A1", ok=False)
        run("block", "web/2026-10-15: Move CI", "ops/2026-10-14: New runner", "--as", "A1")
        assert "Status: blocked-by ops/2026-10-14: New runner pool\n" in (root / "web/TODO.md").read_text()
        run("done", "web/2026-10-12: Login", "fixed", "in", "abc123", "--as", "A1")
        assert "Status: done fixed in abc123\n" in (root / "web/TODO.md").read_text()
        assert (
            (root / "atc/claims.log")
            .read_text()
            .splitlines()[-1]
            .endswith(" A1 release web/2026-10-12: Login fails behind the proxy")
        )
        assert git("status", "--porcelain") == "", "done left the claims log uncommitted"
        run("done", "web/2026-10-12: Login", "again", "--as", "A1", ok=False)
        assert run("ready") == "", run("ready")

        # commit: paths only
        review = root / "reviews" / "2026-10-17" / "A1"
        review.mkdir(parents=True)
        (review / "report.md").write_text("# Report\n")
        (root / "stray.md").write_text("someone else's draft\n")
        run("commit", ".", "-m", "docs: all", "--as", "A1", ok=False)
        run("commit", "-m", "docs: all", "--as", "A1", "--", "-A", ok=False)
        run("commit", "/etc/hosts", "-m", "docs: outside", "--as", "A1", ok=False)
        run("commit", "reviews/2026-10-17/A1", "-m", "docs(reviews): A1 report", "--as", "A1")
        assert git("status", "--porcelain") == "?? stray.md\n", git("status", "--porcelain")
        ev = events()[-1]
        assert ev["kind"] == "commit" and ev["files"] == ["reviews/2026-10-17/A1/report.md"], ev

        kinds = [e["kind"] for e in events()]
        assert kinds == ["commit", "claim", "note", "block", "done", "commit"], kinds

        # cursor: everything once, then nothing
        assert len(run("log", "--cursor", "atc").splitlines()) == 6
        assert run("log", "--cursor", "atc") == ""

        # --wait blocks until another process commits
        waiter = subprocess.Popen(
            [sys.executable, TASKS, "log", "--wait", "--cursor", "atc"], env=env, stdout=subprocess.PIPE, text=True
        )
        time.sleep(1)
        assert waiter.poll() is None, "log --wait returned with no new event"
        run("note", "ops", "Wake up", "--as", "A1")
        out, _ = waiter.communicate(timeout=15)
        assert waiter.returncode == 0
        lines = out.splitlines()
        assert len(lines) == 1 and f"  A1  note  ops/{today}: Wake up" in lines[0], out
        assert run("log", "--cursor", "atc") == ""

        # --now: skip the backlog, and move the cursor past it
        assert run("log", "--now") == ""
        assert run("log", "--now", "--cursor", "fresh") == ""
        assert run("log", "--cursor", "fresh") == ""

        # create: a new topic takes notes; an existing one is refused
        run("create", "ops", "--as", "A1", ok=False)
        run("note", "infra", "First", "--as", "A1", ok=False)
        run("create", "infra", "--as", "A1")
        run("note", "infra", "First", "--as", "A1")
        assert [e["kind"] for e in events("--cursor", "fresh")] == ["create", "note"]

        # brief: fits the width; an untrailed commit is the human
        (review / "notes.md").write_text("more\n")
        run("commit", "reviews/2026-10-17/A1", "-m", "docs: " + "a very long subject " * 8, "--as", "A1")
        lines = run("log", "--brief").splitlines()
        assert all(len(line) <= 100 for line in lines), lines
        assert lines[-1].endswith("…") and lines[-1][17:29].strip() == "A1", lines[-1]
        assert (lines[0][17:29].strip(), lines[0][30:37].strip()) == ("me", "commit"), lines[0]
        assert events()[0]["agent"] == "me"
        assert run("log", "--oneline") == run("log", "--brief")

        run("check")
    print("ok")


if __name__ == "__main__":
    main()
