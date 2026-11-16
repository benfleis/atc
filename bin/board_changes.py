"""`board changes` and `board seen`: what moved on each card since the owner last looked.

Loaded by bin/board (kept in its own file so the pull/plan code stays WORKBOARD's). Offline:
reads git (the mirror branches remote/<owner>/<repo>, the workboard worktree) and the seen
marks in $ATC_STATE_DIR/board-seen.json; never calls a reader, never writes git.

  board changes [--json] [--card PATH]... [--diff]
  board seen (--card PATH... | --all) [--inbox]

Per card:
- incoming: the mirror's commits since the card's seen mark (header field changes, body +/-);
  a card never marked is `unseen`, and its whole mirror history is the incoming side
- outgoing: the workboard card against the mirror as last merged (merge base), as the
  operations `board plan` would send (offline: project ids shown as <project-id>)
- pending: the mirror tip is not merged into workboard and changed this card; `conflict` when
  that merge would conflict on it (git merge-tree, nothing written)
- edited: the workboard card changed since it was marked seen (agents or owner, locally)
- context: title, type, status, state, parents, the first-parent chain, children

Inbox: `board/<owner>/<repo>/inbox.json` on the mirror tip (a list of search hits: number,
title, updated_at) when the pull records one; an item is new until `board seen --inbox`, or
again when its updated_at moves.
"""

import difflib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

VERSION = 1


def seen_path() -> Path:
    return Path(os.environ.get("ATC_STATE_DIR", "/opt/workspace/state/atc")) / "board-seen.json"


def load_seen() -> dict:
    try:
        data = json.loads(seen_path().read_text())
    except FileNotFoundError:
        data = {}
    data.setdefault("version", VERSION)
    data.setdefault("cards", {})
    data.setdefault("inbox", {})
    return data


def save_seen(data: dict) -> None:
    p = seen_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".board-seen.")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, p)


# ---------------------------------------------------------------- git helpers


def _run(b, *args, check=False):
    r = subprocess.run(["git", "-C", str(b.TASKS), *args], capture_output=True, text=True, check=False)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r


def rev(b, name):
    r = _run(b, "rev-parse", "--verify", "--quiet", name + "^{commit}")
    return r.stdout.strip() if r.returncode == 0 else None


def is_ancestor(b, a, c) -> bool:
    return _run(b, "merge-base", "--is-ancestor", a, c).returncode == 0


def merge_base(b, a, c):
    r = _run(b, "merge-base", a, c)
    return r.stdout.strip() if r.returncode == 0 else None


def show(b, sha, path):
    if not sha:
        return None
    r = _run(b, "show", f"{sha}:{path}")
    return r.stdout if r.returncode == 0 else None


def ls(b, sha, prefix="board/"):
    if not sha:
        return []
    r = _run(b, "ls-tree", "-r", "--name-only", sha, "--", prefix)
    return [p for p in r.stdout.splitlines() if p.endswith(".md")]


def log_since(b, since, tip, path):
    rng = f"{since}..{tip}" if since else tip
    r = _run(b, "log", "--format=%h %cI %s", rng, "--", path)
    out = []
    for line in r.stdout.splitlines():
        sha, at, subj = line.split(" ", 2)
        out.append({"sha": sha, "at": at, "subject": subj})
    return out


def conflicted(b, ours, theirs) -> set:
    """Files `git merge theirs` into ours would conflict on; nothing written."""
    r = _run(b, "merge-tree", "--write-tree", "--name-only", "--no-messages", ours, theirs)
    if r.returncode == 0:
        return set()
    if r.returncode != 1:  # e.g. unrelated histories: say every card the tip changed is pending only
        return set()
    return set(r.stdout.splitlines()[1:]) - {""}


def blob_sha(text: str) -> str:
    import hashlib

    data = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


# ---------------------------------------------------------------- card parts


_HEAD = re.compile(r"^([A-Z][\w-]*): (.*)$")


def _parse_card(text: str) -> dict:
    """Fallback for bin/board's parse_card (same shape: title, head, sections)."""
    lines = text.splitlines()
    title = lines[0][2:].strip() if lines and lines[0].startswith("# ") else ""
    head, i = {}, 1
    while i < len(lines) and not lines[i].startswith("## "):
        m = _HEAD.match(lines[i])
        if m:
            head[m.group(1)] = m.group(2).strip()
        i += 1
    sections, name, buf = {}, None, []
    for line in lines[i:]:
        if line.startswith("## "):
            if name:
                sections[name] = "\n".join(buf).strip()
            name, buf = line[3:].strip(), []
        else:
            buf.append(line)
    if name:
        sections[name] = "\n".join(buf).strip()
    return {"title": title, "head": head, "sections": sections}


def _children_refs(card: dict) -> list:
    out = []
    for line in card["sections"].get("Children", "").splitlines():
        m = re.match(r"- \[[ x]\] (github:[\w./-]+#\d+|local:[\w./-]+) \(([^)]*)\)", line)
        if m:
            out.append((m.group(1), m.group(2)))
    return out


def parse(b, text):
    if text is None:
        return None
    return getattr(b, "parse_card", _parse_card)(text)


def body_text(card) -> str:
    return "\n".join(f"## {k}\n{v}" for k, v in card["sections"].items())


def field_changes(old, new) -> list:
    oh = dict(old["head"]) if old else {}
    nh = dict(new["head"]) if new else {}
    if old and new and old["title"] != new["title"]:
        oh["Title"], nh["Title"] = old["title"], new["title"]
    out = []
    for k in list(dict.fromkeys([*oh, *nh])):
        if k == "Updated":  # Updated: <ts>   State: <s> -- split, the timestamp alone is noise
            continue
        if oh.get(k) != nh.get(k):
            out.append({"name": k, "old": oh.get(k), "new": nh.get(k)})
    so, sn = _state(oh.get("Updated")), _state(nh.get("Updated"))
    if so != sn:
        out.append({"name": "State", "old": so, "new": sn})
    return out


def _state(updated):
    m = re.search(r"State: (\S+)", updated or "")
    return m.group(1) if m else None


def body_stat(old, new) -> dict:
    a = body_text(old).splitlines() if old else []
    c = body_text(new).splitlines() if new else []
    plus = minus = 0
    for line in difflib.unified_diff(a, c, lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            plus += 1
        elif line.startswith("-") and not line.startswith("---"):
            minus += 1
    return {"added": plus, "removed": minus}


def udiff(old, new, a, c) -> str:
    return "".join(difflib.unified_diff((old or "").splitlines(True), (new or "").splitlines(True), a, c))


# ---------------------------------------------------------------- the report


def collect(b, sources, only=(), with_diff=False) -> dict:
    seen = load_seen()
    wt = b.WORKTREE
    wb = rev(b, f"refs/heads/{b.BRANCH}")
    files = {}
    if (wt / "board").exists():
        for p in sorted((wt / "board").rglob("*.md")):
            files[str(p.relative_to(wt))] = p.read_text()
    dirty = set()
    if (wt / ".git").exists():
        r = subprocess.run(
            ["git", "-C", str(wt), "status", "--porcelain", "--", "board"], capture_output=True, text=True, check=False
        )
        dirty = {line[3:] for line in r.stdout.splitlines()}

    srcs, by_path = [], {}
    for src in sources:
        tip = rev(b, src.mirror)
        base = merge_base(b, wb, tip) if (wb and tip) else None
        merged = bool(tip and wb and is_ancestor(b, tip, wb))
        conf = conflicted(b, wb, tip) if (tip and wb and not merged) else set()
        srcs.append(
            {
                "name": src.name,
                "repo": src.repo,
                "mirror": src.mirror,
                "tip": tip,
                "merged": merged,
                "base": base,
                "conflicts": sorted(conf),
            }
        )
        for path in ls(b, tip, f"board/{src.repo}/"):
            by_path[path] = (src, tip, base, merged, conf)
        for path in files:
            if path.startswith(f"board/{src.repo}/") and path not in by_path:
                by_path[path] = (src, tip, base, merged, conf)

    # outgoing ops, per card, from board plan's own logic (absent until plan is committed)
    ops_by, notes_by = {}, {}
    if hasattr(b, "plan_ops"):
        proj = {"id": "<project-id>", "fields": {}}
        for src in sources:
            tip = rev(b, src.mirror)
            base = merge_base(b, wb, tip) if (wb and tip) else None
            mirror = {p: show(b, base, p) for p in ls(b, base, f"board/{src.repo}/")}
            mine = {
                p: t
                for p, t in files.items()
                if p.startswith(f"board/{src.repo}/") or (p.startswith("board/local/") and src.writer == "laptop:gh")
            }
            try:
                ops, manual, notes = b.plan_ops(src, mine, mirror, proj if src.project else None)
            except Exception as e:  # noqa: BLE001 -- a plan bug must not hide the view
                notes_by.setdefault("*", []).append(f"{src.name}: plan failed: {e}")
                continue
            for o in ops:
                ops_by.setdefault(o["card"], []).append({"why": o["why"], "gh": o["gh"]})
            for line in manual + notes:
                key = _label_path(line, src, files)
                notes_by.setdefault(key, []).append(line)

    paths = sorted(set(files) | set(by_path))
    if only:
        want = {_norm(p) for p in only}
        missing = want - set(paths)
        if missing:
            raise RuntimeError(f"no such card: {', '.join(sorted(missing))}")
    cards, refmap = [], {}
    for path in paths:
        text = files.get(path)
        card = parse(b, text) if text else None
        src, tip, base, merged, conf = by_path.get(path, (None, None, None, True, set()))
        tip_text = show(b, tip, path) if tip else None
        tip_card = parse(b, tip_text)
        shown = card or tip_card
        head = shown["head"] if shown else {}
        ref = head.get("Board", "")
        if ref.startswith("github:"):
            refmap[ref] = path
        if path.startswith("board/local/"):
            refmap["local:" + path[len("board/local/") : -3]] = path
            refmap["local:local/" + path[len("board/local/") : -3]] = path
        mark = seen["cards"].get(path)
        c = {
            "path": path,
            "ref": ref
            if ref.startswith("github:")
            else ("local:" + path[len("board/local/") : -3] if path.startswith("board/local/") else None),
            "source": src.name if src else None,
            "title": shown["title"] if shown else path,
            "type": head.get("Type", "task"),
            "status": head.get("Status"),
            "state": _state(head.get("Updated")),
            "unseen": mark is None,
            "uncommitted": path in dirty,
            "incoming": None,
            "outgoing": None,
            "pending": None,
            "edited": bool(mark and text is not None and mark.get("blob") != blob_sha(text)),
            "notes": notes_by.get(path, []),
            "_card": card,
            "_tip": tip_card,
        }
        # incoming: mirror since the seen mark
        if tip:
            since = (mark or {}).get("mirror")
            if since and not rev(b, since):
                since = None
            old_text = show(b, since, path) if since else None
            if tip_text != old_text:
                commits = log_since(b, since if since and is_ancestor(b, since, tip) else None, tip, path)
                old_card = parse(b, old_text)
                c["incoming"] = {
                    "since": since,
                    "commits": commits,
                    "fields": field_changes(old_card, tip_card) if old_card and tip_card else [],
                    "body": body_stat(old_card, tip_card),
                    "new": old_text is None,
                    "gone": tip_text is None,
                }
                if with_diff:
                    c["incoming"]["diff"] = udiff(old_text, tip_text, f"seen:{path}", f"mirror:{path}")
        # outgoing: workboard against the mirror as merged
        base_text = show(b, base, path) if base else None
        held = (head.get("Board") or "").startswith("held ")
        c["held"] = held
        if path.startswith("board/personal/"):
            pass  # personal cards never go upward: no outgoing
        elif text is not None and text != base_text:
            base_card = parse(b, base_text)
            c["outgoing"] = {
                "ops": ops_by.get(path, []),
                "fields": field_changes(base_card, card) if base_card else [],
                "body": body_stat(base_card, card),
                "new": base_text is None and not held,
                "held": held,
            }
            if with_diff:
                c["outgoing"]["diff"] = udiff(base_text, text, f"mirror:{path}", f"workboard:{path}")
        # pending: the tip is not merged and changed this card
        if tip and not merged and tip_text != base_text:
            c["pending"] = {"tip": tip, "base": base, "conflict": path in conf}
        cards.append(c)

    # parents and children
    by = {c["path"]: c for c in cards}
    for c in cards:
        c["parents"], c["children"] = [], []
    for c in cards:
        card = c["_card"] or c["_tip"]
        if not card:
            continue
        p = refmap.get(card["head"].get("Parent", ""))
        if p and p != c["path"] and p not in c["parents"]:
            c["parents"].append(p)
        for r, _how in getattr(b, "children_refs", _children_refs)(card):
            k = refmap.get(r)
            if k and k != c["path"]:
                if k not in c["children"]:
                    c["children"].append(k)
                if c["path"] not in by[k]["parents"]:
                    by[k]["parents"].append(c["path"])
    for c in cards:
        for p in c["parents"]:
            if c["path"] not in by[p]["children"]:
                by[p]["children"].append(c["path"])
    for c in cards:
        chain, cur, guard = [], c, {c["path"]}
        while cur["parents"]:
            nxt = by[cur["parents"][0]]
            if nxt["path"] in guard:
                break
            guard.add(nxt["path"])
            chain.append({"path": nxt["path"], "title": nxt["title"], "type": nxt["type"]})
            cur = nxt
        c["chain"] = list(reversed(chain))
        del c["_card"], c["_tip"]

    inbox, recorded = [], False
    for s in srcs:
        raw = show(b, s["tip"], f"board/{s['repo']}/inbox.json") if s["tip"] else None
        if raw is None:
            continue
        recorded = True
        for i in json.loads(raw):
            key = f"{s['repo']}#{i['number']}"
            upd = i.get("updated_at") or i.get("updatedAt")
            inbox.append(
                {
                    "key": key,
                    "repo": s["repo"],
                    "number": i["number"],
                    "title": i.get("title"),
                    "updated_at": upd,
                    "new": seen["inbox"].get(key) != upd,
                }
            )

    if only:
        cards = [c for c in cards if c["path"] in want]
    counts = {
        "cards": len(cards),
        "incoming": sum(1 for c in cards if c["incoming"]),
        "outgoing": sum(1 for c in cards if c["outgoing"]),
        "pending": sum(1 for c in cards if c["pending"]),
        "conflict": sum(1 for c in cards if c["pending"] and c["pending"]["conflict"]),
        "unseen": sum(1 for c in cards if c["unseen"]),
        "inbox_new": sum(1 for i in inbox if i["new"]),
    }
    return {
        "version": VERSION,
        "workboard": wb,
        "seen_file": str(seen_path()),
        "sources": srcs,
        "counts": counts,
        "cards": cards,
        "inbox": {"recorded": recorded, "items": inbox},
        "notes": notes_by.get("*", []),
    }


def _norm(p: str) -> str:
    p = p.removeprefix("./")
    return p if p.startswith("board/") else "board/" + p


def _label_path(line, src, files):
    m = re.match(r"#(\d+):", line)
    if m:
        for p in files:
            if p.startswith(f"board/{src.repo}/issue-{m.group(1)}--"):
                return p
    m = re.match(r"(local/[\w.-]+):", line)
    if m:
        return f"board/{m.group(1)}.md"
    return "*"


# ---------------------------------------------------------------- output


def markers(c) -> str:
    return "".join(
        [
            "!" if c["pending"] and c["pending"]["conflict"] else ("~" if c["pending"] else " "),
            "↓" if c["incoming"] else " ",
            "↑" if c["outgoing"] else " ",
            "•" if c["unseen"] else ("✎" if c["edited"] else " "),
        ]
    )


def print_human(rep, with_diff=False):
    k = rep["counts"]
    print(
        f"# board changes: {k['cards']} cards; incoming {k['incoming']}, outgoing {k['outgoing']}, "
        f"pending {k['pending']} ({k['conflict']} conflict), unseen {k['unseen']}, inbox new {k['inbox_new']}"
    )
    print("# markers: ! conflict  ~ pending merge  ↓ incoming  ↑ outgoing  • unseen  ✎ edited since seen\n")
    by = {c["path"]: c for c in rep["cards"]}
    roots = [c for c in rep["cards"] if not any(p in by for p in c["parents"])]
    order = {"project": 0, "component": 1, "epic": 2}
    roots.sort(key=lambda c: (order.get(c["type"], 3), c["path"]))
    done = set()

    def line(c, depth):
        again = c["path"] in done
        st = c["status"] or c["state"] or "-"
        print(
            f"{markers(c)} {'  ' * depth}{c['type']}: {c['title'][:60]}  [{st}]  {c['path'].split('/')[-1]}"
            + ("  (above)" if again else "")
        )
        if again:
            return
        done.add(c["path"])
        detail(c, depth, with_diff)
        for k_ in c["children"]:
            if k_ in by:
                line(by[k_], depth + 1)

    for c in roots:
        line(c, 0)
    inbox = rep["inbox"]
    if not inbox["recorded"]:
        print("\ninbox: not recorded by the pull (no board/<repo>/inbox.json on any mirror)")
    else:
        new = [i for i in inbox["items"] if i["new"]]
        print(f"\ninbox: {len(new)} new of {len(inbox['items'])}")
        for i in new:
            print(f"  • {i['key']} {(i['title'] or '')[:70]}  (updated {(i['updated_at'] or '')[:10]})")
    for n in rep["notes"]:
        print(f"note: {n}")


def _short(v, n=40):
    v = v or "-"
    return v if len(v) <= n else v[: n - 1] + "…"


def detail(c, depth, with_diff):
    pad = " " * 5 + "  " * depth + "  "
    if c["pending"]:
        print(
            f"{pad}{'conflict' if c['pending']['conflict'] else 'pending'}: mirror {c['pending']['tip'][:7]} not merged"
        )
    for side in ("incoming", "outgoing"):
        ch = c[side]
        if not ch:
            continue
        fs = ", ".join(f"{f['name']} {_short(f['old'])} -> {_short(f['new'])}" for f in ch["fields"])
        what = (
            "held (not created until it is set to new)"
            if ch.get("held")
            else "new"
            if ch.get("new")
            else ("gone" if ch.get("gone") else f"+{ch['body']['added']}/-{ch['body']['removed']}")
        )
        print(f"{pad}{side}: {what}{'; ' + fs if fs else ''}")
        for o in ch.get("ops", []):
            print(f"{pad}  op: {o['why']}")
        if with_diff and ch.get("diff"):
            for dl in ch["diff"].splitlines():
                print(f"{pad}  {dl}")
    for n in c["notes"]:
        print(f"{pad}note: {n}")


# ---------------------------------------------------------------- commands


def add_parsers(sub):
    s = sub.add_parser("changes", help="per card: incoming, outgoing, pending, unseen (offline)")
    s.add_argument("--json", action="store_true")
    s.add_argument("--card", action="append", default=[], help="only this card (path under board/; repeatable)")
    s.add_argument("--diff", action="store_true", help="include the unified diffs")
    s.add_argument("--sources", type=Path, default=None)
    s = sub.add_parser("seen", help="mark cards (and the inbox) seen as of now")
    s.add_argument("--card", action="append", default=[])
    s.add_argument("--all", action="store_true")
    s.add_argument("--inbox", action="store_true")
    s.add_argument("--sources", type=Path, default=None)


def run(b, a) -> int:
    sources = b.load_sources(a.sources)
    if a.cmd == "changes":
        rep = collect(b, sources, a.card, a.diff)
        if a.json:
            print(json.dumps(rep, indent=1))
        else:
            print_human(rep, a.diff)
        return 0
    if not (a.card or a.all or a.inbox):
        raise RuntimeError("seen: name --card PATH, --all or --inbox")
    rep = collect(b, sources, a.card if not a.all else ())
    seen = load_seen()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tips = {s["name"]: s["tip"] for s in rep["sources"]}
    marked = 0
    if a.card or a.all:
        for c in rep["cards"]:
            p = b.WORKTREE / c["path"]
            seen["cards"][c["path"]] = {
                "mirror": tips.get(c["source"]),
                "blob": blob_sha(p.read_text()) if p.exists() else None,
                "at": now,
            }
            marked += 1
    if a.inbox:
        for i in rep["inbox"]["items"]:
            seen["inbox"][i["key"]] = i["updated_at"]
    save_seen(seen)
    print(f"seen: {marked} card(s){', inbox' if a.inbox else ''} -> {seen_path()}")
    return 0
