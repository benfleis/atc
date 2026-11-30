# Working on atc

- Every change goes on a feature branch (`feat/…`, `fix/…`, `docs/…`) in its own worktree,
  `local/<branch>`, never on `main` directly.
- Before a commit that ends a step: `bin/check` (ruff at the pre-commit hook's version, every test).
  A behavior change updates `SPEC.md` and adds a test in `tests/`.
- Land by PR, even when the owner is the only reader: push the branch to the `benomatic42` fork,
  open a PR against `benfleis/atc:main`, and let the owner merge. The PR text is the record of why.
- Commit messages: conventional (`feat: …`, `fix: …`), American English, the why in the body.
