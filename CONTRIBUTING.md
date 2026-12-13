# Contributing to DE Arsenal

Thanks for taking the time to improve DE Arsenal. Fixes, tests, docs and bug reports are all
welcome. Issues and pull requests can be written in English or Korean.

## Where to start

- Issues labelled [`good first issue`](https://github.com/Meerkatia/de-arsenal/labels/good%20first%20issue)
  are small, self-contained and describe the expected behaviour. Start there if this is your
  first change.
- Comment on the issue before you start, so two people do not fix the same thing. If nobody
  has said they are on it, it is yours.
- For a new feature, a new option or a behaviour change, open an issue first and agree on the
  shape before writing code. A pull request that arrives without that discussion may be closed
  even if the code is good.

## Set up

The repository is a [uv](https://docs.astral.sh/uv/) workspace. Every package lives under
`packages/<name>/` with its own `src/` and `tests/`. Python 3.11 or later.

```bash
git clone https://github.com/<you>/de-arsenal
cd de-arsenal
uv sync
```

## Before you open a pull request

CI runs these on every pull request. Run them locally first:

```bash
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run pytest
```

The full `pytest` run enforces 80% coverage across all packages, so running a single package's
tests fails that gate on its own. Skip it while you iterate:

```bash
uv run pytest packages/libra/tests --no-cov
```

Some tests are skipped when optional tools (testcontainers, obstore, PySpark) are not
installed. That is fine; say in the pull request which ones skipped.

If you change a spec model, a skill or release metadata, CI also runs
`scripts/gen_schema_docs.py --check`, `scripts/build_skill.py --check` and
`scripts/check_release_metadata.py`. Run the same script without `--check` to regenerate.

## What a good pull request looks like

- **One change per pull request.** A bug fix does not also reformat unrelated files.
- **A test that fails without the fix.** For a bug, add a regression test and say in the
  description that it fails on `main`.
- **Errors stay errors.** User-facing failures raise `FatalError` (exit code 2) with a message
  that says what to do next. An unexpected Python exception reaching the user is a bug. Exit
  codes are documented in [docs/exit-codes.md](docs/exit-codes.md) and are part of the
  compatibility promise.
- **Title in the commit style of the repository:** `type(scope): what changed`, for example
  `fix(dataset): explain repeated keys in preview` or `docs(libra): ...`. Types in use: `feat`,
  `fix`, `docs`, `test`, `chore`, `release`. The scope is the package name.
- **`Closes #<issue>`** in the description when it resolves an issue.
- **CHANGELOG:** for a change users can see, add a line under `## [Unreleased]` in
  [CHANGELOG.md](CHANGELOG.md). Describe the behaviour before and after, not the code.

Packages marked experimental (Pilum, Vigil, Libra) may change between minor versions. The
others follow Semantic Versioning: commands, options, spec fields, exit codes, storage formats
and state files change incompatibly only in a new major version. A pull request that breaks
one of those needs an issue first.

## AI-assisted contributions

Using Codex, Claude, Copilot or another assistant is fine. Say so in the pull request. You are
still the author: you have read every line, you can explain why it is right, and you ran the
checks above yourself. Pull requests that look generated and unverified (tests not run,
descriptions that do not match the diff, changes outside the issue) will be closed.

## Review

The project has one maintainer, so review is best effort. Workflows on pull requests from
forks wait for maintainer approval before they run; that is a GitHub setting, not a judgement on
your change. Review comments may ask for a change and include a suggested patch. Push new commits
to the same branch; the pull request is squash-merged, so the history does not need to be tidy.

## Licence

DE Arsenal is licensed under [Apache-2.0](LICENSE). By opening a pull request you agree that your
contribution is licensed under the same terms (Apache-2.0, section 5). There is no CLA.

## Security issues

Do not open a public issue for a vulnerability. Use GitHub's
[private vulnerability reporting](https://github.com/Meerkatia/de-arsenal/security/advisories/new)
instead.

## Credit

Merged contributions from outside the maintainer are credited by GitHub handle in the
CHANGELOG entry for the change. If DE Arsenal was useful to you, starring the repository helps
other people find it. That is entirely optional and never a condition for review or merge.
