# gh-ro: read-only GitHub access for the box

`bin/gh-ro` lets agents read the owner's GitHub tracking (the Engineering board,
`duckdblabs/projects/43`, and `duckdblabs/duckdb-internal`) with his classic PAT, without being
able to write by accident. It is the interim until a read-only identity exists (a fine-grained
token approved by the org, or a dedicated account with Read role).

**What it guards against:** an agent (or a script) changing or removing live board content by
mistake: `gh api -f` turning a read into a POST, a `gh issue close`, a saved view. **What it
does not:** an agent that goes looking for the token. Agents run as the same user and can read the
file. The real boundary comes later (below).

## Rules

- Fixed verbs (`gh-ro --help`); no passthrough to `gh`.
- REST: `GET` only. GraphQL: `POST /graphql` only for a document with no `mutation` or
  `subscription` anywhere (comments included) and only `query` / `fragment` / `{` at the top
  level. Host `api.github.com` only; redirects followed only for `GET`, only to that host;
  pagination links checked the same way.
- The token comes from `$GH_RO_TOKEN_FILE` (default `~/.config/gh-ro/token`), mode 0600, owned by
  the user. `GH_TOKEN` / `GITHUB_TOKEN` are never read, and must not hold this token.
- `gh-ro fetch OWNER/REPO DEST` keeps a bare mirror (`clone --mirror`, then `fetch --prune`),
  with the token passed through `GIT_ASKPASS` for that command only and credential helpers off.
  Work happens in clones of the mirror, so a stray `git push` lands in the mirror, not on GitHub.
- Every request is logged to `$ATC_STATE_DIR/gh-ro.log` (no token).
- Exit 0 ok, 1 HTTP/other error, 2 refused.

## Setup (owner, on the box as the agents' user; 2 min)

**Gate first:** the cutover plan's M2 ("no owner-level secret on NEW") forbids a `benfleis` token on
atc-box-1. Putting this PAT there is an exception to M2 that only the owner can make; record it in
`dev-env/migration/` if you do.

```sh
cd ~
install -d -m 700 ~/.config/gh-ro
install -m 600 /dev/null ~/.config/gh-ro/token
$EDITOR ~/.config/gh-ro/token          # paste the ghp_… token, one line
/opt/workspace/config/atc/bin/gh-ro whoami
/opt/workspace/config/atc/bin/gh-ro project-items duckdblabs 43 --max 3
```

Check: `whoami` shows `benfleis` with scopes `read:org`, `read:project`, `repo`; the project call
prints 3 items with `fields` (Status, Subdomain, ...). Make sure the token is not also exported in
`~/.local/state/zsh/env-local.zsh` or any other env file.

Token: classic, scopes `repo`, `read:project`, `read:org` only; SSO-authorised for duckdblabs;
short expiry (30 days), rotate when a read-only identity exists.

## Examples

```sh
cd /opt/workspace
gh-ro issue duckdblabs/duckdb-internal 11954
gh-ro sub-issues duckdblabs/duckdb-internal 10122
gh-ro search 'repo:duckdblabs/duckdb-internal involves:benfleis updated:>=2026-11-10' --max 200
gh-ro get repos/duckdblabs/duckdb-internal/contents/documentation/issue-tracking.md
gh-ro fetch duckdblabs/duckdb-internal /opt/workspace/src/d/internal.git
```

## Later: a real boundary

- A separate user (`ghro`) owns the token; `atc` runs `gh-ro` through a sudoers rule
  (`atc ALL=(ghro) NOPASSWD: /opt/workspace/config/atc/bin/gh-ro`, `env_reset`). Agents can then run
  the reads but not read the token. Needs sudo: the owner's step.
- Or a read-only identity (fine-grained token, or an account with Read role), and `gh-ro` stays as
  the accident guard on top.

## Tests

`python3 tests/test_gh_ro.py`: offline, with a fake transport (methods, hosts, GraphQL
mutations, redirects, pagination, token file mode, askpass).
