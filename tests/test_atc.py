#!/usr/bin/env -S python3 -I
"""End-to-end test of bin/atc against a throwaway task-notes repo. Run: python3 tests/test_atc.py"""

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

ATC = Path(__file__).resolve().parent.parent / "bin" / "atc"
TASKS = ATC.with_name("tasks")  # the old name, a symlink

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
            "ATC_STATE_DIR": str(Path(tmp) / "atc-state"),
            "XDG_STATE_HOME": str(Path(tmp) / "xdg-state"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        env.pop("TASKS_AGENT", None)

        def run(*args, stdin="", ok=True, exe=ATC, extra=None):
            """stdout of a run that must succeed; stdout and stderr of one that must fail."""
            p = subprocess.run(
                [exe, *args], check=False, env={**env, **(extra or {})}, input=stdin, capture_output=True, text=True
            )
            assert (p.returncode == 0) == ok, f"atc {' '.join(args)}: rc={p.returncode}\n{p.stdout}{p.stderr}"
            return p.stdout if ok else p.stdout + p.stderr

        def git(*args, extra=None):
            return subprocess.run(
                ["git", "-C", root, *args], env={**env, **(extra or {})}, check=True, capture_output=True, text=True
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
        err = run("claim", "web/2026-10-12: Login", "--as", "B2", ok=False)
        assert err.startswith("atc: held by A1 since "), err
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
        # note wraps prose at 79 columns, list items with a hanging indent; check reports style
        long = "word " * 30
        run("note", "ops", "Wrapped", "--as", "A1", stdin=f"{long}\nmore\n- [1] {long}\n")
        body = (root / "ops/TODO.md").read_text().split(f"## {today}: Wrapped")[1]
        assert max(len(x) for x in body.splitlines()) <= 79, body
        assert "\n      word" in body and "- [1] word" in body, body
        (root / "ops/TODO.md").write_text((root / "ops/TODO.md").read_text() + "\n" + "x " * 50 + "\n")
        out = run("check")
        assert "style: ops/TODO.md: 1 lines over 79 columns" in out, out
        # the same lines as markdownlint's MD013 (non-strict; headings, code blocks, tables off):
        # counted: an indented line under a list item, a space in column 79; exempt: a heading,
        # indented code after a blank line, a line ending in a long token from column 79 on
        extra = (
            f"\n## {'h ' * 50}\n\n- item\n    {'c ' * 50}\n\n    {'code ' * 20}\n\n"
            f"{'y' * 78} {'y' * 10}\n{'y' * 77} {'y' * 10}\nsee {'u' * 90}\n"
        )
        (root / "ops/TODO.md").write_text((root / "ops/TODO.md").read_text() + extra)
        out = run("check")
        assert "style: ops/TODO.md: 3 lines over 79 columns" in out, out
        git("checkout", "--", "ops/TODO.md")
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

        # append: dated lines at the end of an entry, open or closed; the next entry stays apart
        run(
            "append",
            "web/2026-10-12: Login",
            "me",
            "→",
            "A1:",
            "retry",
            "it",
            "--as",
            "ATC",
            extra={"ATC_NOW": "2026-10-23T13:05:00Z"},
        )
        run(
            "append",
            "web/2026-10-12: Login",
            "--as",
            "ATC",
            stdin="A1: done, and a long second sentence that runs past the seventy-nine columns\nof the rule\n\n```\nkept   as is, however long the code line is, it is not wrapped at all\n```\n",
            extra={"ATC_NOW": "2026-10-23T13:06:00Z"},
        )
        assert (
            "Status: done fixed in abc123\n\n- 2026-10-23 13:05Z me → A1: retry it\n"
            "- 2026-10-23 13:06Z A1: done, and a long second sentence that runs past the\n"
            "  seventy-nine columns of the rule\n\n  ```\n  kept   as is, however long the code line is, it is not wrapped at all\n  ```\n\n## 2026-10-15: Move CI"
        ) in (root / "web/TODO.md").read_text(), (root / "web/TODO.md").read_text()
        ev = events()[-1]
        assert (ev["agent"], ev["kind"], ev["ref"]) == (
            "ATC",
            "append",
            "web/2026-10-12: Login fails behind the proxy",
        ), ev
        run("append", "web/2026-10-12: Login", "--as", "ATC", ok=False)  # no text
        run("append", "web/2026-10-99: Nope", "x", "--as", "ATC", ok=False)
        run(
            "append",
            f"ops/{today}: Wrapped",
            "last",
            "entry",
            "--as",
            "ATC",
            extra={"ATC_NOW": "2026-10-23T13:07:00Z"},
        )
        assert (root / "ops/TODO.md").read_text().endswith("word\n\n- 2026-10-23 13:07Z last entry\n")
        run("check")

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
        # a symlink named last is committed as the link, not followed to its target
        (root / "reviews" / "today").symlink_to("2026-10-17")
        run("commit", "reviews/today", "-m", "docs(reviews): today", "--as", "A1")
        assert events()[-1]["files"] == ["reviews/today"], events()[-1]
        assert git("ls-files", "-s", "--", "reviews/today").startswith("120000 ")
        assert (
            run("commit", "reviews/today", "-m", "docs: again", "--as", "A1", ok=False)
            == "atc: nothing to commit in reviews/today\n"
        )
        (review / "report.md").write_text("# Report\n\nmore\n")
        assert "nothing to commit in reviews/today" in run(
            "commit", "reviews/2026-10-17/A1", "reviews/today", "-m", "docs: mixed", "--as", "A1", ok=False
        )
        run("commit", "reviews/2026-10-17/A1", "-m", "docs(reviews): A1 report, more", "--as", "A1")
        (root / "reviews" / "today").unlink()
        run("commit", "reviews/today", "-m", "docs(reviews): drop today", "--as", "A1")
        assert git("ls-files", "--", "reviews/today") == ""

        kinds = [e["kind"] for e in events()]
        assert kinds == [
            "commit",
            "claim",
            "note",
            "note",
            "block",
            "done",
            "append",
            "append",
            "append",
            "commit",
            "commit",
            "commit",
            "commit",
        ], kinds

        # cursor: everything once, then nothing; it lives under ATC_STATE_DIR
        assert len(run("log", "--cursor", "atc").splitlines()) == 13
        assert run("log", "--cursor", "atc") == ""
        cursor = Path(tmp) / "atc-state" / "cursors" / "atc"
        assert cursor.read_text().strip() == git("rev-parse", "HEAD").strip()

        # a cursor still in the old place ($XDG_STATE_HOME/atc) is copied over on first use
        shas = [e["sha"] for e in events()]
        old = Path(tmp) / "xdg-state" / "atc" / "moved"
        old.parent.mkdir(parents=True)
        old.write_text(shas[-3] + "\n")
        assert [e["sha"] for e in events("--cursor", "moved")] == shas[-2:]
        assert (cursor.with_name("moved")).read_text().strip() == shas[-1]
        assert old.read_text().strip() == shas[-3], "the old file is left alone"
        assert run("log", "--cursor", "moved") == ""

        # --wait blocks until another process commits
        waiter = subprocess.Popen([ATC, "log", "--wait", "--cursor", "atc"], env=env, stdout=subprocess.PIPE, text=True)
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

        # the old name still runs the same tool
        assert run("ready", "--all", exe=TASKS) == run("ready", "--all")
        assert run("log", "--brief", exe=TASKS) == run("log", "--brief")
        assert run("done", "web/2026-10-12: Login", "x", "--as", "A1", ok=False, exe=TASKS).startswith("atc: ")

        # ---- attention and topic order ----
        att = Path(tmp) / "atc-state" / "attention.json"

        def records():
            return json.loads(att.read_text())["topics"]

        def topics(**extra):
            return [json.loads(line) for line in run("topics", "--json", extra=extra).splitlines()]

        def bands(**extra):
            return {r["topic"]: r["band"] for r in topics(**extra)}

        def dated(ts, **more):
            return {"ATC_NOW": ts, "GIT_AUTHOR_DATE": ts, "GIT_COMMITTER_DATE": ts, **more}

        # pin: calendar days in ATC_TZ. 23:50 in Amsterdam (CEST); 1d ends in ten minutes
        tz = {"ATC_TZ": "Europe/Amsterdam", "ATC_NOW": "2026-10-23T21:50:00Z"}
        run("pin", "web", extra=tz)
        assert records()["web"] == {
            "set": "pin",
            "until": "2026-10-23T22:00:00Z",
            "at": "2026-10-23T21:50:00Z",
            "by": "me",
        }
        run("pin", "web", "3d", "--as", "ATC", extra=tz)  # the 25th ends in CET: the clocks went back
        assert (records()["web"]["until"], records()["web"]["by"]) == ("2026-10-25T23:00:00Z", "ATC")
        run("pin", "web", "7d", extra=tz)
        assert records()["web"]["until"] == "2026-10-29T23:00:00Z"
        run("pin", "web", "2d", ok=False, extra=tz)
        run("pin", "nosuch", ok=False, extra=tz)
        run("pin", "web", extra={**tz, "ATC_TZ": "Mars/Olympus"}, ok=False)
        top = topics(**tz)[0]
        assert (top["topic"], top["band"], top["until"]) == ("web", "pinned", "2026-10-29T23:00:00Z"), top
        after = {**tz, "ATC_NOW": "2026-10-30T00:00:00Z"}
        assert bands(**after)["web"] == "normal", "an expired pin reads as absent"
        assert json.loads(run("attention", "--json", extra=after))["topics"] == {}
        run("unpin", "web", extra=tz)
        assert run("unpin", "web", ok=False, extra=tz).startswith("atc: web is not pinned")

        # mute: wall clock; hide: no end; bands order the list
        run("mute", "ops", "8h", extra=tz)
        assert (records()["ops"]["set"], records()["ops"]["until"]) == ("mute", "2026-10-24T05:50:00Z")
        run("mute", "ops", ok=False, extra=tz)
        run("mute", "ops", "2h", ok=False, extra=tz)
        run("hide", "infra", extra=tz)
        assert records()["infra"]["until"] is None
        assert bands(**tz) == {"web": "normal", "ops": "muted", "infra": "hidden"}
        assert [r["topic"] for r in topics(**tz)] == ["web", "ops", "infra"]
        assert run("attention", extra=tz).splitlines()[0].split()[:2] == ["infra", "hide"]
        later = {**tz, "ATC_NOW": "2026-10-24T06:00:00Z"}
        assert bands(**later)["ops"] == "normal", "the mute ran out"
        run("pin", "web", extra=later)
        assert set(records()) == {"web", "infra"}, "an expired record is dropped on the next write"
        run("unpin", "web", extra=later)
        run("unmute", "web", ok=False, extra=later)

        # wake-up: only an open question first committed after the mute was set
        infra = root / "infra" / "TODO.md"
        at = records()["infra"]["at"]

        def question(title, when, kind="Kind: question\n"):
            with infra.open("a") as f:
                f.write(f"\n## 2026-10-23: {title}\n\nStatus: open\n{kind}\nA or B?\n")
            git("commit", "-q", "-m", f"docs(infra): {title}", "--", "infra/TODO.md", extra=dated(when))

        question("Earlier question", "2026-10-23T20:00:00Z")  # before `at`
        assert bands(**later)["infra"] == "hidden"
        question("Just a note", "2026-10-24T01:00:00Z", kind="")  # after, but not a question
        infra.write_text("**P0**\n- 2026-10-23 Just a note\n\n" + infra.read_text())
        git("commit", "-q", "-m", "docs(infra): P0", "--", "infra/TODO.md", extra=dated("2026-10-24T01:10:00Z"))
        assert bands(**later)["infra"] == "hidden"
        question("Later question", "2026-10-24T02:00:00Z")
        row = next(r for r in topics(**later) if r["topic"] == "infra")
        assert (row["band"], row["until"], row["woken"]) == (
            "normal",
            None,
            {"by": "question", "why": "infra/2026-10-23: Later question"},
        ), row
        assert at == records()["infra"]["at"], "the mute record stays; the wake-up is derived"
        run("done", "infra/2026-10-23: Later question", "B", "--as", "A1", extra=dated("2026-10-24T02:30:00Z"))
        assert bands(**later)["infra"] == "hidden", "a closed question wakes nothing"
        run("hide", "infra", extra={**later, "ATC_NOW": "2026-10-24T03:00:00Z"})  # a new mute, after both questions
        question("Third question", "2026-10-24T04:00:00Z")
        assert bands(**{**later, "ATC_NOW": "2026-10-24T05:00:00Z"})["infra"] == "normal"

        # unmute --why: the reason shows for a day
        t5 = {**later, "ATC_NOW": "2026-10-24T05:00:00Z"}
        run("unmute", "infra", "--why", "PR needs you", "--as", "ATC", extra=t5)
        assert "infra" not in records()
        row = next(r for r in topics(**t5) if r["topic"] == "infra")
        assert (row["band"], row["woken"]) == ("normal", {"by": "ATC", "why": "PR needs you"}), row
        assert run("attention", extra=t5).startswith(
            "infra            woken by ATC at 2026-10-24T05:00:00Z: PR needs you"
        )
        row = next(r for r in topics(**{**t5, "ATC_NOW": "2026-10-25T05:00:00Z"}) if r["topic"] == "infra")
        assert row["woken"] is None
        assert run("unmute", "infra", ok=False, extra=t5).startswith("atc: infra is not muted")
        run("done", "infra/2026-10-23: Third question", "A", "--as", "A1")
        run("done", "infra/2026-10-23: Earlier question", "A", "--as", "A1")

        # order: by frecency score, ties by name. Far enough ahead, every event is out of the window.
        # The commits above carry today's real time, so "far" is relative to it, not a fixed date
        # (the fixed 2026-12-01 fell inside the 14-day window from 2026-11-17 on).
        far_t = time.time() + 30 * 86400
        far = time.strftime("%Y-%m-%dT12:00:00Z", time.gmtime(far_t))
        minus_3d = time.strftime("%Y-%m-%dT12:00:00Z", time.gmtime(far_t - 3 * 86400))  # one half-life before far
        assert [(r["topic"], r["score"]) for r in topics(ATC_NOW=far)] == [("infra", 0), ("ops", 0), ("web", 0)]
        (root / "ops" / "TODO.md").open("a").write("\nowner edit\n")
        git("commit", "-q", "-m", "docs(ops): owner", "--", "ops/TODO.md", extra=dated(far))  # me, now: 3
        (root / "web" / "TODO.md").open("a").write("\nowner edit\n")
        git("commit", "-q", "-m", "docs(web): owner", "--", "web/TODO.md", extra=dated(minus_3d))  # 3/2
        run("note", "infra", "Agent note", "--as", "A1", extra=dated(far))  # agent tool event: 1
        (review / "late.md").write_text("x\n")
        run("commit", "reviews/2026-10-17/A1", "-m", "docs: no topic", "--as", "A1", extra=dated(far))  # no topic
        assert [(r["topic"], r["score"]) for r in topics(ATC_NOW=far)] == [("ops", 3.0), ("web", 1.5), ("infra", 1.0)]
        assert run("topics", extra={"ATC_NOW": far}).splitlines()[0].split()[:3] == ["normal", "3.00", "ops"]

        # --follow prints the whole list again after a commit and after an attention write
        out_path = Path(tmp) / "follow.out"
        with out_path.open("w") as out:
            follower = subprocess.Popen([ATC, "topics", "--follow", "--json"], env={**env, "ATC_NOW": far}, stdout=out)
            time.sleep(1.5)
            run("note", "web", "Follow me", "--as", "A1", extra=dated(far))
            time.sleep(3)
            run("pin", "infra", extra={"ATC_NOW": far})
            time.sleep(3)
            follower.terminate()
            follower.wait(timeout=5)
        batches = [b.splitlines() for b in out_path.read_text().strip().split("\n\n")]
        assert len(batches) == 3 and all(len(b) == 3 for b in batches), batches
        assert [json.loads(b[0])["topic"] for b in batches] == ["ops", "ops", "infra"]
        assert [json.loads(line)["score"] for line in batches[1]] == [3.0, 2.5, 1.0], batches[1]
        run("unpin", "infra", extra={"ATC_NOW": far})

        # parallel writers keep each other's records
        for i in range(6):
            run("create", f"t{i}", "--as", "A1")
        writers = [subprocess.Popen([ATC, "pin", f"t{i}"], env=env, stdout=subprocess.DEVNULL) for i in range(6)]
        assert [w.wait(timeout=30) for w in writers] == [0] * 6
        assert set(records()) == {f"t{i}" for i in range(6)}, records()

        # ---- archive ----
        run("create", "archive", "--as", "A1", ok=False)
        run("note", "archive", "Nope", "--as", "A1", ok=False)
        run("create", "fin", "--as", "A1")
        run("note", "fin", "First", "--as", "A1")
        run("note", "fin", "Second", "--as", "A1")
        run("note", "fin", "Third", "--status", "blocked-by ops/2026-10-14: New runner", "--as", "A1")
        name = "2026-10-23 - infra - fin"
        # refused while an entry is open, claimed or blocked
        err = run("archive", "fin", "--name", name, "--as", "A1", ok=False)
        assert err.startswith("atc: fin still has") and f"fin/{today}: First" in err, err
        run("done", f"fin/{today}: First", "ok", "--as", "A1")
        run("claim", f"fin/{today}: Second", "--as", "A1")
        run("done", f"fin/{today}: Third", "ok", "--as", "A1")
        assert "Second" in run("archive", "fin", "--name", name, "--as", "A1", ok=False)
        run("done", f"fin/{today}: Second", "ok", "--as", "A1")
        # refused without a terminal and no --name, with a malformed name, with stray files
        assert "no terminal" in run("archive", "fin", "--as", "A1", ok=False)
        run("archive", "fin", "--name", "fin-old", "--as", "A1", ok=False)
        run("archive", "fin", "--name", "2026-10-23 - ? - fin", "--as", "A1", ok=False)
        (root / "fin" / "draft.md").write_text("half written\n")
        assert "uncommitted" in run("archive", "fin", "--name", name, "--as", "A1", ok=False)
        (root / "fin" / "draft.md").unlink()
        run("archive", "fin", "--name", name, "--as", "A1")
        archived = root / "archive" / name / "TODO.md"
        assert not (root / "fin").exists() and archived.exists()
        assert "\nArchived-from: fin\n\n---\n" in archived.read_text(), archived.read_text()
        assert git("status", "--porcelain") == "?? stray.md\n", git("status", "--porcelain")
        ev = events()[-1]
        assert (ev["kind"], ev["ref"]) == ("archive", "fin"), ev
        assert len(git("log", "--oneline", "--follow", "--", f"archive/{name}/TODO.md").splitlines()) >= 5, (
            "history follows"
        )
        assert "fin" not in {r["topic"] for r in topics()}
        run("archive", "fin", "--name", name, "--as", "A1", ok=False)  # no such topic any more
        # an old ref resolves into the archive, as closed
        run("block", f"web/{today}: Follow me", f"fin/{today}: First", "--as", "A1")
        web = root / "web" / "TODO.md"
        web.write_text(f"**P1**\n- {today} Follow me\n\n" + web.read_text())
        git("commit", "-q", "-m", "docs(web): P1", "--", "web/TODO.md")
        run("check")
        assert f"ready    {today}: Follow me" in run("ready", "--all"), run("ready", "--all")
        run("claim", f"fin/{today}: First", "--as", "A1", ok=False)
        # unarchive restores the topic; refused when the name is unknown or the topic exists again
        run("unarchive", "nope", "--as", "A1", ok=False)
        run("create", "fin", "--as", "A1")
        assert "exists" in run("unarchive", name, "--as", "A1", ok=False)
        run("archive", "fin", "--name", "2026-10-23 - infra - fin again", "--as", "A1")
        run("unarchive", name, "--as", "A1")
        text = (root / "fin" / "TODO.md").read_text()
        assert "Archived-from" not in text and "\n\n---\n" in text and f"## {today}: First" in text, text
        assert not archived.exists()
        assert (events()[-1]["kind"], events()[-1]["ref"]) == ("unarchive", "fin")
        assert git("status", "--porcelain") == "?? stray.md\n"
        # check reports an archived TODO without the head line
        (root / "archive" / "loose").mkdir()
        (root / "archive" / "loose" / "TODO.md").write_text("# loose\n\n---\n")
        assert "archive/loose/TODO.md: no `Archived-from:`" in run("check", ok=False)
        (root / "archive" / "loose" / "TODO.md").unlink()
        (root / "archive" / "loose").rmdir()

        run("check")

        # inbox: a To: note and an @NAME: append reach NAME, nothing else does; pending until NAME answers
        assert run("inbox", "B2", "--json") == ""  # a new inbox starts now
        run("tell", "B2", "Rebase first", "--request", "--topic", "ops", "--as", "ATC", stdin="On main, then push.\n")
        assert (
            f"## {today}: Rebase first\n\nStatus: open\nKind: request\nTo: B2\n\nOn main, then push.\n"
            in (root / "ops/TODO.md").read_text()
        )
        run("append", f"ops/{today}: Rebase first", "@B2: and run the az suite", "--as", "ATC")
        run("append", f"ops/{today}: Rebase first", "not for B2", "--as", "ATC")
        run("tell", "C3", "Other agent", "--topic", "ops", "--as", "ATC", stdin="")
        msgs = [json.loads(x) for x in run("inbox", "B2", "--json").splitlines()]
        assert [(m["kind"], m["from"], m["text"]) for m in msgs] == [
            ("note", "ATC", "On main, then push."),
            ("append", "ATC", "and run the az suite"),
        ], msgs
        assert run("inbox", "B2", "--json") == "", "the cursor moved"
        assert len(run("inbox", "B2", "--pending", "--json").splitlines()) == 2
        run("append", f"ops/{today}: Rebase first", "@ATC: done", "--as", "B2")
        assert run("inbox", "B2", "--pending", "--json") == "", "answered on the entry"

        # branches: open PRs vs local push branches and worktrees, from git and a (fake) gh
        src = Path(tmp) / "src"
        repo = src / "web"
        (repo / "local").mkdir(parents=True)
        g = lambda *a: subprocess.run(
            ["git", "-C", str(repo), *a], env=env, check=True, capture_output=True, text=True
        ).stdout.strip()
        g("init", "-q", "-b", "main")
        g("commit", "-q", "--allow-empty", "-m", "base")
        g("remote", "add", "origin", "https://github.com/me-fork/web.git")
        g("remote", "add", "upstream", "https://github.com/org/web.git")
        g("update-ref", "refs/remotes/upstream/main", "HEAD")
        g("branch", "feat/x")
        g("worktree", "add", "-q", str(repo / "local/feat/x--pr7"), "feat/x")
        (repo / "local/feat/x--pr7/dirty.txt").write_text("x\n")
        g("-C", str(repo / "local/feat/x--pr7"), "commit", "-q", "--allow-empty", "-m", "local work")
        g("commit", "-q", "--allow-empty", "-m", "main moves")
        g("update-ref", "refs/remotes/upstream/main", "HEAD")
        g("branch", "stack/y")
        g("worktree", "add", "-q", str(repo / "local/y"), "stack/y")
        gh_head = g("rev-parse", "feat/x~1")
        fake = Path(tmp) / "gh"
        prs = [
            {
                "number": 7,
                "headRefName": "feat/x",
                "headRefOid": gh_head,
                "headRepositoryOwner": {"login": "me-fork"},
                "isDraft": False,
                "title": "Add the X thing",
                "author": {"login": "me-fork"},
                "baseRefName": "main",
            },
            {
                "number": 8,
                "headRefName": "feat/z",
                "headRefOid": "0" * 40,
                "headRepositoryOwner": {"login": "me-fork"},
                "isDraft": True,
                "title": "Zed",
                "author": {"login": "me-fork"},
                "baseRefName": "main",
            },
            {
                "number": 9,
                "headRefName": "other",
                "headRefOid": "1" * 40,
                "headRepositoryOwner": {"login": "someone"},
                "isDraft": False,
                "title": "Not ours",
                "author": {"login": "someone"},
                "baseRefName": "main",
            },
        ]
        fake.write_text("#!/bin/sh\ncat <<'JSON'\n" + json.dumps(prs) + "\nJSON\n")
        fake.chmod(0o755)
        benv = {"ATC_SRC": str(src), "ATC_GH": str(fake)}
        rows = [json.loads(x) for x in run("branches", "--json", extra=benv).splitlines()]
        pr7 = next(r for r in rows if r.get("pr") == 7)
        assert (pr7["slug"], pr7["branch"], pr7["worktree"], pr7["convention"]) == (
            "web#7--add-x-thing",
            "feat/x",
            "local/feat/x--pr7",
            True,
        ), pr7
        assert (pr7["vs_github"], pr7["dirty"], pr7["behind_base"]) == ("ahead 1", 1, 1), pr7
        pr8 = next(r for r in rows if r.get("pr") == 8)
        assert pr8["vs_github"] == "MISSING" and pr8["draft"], pr8
        assert not any(r.get("pr") == 9 for r in rows), "a PR that is not ours, with no local branch"
        assert {"kind": "scratch", "branch": "stack/y"}.items() <= next(
            r for r in rows if r.get("branch") == "stack/y"
        ).items()
        out = run("branches", "web", extra=benv)
        assert (
            "web#7--add-x-thing" in out and "[ahead 1, 1 dirty, 1 behind main]" in out and "no local branch" in out
        ), out
        assert max(len(x) for x in out.splitlines()) <= 100, out
        # slugs: the registry, `atc slug`, and the refusal of bare refs in what is written
        (root / "atc").mkdir(exist_ok=True)
        (root / "atc" / "repos.tsv").write_text("short\trepo\nweb\tacme/web\nuc\tacme/unity_catalog\n")
        (root / "atc" / "slugs.tsv").write_text(
            "repo\tnumber\tslug\nacme/web\t3\tlogin-proxy\nacme/unity_catalog\t1\tfirst-thing\n"
        )
        git("add", "atc/repos.tsv", "atc/slugs.tsv")
        git("commit", "-q", "-m", "chore: slugs")
        ghs = Path(tmp) / "gh-issues"
        ghs.write_text(
            '#!/bin/sh\ncase "$2" in\n'
            'repos/acme/web/issues/7) echo \'{"title": "Add the X thing", "state": "open"}\';;\n'
            'repos/acme/web/issues/8) echo \'{"title": "Old closed bug", "state": "closed"}\';;\n'
            'repos/acme/web/issues/31) echo \'{"title": "fix: Same words", "state": "open"}\';;\n'
            'repos/acme/web/issues/32) echo \'{"title": "[1.5] feat: Can\u2019t cut off", "state": "open"}\';;\n'
            "*) exit 1;;\nesac\n"
        )
        ghs.chmod(0o755)
        senv = {"ATC_GH": str(ghs)}
        err = run("note", "ops", "Proxy follow-up", "--as", "A1", stdin="See web#3.\n", ok=False)
        assert "bare ref web#3 -> web#3--login-proxy" in err and "--allow-bare" in err, err
        err = run("note", "ops", "Proxy web#3", "--as", "A1", ok=False)
        assert "web#3--login-proxy" in err, err
        err = run("note", "ops", "Old name", "--as", "A1", stdin="unity_catalog#1--first-thing\n", ok=False)
        assert "long name ref unity_catalog#1--first-thing -> uc#1--first-thing" in err, err
        err = run("note", "ops", "Old form", "--as", "A1", stdin="web#3-login-proxy\n", ok=False)
        assert "single dash ref web#3-login-proxy -> web#3--login-proxy" in err, err
        # --dashes: the one-time move; everywhere but URLs, known repos only, the slug as written
        text = (
            "## 2026-10-14: web#3-login-proxy and web#3-older-words\n"
            "`web#9-in-code` other#4-x acme/web#3 https://x.test/web#3-y web#3--done web#3 web#3-5\n"
        )
        out = run("slug", "--dashes", "-", stdin=text)
        want = (
            "## 2026-10-14: web#3--login-proxy and web#3--older-words\n"
            "`web#9--in-code` other#4-x acme/web#3 https://x.test/web#3-y web#3--done web#3 web#3-5\n"
        )
        assert out == want, out
        # after --dashes, an old single-dash ref still finds the entry; old commit subjects read new
        run("note", "ops", "web#3--login-proxy follow-up", "--as", "A1")
        run("claim", f"ops/{today}: web#3-login-proxy follow", "--as", "A1")
        assert f"A1 claim ops/{today}: web#3--login-proxy follow-up" in (root / "atc" / "claims.log").read_text()
        git("commit", "-q", "--allow-empty", "-m", f"chore(tasks): append ops/{today}: web#3-login-proxy follow-up")
        assert events()[-1]["ref"] == f"ops/{today}: web#3--login-proxy follow-up", events()[-1]
        run("release", f"ops/{today}: web#3-login-proxy follow-up", "--as", "A1")
        err = run("note", "ops", "Other slug", "--as", "A1", stdin="web#3--other-words\n", ok=False)
        assert "other slug ref web#3--other-words" in err, err
        ok_body = (
            "See web#3--login-proxy, acme/web#3, `web#4`, https://github.com/acme/web/issues/5, #6,\n"
            "[web#3--login-proxy](https://github.com/acme/web/issues/3) and other#9.\n\n"
            "> quoted web#11\n\n```\nweb#12\n```\n"
        )
        run("note", "ops", "Proxy follow-up", "--as", "A1", stdin=ok_body)
        run("note", "ops", "Bare on purpose", "--as", "A1", "--allow-bare", stdin="web#3\n")
        err = run("append", "ops/2026-10-14: New runner", "about web#3", "--as", "A1", ok=False)
        assert "bare ref web#3" in err, err
        assert run("slug", "web#3") == "web#3--login-proxy\n"
        assert run("slug", "web#3", "--link") == "[web#3--login-proxy](https://github.com/acme/web/issues/3)\n"
        assert "--as" in run("slug", "web#7", ok=False, extra=senv)
        assert run("slug", "acme/web#7", "--as", "A1", extra=senv) == "web#7--add-x-thing\n"
        assert "acme/web\t7\tadd-x-thing\n" in (root / "atc" / "slugs.tsv").read_text()
        # a repo with no short name goes by its GitHub name; its slugs make it known, no repos.tsv row
        ghs2 = Path(tmp) / "gh-other"
        ghs2.write_text('#!/bin/sh\necho \'{"title": "Kernel scan bug", "state": "open"}\'\n')
        ghs2.chmod(0o755)
        out = run("slug", "https://github.com/other/kernel-rs/pull/612", "--as", "A1", extra={"ATC_GH": str(ghs2)})
        assert out == "kernel-rs#612--kernel-scan-bug\n", out
        assert "other" not in (root / "atc" / "repos.tsv").read_text()
        assert run("slug", "kernel-rs#612") == "kernel-rs#612--kernel-scan-bug\n"
        err = run("note", "ops", "Kernel", "--as", "A1", stdin="see kernel-rs#612\n", ok=False)
        assert "kernel-rs#612--kernel-scan-bug" in err, err
        assert "chore(tasks): slug web#7--add-x-thing" in git("log", "-2", "--format=%s")
        assert "no title" in run("slug", "web#99", "--as", "A1", ok=False, extra=senv)
        assert json.loads(run("slug", "web#7", "--json"))["url"] == "https://github.com/acme/web/issues/7"
        # --fix: stdin to stdout; --open leaves closed ones; --link makes links, not links in links
        text = "web#3, web#7 and web#8; `web#7`\n"
        out = run("slug", "--fix", "-", "--as", "A1", stdin=text, extra=senv)
        assert out == "web#3--login-proxy, web#7--add-x-thing and web#8--old-closed-bug; `web#7`\n", out
        out = run("slug", "--fix", "--open", "-", stdin="web#7 and web#8\n", extra=senv)
        assert out == "web#7--add-x-thing and web#8\n", out
        text = "## 2026-10-12: web#3 fails\nParent: web/2026-10-12: web#3\n- 2026-10-12 web#3 fails\n"
        text += "- 2026-10-12 10:00Z web#3\n"
        out = run("slug", "--fix", "-", stdin=text)
        assert out == text.replace("10:00Z web#3", "10:00Z web#3--login-proxy"), out
        # a code span over a line break, a card's `# ` title and its board-made sub-issue lines stay
        text = "# Card about web#3\n- [ ] github:acme/web#9 (task) web#3 child\n\nsee `ops/x: web#3\nfoo` and web#3\n"
        out = run("slug", "--fix", "-", stdin=text)
        assert out == text.replace("and web#3", "and web#3--login-proxy"), out
        # --check-links: text that syncs to GitHub writes every ref as a link
        ok_text = "see [web#3--login-proxy](https://github.com/acme/web/issues/3), `web#3`, acme/web#3\n"
        assert run("slug", "--check-links", "-", stdin=ok_text) == ""
        err = run("slug", "--check-links", "-", stdin="see web#3--login-proxy\nand web#77\n", ok=False)
        assert "-:1: ref not as a link" in err and "-:2: bare ref web#77, no slug yet" in err, err
        text = "[web#3](https://github.com/acme/web/issues/3) and web#3--login-proxy\n"
        out = run("slug", "--fix", "--link", "-", stdin=text)
        link = "[web#3--login-proxy](https://github.com/acme/web/issues/3)"
        assert out == f"{link} and {link}\n", out
        # commit refuses added bare refs in .md files; check reports them, uncounted
        (root / "reviews").mkdir(exist_ok=True)
        (root / "reviews" / "r.md").write_text("Looked at web#3.\n")
        err = run("commit", "reviews/r.md", "-m", "docs: r", "--as", "A1", ok=False)
        assert "reviews/r.md:1: bare ref web#3 -> web#3--login-proxy" in err, err
        assert "style: reviews/r.md:1: bare ref web#3" in run("check")
        run("slug", "--fix", str(root / "reviews" / "r.md"))
        assert (root / "reviews" / "r.md").read_text() == "Looked at web#3--login-proxy.\n"
        run("commit", "reviews/r.md", "-m", "docs: r", "--as", "A1")
        with open(root / "ops" / "TODO.md", "a") as f:
            f.write("\nweb#7 later\n")
        assert "style: ops/TODO.md:" in run("check") and "bare ref web#7 -> web#7--add-x-thing" in run("check")
        git("checkout", "ops/TODO.md")
        # backfill: slugs the notes use, the rest from GitHub
        (root / "ops" / "more.md").write_text(
            "web#7--add-x-thing web#20-from-notes web#20--from-notes web#20--x web#8\n"
            "web#30--same-words web#30--same-words web#31--same-words web#32--feat-cut-off-title\n"
        )
        git("add", "ops/more.md")
        git("commit", "-q", "-m", "chore: more")
        out = run("slug", "--backfill", "--dry-run", extra={"ATC_SRC": str(Path(tmp) / "nosrc")})
        assert "to derive from GitHub titles (not fetched" in out, out
        run("slug", "--backfill", "--as", "A1", extra={**senv, "ATC_SRC": str(Path(tmp) / "nosrc")})
        reg = (root / "atc" / "slugs.tsv").read_text()
        assert "acme/web\t20\tfrom-notes\n" in reg and "acme/web\t8\told-closed-bug\n" in reg, reg
        assert reg.startswith("repo\tnumber\tslug\n"), reg
        # one slug per number and per repo: web#31 loses `same-words` to web#30 (used more) and
        # takes more title words; a cut-off commit title in the notes is not kept
        assert "acme/web\t30\tsame-words\n" in reg and "acme/web\t31\tsame-words-2\n" in reg, reg
        assert "acme/web\t32\tcant-cut-off\n" in reg, reg
        (root / "atc" / "slugs.tsv").write_text("uc#1\tno-header\n")
        assert "header" in run("slug", "uc#1", ok=False)
    print("ok")


if __name__ == "__main__":
    main()
