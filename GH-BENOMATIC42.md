# gh-benomatic42

`gh` as the bot account `benomatic42`, for ATC and agents on an atc box. The bot owns the forks
(`benomatic42/{duckdb,duckdb-delta,unity_catalog,duckdb-azure}`) and the task repo (`benomatic42/atc-tasks`);
pushes go there with this token. The owner's own account never has a token on the box.

```sh
gh-benomatic42 api user --jq .login                  # benomatic42
gh-benomatic42 pr list --repo benomatic42/duckdb-azure
```

## Token

`~/.local/state/gh-benomatic42/token` (`$XDG_STATE_HOME`; override: `$GH_BENOMATIC42_TOKEN_FILE`; the old `~/.config/gh-benomatic42/token` is still read, with a warning, until moved): one line, a regular file owned
by the caller, mode 0600; anything else is refused. Read on every call, so a rotation is: replace the file.
`GH_TOKEN`/`GITHUB_TOKEN` in the caller's environment are ignored (removed before `gh` starts).

Token: fine-grained, resource owner `benomatic42`, only the repos above; Contents read/write and Pull
requests read/write. A fine-grained token cannot open PRs on `duckdb/*` (not owned by the bot).

## git

git uses the wrapper as its credential helper, in the user's own `~/.gitconfig` (not the shared dotfiles):

```ini
[credential "https://github.com"]
    helper =
    helper = !/opt/workspace/config/atc/bin/gh-benomatic42 auth git-credential
```

## Log

`$ATC_STATE_DIR/gh-benomatic42.log` (default `/opt/workspace/state/atc`): time, user, cwd, the first two
arguments and the exit code. Never the token, never the remaining arguments.

## Naming

Same layout as `gh-benfleis-ro` ([GH-BENFLEIS-RO.md](GH-BENFLEIS-RO.md)): tool `gh-<account>[-ro]` in
`config/atc/bin`, token `~/.local/state/<tool>/token`, override `$<TOOL>_TOKEN_FILE`, log `$ATC_STATE_DIR/<tool>.log`.
Difference: this one is not a read-only guard; the token's scope is the limit.
