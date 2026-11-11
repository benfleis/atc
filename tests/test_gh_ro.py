#!/usr/bin/env -S python3 -I
"""Offline test of bin/gh-ro: the write guard, the token file, redirects, pagination, askpass.

No network: the HTTP transport is replaced by a fake. Run: python3 tests/test_gh_ro.py
"""

import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

GH_RO = Path(__file__).resolve().parent.parent / "bin" / "gh-ro"

TMP = Path(tempfile.mkdtemp(prefix="gh-ro-test-"))
os.environ["ATC_STATE_DIR"] = str(TMP / "state")
os.environ["GH_RO_TOKEN_FILE"] = str(TMP / "token")

loader = importlib.machinery.SourceFileLoader("gh_ro", str(GH_RO))
spec = importlib.util.spec_from_loader("gh_ro", loader)
g = importlib.util.module_from_spec(spec)
loader.exec_module(g)

FAILS = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def refused(fn, *a):
    try:
        fn(*a)
    except g.Refused:
        return True
    return False


class Fake:
    """Records requests; answers from a list of (status, headers, body) or a callable."""

    def __init__(self, answers):
        self.answers, self.seen = list(answers), []

    def __call__(self, method, url, headers, body):
        self.seen.append((method, url, headers, body))
        a = self.answers.pop(0) if self.answers else (200, {}, b"{}")
        status, h, b = a
        return status, h, b if isinstance(b, bytes) else json.dumps(b).encode()


def run(argv, answers=()):
    fake = Fake(answers)
    g.transport = fake
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = g.main(argv)
    return code, out.getvalue(), err.getvalue(), fake


def main():
    tok = TMP / "token"

    # -- token file
    check("no token file: refused", run(["whoami"])[0] == 2)
    tok.write_text("ghp_test\n")
    tok.chmod(0o644)
    code, _, err, fake = run(["whoami"])
    check("token mode 644: refused, nothing sent", code == 2 and "chmod 600" in err and not fake.seen)
    tok.chmod(0o600)
    os.environ["GH_TOKEN"] = "ghp_from_env"
    code, out, _, fake = run(["whoami"], [(200, {"X-OAuth-Scopes": "repo, read:org"}, {"login": "me"})])
    check("whoami reads the file, not GH_TOKEN", code == 0 and fake.seen[0][2]["Authorization"] == "Bearer ghp_test")
    check("whoami prints login and scopes", json.loads(out) == {"login": "me", "scopes": ["repo", "read:org"]})

    # -- the method/host guard
    check("GET api.github.com allowed", not refused(g.check_request, "GET", "https://api.github.com/user", None))
    for m in ("POST", "PATCH", "PUT", "DELETE"):
        check(f"{m} /repos/... refused", refused(g.check_request, m, "https://api.github.com/repos/a/b/issues", b"{}"))
    check(
        "POST /graphql?x refused",
        refused(g.check_request, "POST", "https://api.github.com/graphql?x=1", b'{"query":"{a}"}'),
    )
    check("other host refused", refused(g.check_request, "GET", "https://evil.example/user", None))
    check("http refused", refused(g.check_request, "GET", "http://api.github.com/user", None))
    check("userinfo refused", refused(g.check_request, "GET", "https://x@api.github.com/user", None))
    check("GET with a body refused", refused(g.check_request, "GET", "https://api.github.com/user", b"x"))
    check("api_url refuses a URL", refused(g.api_url, "https://evil.example/x"))
    check("api_url refuses //host", refused(g.api_url, "//evil.example/x"))
    check(
        "graphql payload with extra keys refused",
        refused(g.check_request, "POST", "https://api.github.com/graphql", b'{"query":"{a}","operationName":"x"}'),
    )

    # -- GraphQL documents
    ok_docs = [
        "{ viewer { login } }",
        "query { viewer { login } }",
        "query Q($n: Int = 3) { viewer { login } }",
        'query { search(query: "mutation is a word here", type: ISSUE, first: 1) { issueCount } }',
        "query { a { ...F } } fragment F on User { login }",
        g.PROJECT_ITEMS,
    ]
    for d in ok_docs:
        check(f"graphql allowed: {d.strip()[:40]!r}", not refused(g.check_graphql, d))
    bad_docs = [
        'mutation { addComment(input: {subjectId: "x", body: "y"}) { clientMutationId } }',
        "subscription { x }",
        "query { a } mutation M { b }",
        "  mutation{x}",
        "# mutation commented out\n{ a }",
        "query { a",
        "Mutation { a }",
        "foo { a }",
    ]
    for d in bad_docs:
        check(f"graphql refused: {d.strip()[:40]!r}", refused(g.check_graphql, d))

    check("empty graphql document refused", refused(g.check_graphql, "  # nothing\n"))

    dfile = TMP / "m.graphql"
    dfile.write_text('mutation { closeIssue(input: {issueId: "x"}) { clientMutationId } }')
    code, _, err, fake = run(["graphql", str(dfile)])
    check("graphql FILE with a mutation: exit 2, nothing sent", code == 2 and not fake.seen)
    dfile.write_text("query($o: String!) { organization(login: $o) { login } }")
    code, out, _, fake = run(
        ["graphql", str(dfile), "-F", "o=duckdblabs"], [(200, {}, {"data": {"organization": {"login": "duckdblabs"}}})]
    )
    sent = json.loads(fake.seen[0][3])
    check(
        "graphql query sent as POST /graphql with variables",
        code == 0 and fake.seen[0][0] == "POST" and sent["variables"] == {"o": "duckdblabs"},
    )

    # -- redirects
    code, out, _, fake = run(
        ["issue", "a/b", "1"],
        [(301, {"Location": "https://api.github.com/repositories/9/issues/1"}, b""), (200, {}, {"number": 1})],
    )
    check("same-host redirect followed for GET", code == 0 and json.loads(out)["number"] == 1 and len(fake.seen) == 2)
    code, _, err, fake = run(["issue", "a/b", "1"], [(302, {"Location": "https://evil.example/steal"}, b"")])
    check("cross-host redirect refused, not requested", code == 2 and len(fake.seen) == 1)

    # -- pagination
    page2 = "https://api.github.com/repositories/9/issues/1/comments?page=2"
    code, out, _, fake = run(
        ["comments", "a/b", "1"],
        [(200, {"Link": f'<{page2}>; rel="next"'}, [{"id": 1}]), (200, {}, [{"id": 2}])],
    )
    check("comments follow rel=next", code == 0 and [c["id"] for c in json.loads(out)] == [1, 2])
    code, _, _, fake = run(
        ["comments", "a/b", "1"], [(200, {"Link": '<https://evil.example/p2>; rel="next"'}, [{"id": 1}])]
    )
    check("rel=next to another host refused", code == 2)

    # -- argument checks
    check("bad OWNER/REPO refused", run(["issue", "a/b/../c", "1"])[0] == 2)
    code, _, err, _ = run(["issue", "a/b", "1"], [(404, {}, b'{"message":"Not Found"}')])
    check("HTTP 404 is exit 1 with the message", code == 1 and "404" in err)

    # -- search and project-items
    code, out, _, fake = run(["search", "involves:me", "--max", "1"], [(200, {}, {"items": [{"n": 1}, {"n": 2}]})])
    check(
        "search GETs /search/issues, honours --max",
        code == 0 and len(json.loads(out)) == 1 and fake.seen[0][0] == "GET",
    )
    item = {
        "id": "I1",
        "type": "ISSUE",
        "updatedAt": "t",
        "content": {"number": 5},
        "fieldValues": {
            "nodes": [
                {"name": "In Progress", "field": {"name": "Status"}},
                {"milestone": {"title": "v2.0.2"}, "field": {"name": "Milestone"}},
                {"__typename": "ProjectV2ItemFieldLabelValue"},
            ]
        },
    }
    proj = {
        "data": {
            "organization": {
                "projectV2": {
                    "title": "E",
                    "items": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [item]},
                }
            }
        }
    }
    code, out, _, fake = run(["project-items", "duckdblabs", "43"], [(200, {}, proj)])
    got = json.loads(out)
    check(
        "project-items flattens fields",
        code == 0 and got[0]["fields"] == {"Status": "In Progress", "Milestone": "v2.0.2"},
    )

    # -- log: no token in it
    logtext = (TMP / "state" / "gh-ro.log").read_text()
    check("log written, without the token", "GET https://api.github.com/user" in logtext and "ghp_test" not in logtext)

    # -- askpass (as git calls it: a separate process)
    env = {**os.environ, g.ASKPASS_ENV: "ghp_test"}
    r = subprocess.run(
        [str(GH_RO), "Password for 'https://x-access-token@github.com': "],
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    check("askpass answers github.com with the token", r.returncode == 0 and r.stdout.strip() == "ghp_test")
    r = subprocess.run(
        check=False, args=[str(GH_RO), "Username for 'https://github.com': "], env=env, capture_output=True, text=True
    )
    check("askpass username", r.stdout.strip() == "x-access-token")
    r = subprocess.run(
        check=False, args=[str(GH_RO), "Password for 'https://evil.example': "], env=env, capture_output=True, text=True
    )
    check("askpass refuses other hosts", r.returncode != 0 and "ghp_test" not in r.stdout)

    # -- fetch: refuses a bad repo before running git
    check("fetch bad repo refused", run(["fetch", "a/../b", str(TMP / "m.git")])[0] == 2)

    print(f"\n{len(FAILS)} failed" if FAILS else "\nall ok")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
