# gh-benfleis-ro: read the owner's board with his token, never write

`bin/gh-benfleis-ro` lets agents on the box read the owner's work board
(an org ProjectV2, `<org>/projects/<N>`) and its items' issues with the owner's token, for the
workflow's inbound pull (`state/tasks/atc/workflow-design/DESIGN.md` §7). The token may
carry write scopes for now, until a read-only one replaces it. **Writing to the
boards is strictly forbidden** (owner, 2026-11-13); the tool refuses every write.

It replaces `gh-ro` (64192fa), retired without a symlink: it was never installed, and
its token path and verbs differ.

## Verbs

| verb | request |
| --- | --- |
| `whoami` | `GET /user`; prints the scopes, warns on stderr if any can write |
| `project-fields ORG N` | built-in GraphQL query: fields and options |
| `project-items ORG N [--max N]` | built-in GraphQL query: items, content, field values |
| `issue OWNER/REPO N` | `GET /repos/OWNER/REPO/issues/N` |
| `comments OWNER/REPO N` | `GET .../issues/N/comments`, all pages |
| `sub-issues OWNER/REPO N` | `GET .../issues/N/sub_issues`, all pages |
| `search QUERY [--max N]` | `GET /search/issues` (mentions inbox: `involves:benfleis ...`) |

Dropped from `gh-ro`: generic `get PATH`, free `graphql FILE` and `fetch` (git with
the owner's token). A new read is a new verb with a fixed request, reviewed like code.

## What is refused (defence in depth)

1. **No free requests.** Every request is built from a verb. The only GraphQL documents
   sent are the built-in query strings, matched exactly; no free query, batching,
   `operationName` or `extensions`; variables only `org` (string), `n` (int), `after`.
2. **Gate before every send:** `GET`, or `POST /graphql` with a built-in document that
   also passes a parsed check: no `mutation` / `subscription` (any case, comments
   included), no mutation-like field name (`addProjectV2ItemById`,
   `updateProjectV2ItemFieldValue`, `deleteProjectV2Item`, `archiveProjectV2Item`,
   `clearProjectV2ItemFieldValue`, `addComment`, `closeIssue`, ...), top level only
   `query` / `fragment`.
3. **Board REST paths** (`/orgs/*/projects*`, `/users/*/projects*`, `/projects/*`):
   anything but `GET` refused by name, before the general rule.
4. Host `api.github.com` only (https, port 443, no userinfo); redirects only for `GET`,
   only to that host, at most 3; a redirected `POST` is never replayed; pagination links
   checked the same way. No method-override headers.
5. **Token:** only from `$GH_BENFLEIS_RO_TOKEN_FILE` (default
   `~/.local/state/gh-benfleis-ro/token`, via `$XDG_STATE_HOME`), read on each call; a regular file, mode 0600, owned
   by the user. `GH_TOKEN` / `GITHUB_TOKEN` are never read; no `gh`, `git` or other
   process is started.
6. Log: `$ATC_STATE_DIR/gh-benfleis-ro.log` (time, verb, method, URL, status; no token).

Exit 0 ok, 1 HTTP/other error, 2 refused.

**Not a security boundary:** agents run as the same user as the token file and can read
it. The tool stops accidents (a stray write, a script bug), not an agent that goes
looking. The boundary is the token: replace it with a read-only one (fine-grained, or an
account with Read role). `whoami` shows when that has happened.

## Install (owner, on atc-box-1 as `atc`; 2 min)

The M2 gate of the cutover ("no owner-level secret on NEW") gets an exception for this
token: the owner's, made knowingly. Record it in `dev-env/migration/`.

```sh
cd ~
install -d -m 700 ~/.local/state/gh-benfleis-ro
install -m 600 /dev/null ~/.local/state/gh-benfleis-ro/token
$EDITOR ~/.local/state/gh-benfleis-ro/token      # paste the token, one line
/opt/workspace/config/atc/bin/gh-benfleis-ro whoami
/opt/workspace/config/atc/bin/gh-benfleis-ro project-fields <org> <N>
/opt/workspace/config/atc/bin/gh-benfleis-ro project-items <org> <N> --max 3
```

Check: `whoami` shows `benfleis` and its scopes (with the write warning while the token
can write); `project-fields` lists Status, Subdomain, Customer, Priority, ...;
`project-items` prints 3 items with `fields`. The token must not also be exported in
`~/.local/state/zsh/env-local.zsh` or any env file.

## Other accounts: the same guard under another name

`gh-benomatic42-ro` is a symlink to `gh-benfleis-ro`: the name the tool runs under picks its token
file (`~/.local/state/<name>/token`, else the account's `~/.local/state/gh-<account>/token`), its
override (`$GH_BENOMATIC42_RO_TOKEN_FILE`) and its log. Same verbs, same refusals. The board pull
reads benomatic42 repos through it, never through the read-write `gh-benomatic42`.

## Naming, shared with gh-benomatic42

Same layout as MIGRATION's `gh-benomatic42` (the bot token's wrapper): tool
`gh-<account>[-ro]` in `config/atc/bin`, token `~/.local/state/<tool>/token` (`$XDG_STATE_HOME`; 0600, one line,
read on each call), override `$<TOOL>_TOKEN_FILE` (`GH_BENFLEIS_RO_TOKEN_FILE`), log
`$ATC_STATE_DIR/<tool>.log`.

## Tests

`python3 tests/test_gh_benfleis_ro.py`: offline, fake transport. Every ProjectV2 and
issue mutation in 13 disguises (alias, case, comments, string and block-string tricks,
batched and fragment documents) against both gates, REST writes on board paths, payload
tricks (batching, `operationName`, `extensions`, unicode escapes, variables), redirects,
pagination, the token file, `whoami`'s warning.
