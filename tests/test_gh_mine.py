#!/usr/bin/env -S python3 -I
"""Offline test of bin/gh-mine with a fake gh on PATH. Run: python3 tests/test_gh_mine.py"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "bin" / "gh-mine"
R = "duckdblabs/duckdb-internal"
FAILS, COUNT = [], [0]


def check(name, cond):
    COUNT[0] += 1
    if not cond:
        print("FAIL " + name)
        FAILS.append(name)


def main():
    tmp = Path(tempfile.mkdtemp())
    (tmp / "bin").mkdir()
    issues = {"1": ("me", []), "2": ("carlo", ["me"]), "3": ("carlo", []), "4": ("carlo", [])}
    (tmp / "issues.json").write_text(json.dumps(issues))
    fake = tmp / "bin" / "gh"
    fake.write_text(f"""#!{sys.executable}
import json, sys
a = sys.argv[1:]
open({str(tmp / "calls")!r}, "a").write(" ".join(a) + "\\n")
if a[:2] == ["api", "user"]:
    print("me"); sys.exit(0)
if a[:2] == ["issue", "view"]:
    au, asg = json.load(open({str(tmp / "issues.json")!r}))[a[2]]
    print(json.dumps({{"author": {{"login": au}}, "assignees": [{{"login": x}} for x in asg]}})); sys.exit(0)
print("ran"); sys.exit(0)
""")
    fake.chmod(0o755)
    home = tmp / "atc"
    home.mkdir()
    env = {**os.environ, "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}", "GH_MINE_HOME": str(home)}

    def run(*argv):
        (tmp / "calls").write_text("")
        r = subprocess.run([str(TOOL), *argv], env=env, capture_output=True, text=True, check=False)
        ran = any(not c.startswith(("api user", "issue view")) for c in (tmp / "calls").read_text().splitlines())
        return r.returncode, r.stdout + r.stderr, ran

    code, out, ran = run("issue", "edit", "1", "-R", R, "--type", "Epic")
    check("author: runs", code == 0 and ran)
    code, out, ran = run("issue", "edit", f"https://github.com/{R}/issues/2", "--add-assignee", "me")
    check("assignee, by URL: runs", code == 0 and ran)
    code, out, ran = run("issue", "close", "3", "-R", R)
    check("someone else's: blocked, nothing runs", code == 3 and not ran and "BLOCKED" in out)
    code, out, ran = run("issue", "edit", "1", "-R", R, "--add-sub-issue", "3")
    check("mine, but the sub-issue is not: blocked", code == 3 and not ran)
    code, out, ran = run("issue", "create", "-R", R, "--title", "x", "--parent", "3")
    check("create under someone else's parent: blocked", code == 3 and not ran)
    code, out, ran = run("issue", "create", "-R", R, "--title", "x", "--parent", "1")
    check("create under my parent: runs", code == 0 and ran)
    code, out, ran = run(
        "project",
        "item-edit",
        "43",
        "--owner",
        "duckdblabs",
        "--url",
        f"https://github.com/{R}/issues/4",
        "--field",
        "Status",
        "--value",
        "Done",
    )
    check("project field on someone else's issue: blocked", code == 3 and not ran)
    code, out, ran = run(
        "project", "item-edit", "43", "--owner", "duckdblabs", "--url", "{local/x}", "--field", "S", "--value", "v"
    )
    check(
        "--check of an issue the plan creates: allowed",
        run("--check", "project", "item-edit", "43", "--url", "{local/x}")[0] == 0,
    )
    (home / "gh-mine.conf").write_text(f"allow {R}#3  # Carlo's release epic\nblock {R}#1\n")
    code, out, ran = run("issue", "create", "-R", R, "--title", "x", "--parent", "3")
    check("allow list: runs", code == 0 and ran)
    code, out, ran = run("issue", "edit", "1", "-R", R, "--type", "Epic")
    check("block list wins over mine", code == 3 and not ran)
    code, out, ran = run("--check", "issue", "close", "4", "-R", R)
    check("--check: decides, runs nothing", code == 3 and not ran)
    code, out, ran = run("issue", "view", "4", "-R", R)
    check("reads pass through", code == 0)
    code, out, ran = run("issue", "edit", "7", "--type", "Epic")
    check("a bare number without -R: refused", code != 0 and not ran)
    log = (home / "gh-mine.log").read_text()
    check("log has runs and blocks", "BLOCKED" in log and " run gh issue edit 1" in log)
    (home / "gh-mine.conf").write_text("frobnicate x\n")
    check("bad conf line: refused", run("issue", "edit", "2", "-R", R, "--type", "Epic")[0] != 0)

    print(f"{COUNT[0]} checks, {len(FAILS)} failed" if FAILS else f"{COUNT[0]} checks, all ok")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
