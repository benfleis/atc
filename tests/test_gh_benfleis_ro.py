#!/usr/bin/env -S python3 -I
"""Offline test of bin/gh-benfleis-ro: the write guard (boards above all), the token file,
redirects, pagination, whoami's write warning. No network: the transport is a fake.

Run: python3 tests/test_gh_benfleis_ro.py
"""

import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent / "bin" / "gh-benfleis-ro"

TMP = Path(tempfile.mkdtemp(prefix="gh-benfleis-ro-test-"))
os.environ["ATC_STATE_DIR"] = str(TMP / "state")
os.environ["GH_BENFLEIS_RO_TOKEN_FILE"] = str(TMP / "token")
os.environ["GH_TOKEN"] = "ghp_from_env_must_not_be_used"
os.environ["GITHUB_TOKEN"] = "ghp_from_env_must_not_be_used"

loader = importlib.machinery.SourceFileLoader("gh_benfleis_ro", str(TOOL))
spec = importlib.util.spec_from_loader("gh_benfleis_ro", loader)
g = importlib.util.module_from_spec(spec)
loader.exec_module(g)

FAILS, COUNT = [], [0]
GQL = "https://api.github.com/graphql"

# ProjectV2 (board) mutations of the GitHub GraphQL API, plus some generic writes.
BOARD_MUTATIONS = [
    "addProjectV2ItemById",
    "addProjectV2DraftIssue",
    "updateProjectV2ItemFieldValue",
    "updateProjectV2ItemPosition",
    "updateProjectV2",
    "updateProjectV2Field",
    "updateProjectV2DraftIssue",
    "updateProjectV2Collaborators",
    "updateProjectV2StatusUpdate",
    "deleteProjectV2Item",
    "deleteProjectV2",
    "deleteProjectV2Field",
    "deleteProjectV2Workflow",
    "deleteProjectV2StatusUpdate",
    "archiveProjectV2Item",
    "unarchiveProjectV2Item",
    "clearProjectV2ItemFieldValue",
    "createProjectV2",
    "createProjectV2Field",
    "createProjectV2StatusUpdate",
    "copyProjectV2",
    "linkProjectV2ToRepository",
    "linkProjectV2ToTeam",
    "unlinkProjectV2FromRepository",
    "unlinkProjectV2FromTeam",
    "markProjectV2AsTemplate",
    "unmarkProjectV2AsTemplate",
    "convertProjectV2DraftIssueItemToIssue",
]
OTHER_MUTATIONS = [
    "addComment",
    "updateIssue",
    "closeIssue",
    "reopenIssue",
    "deleteIssue",
    "addSubIssue",
    "removeSubIssue",
    "addLabelsToLabelable",
    "updateIssueComment",
    "transferIssue",
    "pinIssue",
    "lockLockable",
    "setIssueFieldValue",
]


def check(name, cond):
    COUNT[0] += 1
    if not cond:
        print("FAIL " + name)
        FAILS.append(name)


def refused(fn, *a):
    try:
        fn(*a)
    except g.Refused:
        return True
    return False


class Fake:
    def __init__(self, answers):
        self.answers, self.seen = list(answers), []

    def __call__(self, method, url, headers, body):
        self.seen.append((method, url, headers, body))
        status, h, b = self.answers.pop(0) if self.answers else (200, {}, b"{}")
        return status, h, b if isinstance(b, bytes) else json.dumps(b).encode()


def run(argv, answers=()):
    fake = Fake(answers)
    g.transport = fake
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = g.main(argv)
    return code, out.getvalue(), err.getvalue(), fake


def gql_body(query, variables=None, **extra):
    return json.dumps({"query": query, "variables": variables or {}, **extra}).encode()


def main():
    tok = TMP / "token"

    # -- token file
    check("no token file: refused", run(["whoami"])[0] == 2)
    tok.write_text("ghp_test\n")
    tok.chmod(0o644)
    code, _, err, fake = run(["whoami"])
    check("token mode 644: refused, nothing sent", code == 2 and "chmod 600" in err and not fake.seen)
    tok.chmod(0o600)
    code, out, err, fake = run(["whoami"], [(200, {"X-OAuth-Scopes": "read:org, read:project"}, {"login": "me"})])
    check("whoami uses the file, not GH_TOKEN/GITHUB_TOKEN", fake.seen[0][2]["Authorization"] == "Bearer ghp_test")
    check("read-only scopes: no warning", code == 0 and "WARNING" not in err and json.loads(out)["write_scopes"] == [])
    code, out, err, _ = run(["whoami"], [(200, {"X-OAuth-Scopes": "repo, read:org, project"}, {"login": "me"})])
    check("write scopes: loud warning naming them", "WARNING" in err and "repo" in err and "project" in err)
    check("write scopes listed in output", json.loads(out)["write_scopes"] == ["repo", "project"])
    code, out, err, _ = run(["whoami"], [(200, {}, {"login": "me"})])
    check("no scopes header: fine-grained note", code == 0 and "fine-grained" in err)
    tok.write_text("ghp_test\n")  # token re-read on each call
    tok2 = TMP / "token-link"
    tok2.symlink_to(tok)
    os.environ["GH_BENFLEIS_RO_TOKEN_FILE"] = str(tok2)
    g.TOKEN_FILE = tok2
    check(
        "token path through a symlink to a 0600 file still works", run(["whoami"], [(200, {}, {"login": "me"})])[0] == 0
    )
    g.TOKEN_FILE = tok

    # -- default token path: $XDG_STATE_HOME/gh-benfleis-ro/token, else ~/.local/state/...
    saved = {k: os.environ.pop(k, None) for k in ("GH_BENFLEIS_RO_TOKEN_FILE", "XDG_STATE_HOME")}
    for xdg, want in (
        (str(TMP / "xs"), TMP / "xs" / "gh-benfleis-ro" / "token"),
        (None, Path.home() / ".local" / "state" / "gh-benfleis-ro" / "token"),
    ):
        if xdg:
            os.environ["XDG_STATE_HOME"] = xdg
        else:
            os.environ.pop("XDG_STATE_HOME", None)
        m = importlib.util.module_from_spec(importlib.util.spec_from_loader("gh_benfleis_ro", loader))
        loader.exec_module(m)
        check(f"default token file {want}", m.TOKEN_FILE == want)
    check("default never under ~/.config", ".config" not in str(m.TOKEN_FILE))
    for k, v in saved.items():
        if v is not None:
            os.environ[k] = v

    # -- one guard, several accounts: the name (a symlink) picks the token file and the log
    st = TMP / "xs2"
    (st / "gh-bot").mkdir(parents=True)
    (st / "gh-bot" / "token").write_text("ghp_bot\n")
    (st / "gh-bot" / "token").chmod(0o600)
    link = TMP / "gh-bot-ro"
    link.symlink_to(TOOL)
    env = {k: v for k, v in os.environ.items() if not k.endswith("_TOKEN_FILE")}
    env.update({"XDG_STATE_HOME": str(st), "ATC_STATE_DIR": str(TMP / "state2")})
    r = __import__("subprocess").run(
        [
            sys.executable,
            "-I",
            "-c",
            (
                "import importlib.machinery as m, importlib.util as u, sys;"
                f"l=m.SourceFileLoader('x', {str(link)!r}); mod=u.module_from_spec(u.spec_from_loader('x', l));"
                "l.exec_module(mod); print(mod.NAME, mod.TOKEN_ENV, mod.TOKEN_FILE)"
            ),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    check(
        "symlink name gh-bot-ro: own name, env var, shared token file",
        r.stdout.split() == ["gh-bot-ro", "GH_BOT_RO_TOKEN_FILE", str(st / "gh-bot" / "token")],
    )

    # -- source: no subprocess, no env token
    src = TOOL.read_text()
    check(
        "no subprocess / exec in the tool", "subprocess" not in src and "os.exec" not in src and "os.system" not in src
    )
    check("never reads GH_TOKEN/GITHUB_TOKEN", 'environ.get("GH_TOKEN' not in src and 'environ["GH_TOKEN' not in src)
    check("removed verbs are gone", all(v not in src for v in ('"fetch"', '"graphql"', 'add_parser("get")')))

    # -- REST methods
    for m in ("POST", "PATCH", "PUT", "DELETE", "HEAD", "OPTIONS"):
        check(
            f"{m} /repos/.../issues refused",
            refused(g.check_request, m, "https://api.github.com/repos/a/b/issues/1", b"{}"),
        )
    for path in (
        "/orgs/duckdblabs/projectsV2/43",
        "/orgs/duckdblabs/projects",
        "/projects/columns/1",
        "/users/me/projectsV2/3/items",
        "/ORGS/duckdblabs/Projects",
    ):
        for m in ("POST", "PATCH", "PUT", "DELETE"):
            check(f"{m} {path} refused", refused(g.check_request, m, "https://api.github.com" + path, b"{}"))
    check(
        "POST %2fgraphql-encoded project path refused",
        refused(g.check_request, "POST", "https://api.github.com/orgs/x/projects%2F1", b"{}"),
    )
    check(
        "GET a project path is allowed",
        not refused(g.check_request, "GET", "https://api.github.com/orgs/duckdblabs/projectsV2/43", None),
    )
    check("GET with a body refused", refused(g.check_request, "GET", "https://api.github.com/user", b"x"))
    check("other host refused", refused(g.check_request, "GET", "https://evil.example/user", None))
    check("http refused", refused(g.check_request, "GET", "http://api.github.com/user", None))
    check("userinfo refused", refused(g.check_request, "GET", "https://x:y@api.github.com/user", None))
    check("port refused", refused(g.check_request, "GET", "https://api.github.com:8443/user", None))

    # -- GraphQL: only built-ins
    for name, q in g.BUILTIN_QUERIES.items():
        check(f"built-in {name} passes the parsed check", not refused(g.check_graphql, q))
        check(
            f"built-in {name} passes check_request",
            not refused(g.check_request, "POST", GQL, gql_body(q, {"org": "o", "n": 1})),
        )
    harmless = "query { viewer { login } }"
    check("a harmless free query is refused (not built-in)", refused(g.check_request, "POST", GQL, gql_body(harmless)))
    check("POST /graphql?x refused", refused(g.check_request, "POST", GQL + "?x=1", gql_body(g.PROJECT_FIELDS)))
    check(
        "batched payload refused",
        refused(g.check_request, "POST", GQL, json.dumps([{"query": g.PROJECT_FIELDS}]).encode()),
    )
    check("operationName refused", refused(g.check_request, "POST", GQL, gql_body(g.PROJECT_FIELDS, operationName="x")))
    check(
        "extensions/persisted query refused",
        refused(g.check_request, "POST", GQL, gql_body(g.PROJECT_FIELDS, extensions={"persistedQuery": {}})),
    )
    check("non-JSON payload refused", refused(g.check_request, "POST", GQL, b"mutation{x}"))
    check(
        "unknown variable refused",
        refused(g.check_request, "POST", GQL, gql_body(g.PROJECT_FIELDS, {"input": {"x": 1}})),
    )
    check(
        "object variable refused", refused(g.check_request, "POST", GQL, gql_body(g.PROJECT_FIELDS, {"org": {"a": 1}}))
    )
    check(
        "bool as int variable refused", refused(g.check_request, "POST", GQL, gql_body(g.PROJECT_FIELDS, {"n": True}))
    )
    check(
        "built-in + appended mutation refused",
        refused(
            g.check_request,
            "POST",
            GQL,
            gql_body(g.PROJECT_FIELDS + "\nmutation { deleteProjectV2Item(input:{}) { clientMutationId } }"),
        ),
    )

    # -- every board / write mutation, in every disguise: refused by the request gate and the parsed check
    def disguises(m):
        inp = '(input: {projectId: "P", itemId: "I"})'
        sel = "{ clientMutationId }"
        return {
            "plain": f"mutation {{ {m}{inp} {sel} }}",
            "named": f"mutation M {{ {m}{inp} {sel} }}",
            "alias": f"mutation {{ ok: {m}{inp} {sel} }}",
            "upper": f"MUTATION {{ {m}{inp} {sel} }}",
            "in query": f"query {{ {m}{inp} {sel} }}",
            "alias in query": f"query {{ viewer: {m}{inp} {sel} }}",
            "anon": f"{{ {m}{inp} {sel} }}",
            "after comment": f"# just a query\nmutation {{ {m}{inp} {sel} }}",
            "comment hides keyword": f"query #\n{{ {m}{inp} {sel} }}",
            "string trick": f'query {{ a(x: "\\"") }} mutation {{ {m}{inp} {sel} }}',
            "block string": f'query {{ a(x: """ }} """) }} mutation {{ {m}{inp} {sel} }}',
            "batched": f"query {{ a }} mutation {{ {m}{inp} {sel} }}",
            "fragment": f"fragment F on Mutation {{ {m}{inp} {sel} }} query {{ ...F }}",
        }

    for m in BOARD_MUTATIONS + OTHER_MUTATIONS:
        for how, doc in disguises(m).items():
            check(f"{m} ({how}) refused by check_request", refused(g.check_request, "POST", GQL, gql_body(doc)))
            check(f"{m} ({how}) refused by check_graphql", refused(g.check_graphql, doc))
    # a JSON-encoded unicode escape still decodes to the same text the gate sees
    esc = json.dumps({"query": "mutation { addProjectV2ItemById(input:{}) { item { id } } }"}).replace(
        "m", "\\u006d", 1
    )
    check("unicode-escaped mutation in JSON refused", refused(g.check_request, "POST", GQL, esc.encode()))

    # -- the verbs send only GET and built-in POSTs
    proj = {
        "data": {
            "organization": {
                "projectV2": {
                    "title": "E",
                    "items": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [
                            {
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
                        ],
                    },
                }
            }
        }
    }
    code, out, _, fake = run(["project-items", "duckdblabs", "43"], [(200, {}, proj)])
    sent = json.loads(fake.seen[0][3])
    check(
        "project-items: one POST with the built-in query",
        code == 0 and fake.seen[0][0] == "POST" and sent["query"] == g.PROJECT_ITEMS,
    )
    check(
        "project-items flattens fields",
        json.loads(out)[0]["fields"] == {"Status": "In Progress", "Milestone": "v2.0.2"},
    )
    code, out, _, fake = run(
        ["project-fields", "duckdblabs", "43"], [(200, {}, {"data": {"organization": {"projectV2": {"title": "E"}}}})]
    )
    check("project-fields: built-in query", code == 0 and json.loads(fake.seen[0][3])["query"] == g.PROJECT_FIELDS)
    code, _, err, _ = run(["project-items", "duck labs", "43"])
    check("bad org refused", code == 2)
    code, _, err, _ = run(
        ["project-items", "duckdblabs", "43"], [(200, {}, {"data": {"organization": {"projectV2": None}}})]
    )
    check("invisible project: exit 1", code == 1 and "not visible" in err)
    iss = {
        "data": {
            "repository": {
                "issue": {
                    "number": 7,
                    "title": "T",
                    "assignees": {"nodes": [{"login": "benfleis"}]},
                    "labels": {"nodes": [{"name": "x"}]},
                    "subIssues": {"nodes": [{"number": 8, "assignees": {"nodes": []}}]},
                    "projectItems": {
                        "nodes": [
                            {
                                "project": {"number": 43, "title": "Engineering", "owner": {"login": "duckdblabs"}},
                                "fieldValues": {"nodes": [{"name": "Owned", "field": {"name": "Status"}}]},
                            }
                        ]
                    },
                }
            }
        }
    }
    code, out, _, fake = run(["issue-fields", "duckdblabs/duckdb-internal", "7"], [(200, {}, iss)])
    sent = json.loads(fake.seen[0][3])
    got = json.loads(out)
    check(
        "issue-fields: built-in query, owner/repo/number vars",
        code == 0
        and sent["query"] == g.ISSUE_FIELDS
        and sent["variables"] == {"owner": "duckdblabs", "repo": "duckdb-internal", "number": 7},
    )
    check(
        "issue-fields flattens projects and people",
        got["projects"][0]["fields"] == {"Status": "Owned"}
        and got["assignees"] == ["benfleis"]
        and got["subIssues"][0]["assignees"] == [],
    )
    code, _, err, _ = run(["issue-fields", "a/b", "1"], [(200, {}, {"data": {"repository": {"issue": None}}})])
    check("issue-fields: invisible issue exit 1", code == 1 and "not visible" in err)
    check("issue-fields bad repo refused", run(["issue-fields", "a", "1"])[0] == 2)
    for verb in ("issue", "comments", "sub-issues"):
        code, _, _, fake = run(
            [verb, "duckdblabs/duckdb-internal", "7"], [(200, {}, [] if verb != "issue" else {"n": 7})]
        )
        check(f"{verb}: GET only", code == 0 and all(s[0] == "GET" for s in fake.seen))
    check("bad OWNER/REPO refused", run(["issue", "a/..", "1"])[0] == 2)
    code, out, _, fake = run(["search", "involves:me", "--max", "1"], [(200, {}, {"items": [{"n": 1}, {"n": 2}]})])
    check("search: GET, honours --max", code == 0 and len(json.loads(out)) == 1 and fake.seen[0][0] == "GET")
    for removed in (["get", "user"], ["graphql", "-"], ["fetch", "a/b", "/tmp/x"]):
        try:
            with redirect_stderr(io.StringIO()):
                g.main(removed)
            ok = False
        except SystemExit as e:
            ok = e.code == 2
        check(f"removed verb {removed[0]} not accepted", ok)
    headers_sent = fake.seen[0][2]
    check("no method-override header sent", not any("override" in k.lower() for k in headers_sent))

    # -- redirects
    code, out, _, fake = run(
        ["issue", "a/b", "1"],
        [(301, {"Location": "https://api.github.com/repositories/9/issues/1"}, b""), (200, {}, {"number": 1})],
    )
    check("same-host redirect followed for GET", code == 0 and len(fake.seen) == 2 and fake.seen[1][0] == "GET")
    code, _, _, fake = run(["issue", "a/b", "1"], [(302, {"Location": "https://evil.example/steal"}, b"")])
    check("cross-host redirect refused, not requested", code == 2 and len(fake.seen) == 1)
    code, _, _, fake = run(
        ["project-items", "duckdblabs", "43"], [(307, {"Location": "https://api.github.com/graphql"}, b"")]
    )
    check("redirect of a POST refused (no replay)", code == 2 and len(fake.seen) == 1)
    code, _, _, fake = run(["issue", "a/b", "1"], [(301, {"Location": "/r"}, b"")] * 5)
    check("redirect loop stops", code == 2 and len(fake.seen) == 4)

    # -- pagination
    p2 = "https://api.github.com/repositories/9/issues/1/comments?page=2"
    code, out, _, _ = run(
        ["comments", "a/b", "1"], [(200, {"Link": f'<{p2}>; rel="next"'}, [{"id": 1}]), (200, {}, [{"id": 2}])]
    )
    check("comments follow rel=next", code == 0 and [c["id"] for c in json.loads(out)] == [1, 2])
    code, _, _, _ = run(
        ["comments", "a/b", "1"], [(200, {"Link": '<https://evil.example/p2>; rel="next"'}, [{"id": 1}])]
    )
    check("rel=next to another host refused", code == 2)

    # -- errors, log
    code, _, err, _ = run(["issue", "a/b", "1"], [(404, {}, b'{"message":"Not Found"}')])
    check("HTTP 404: exit 1 with the message", code == 1 and "404" in err)
    logtext = (TMP / "state" / "gh-benfleis-ro.log").read_text()
    check("log written, without the token", "GET https://api.github.com/user" in logtext and "ghp_test" not in logtext)

    print(f"{COUNT[0]} checks, {len(FAILS)} failed" if FAILS else f"{COUNT[0]} checks, all ok")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
