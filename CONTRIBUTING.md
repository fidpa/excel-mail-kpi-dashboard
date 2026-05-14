# Contributing

Thanks for your interest in `excel-mail-kpi-dashboard`. This is a small project and we'd like to keep it small — read this first so we can land your contribution quickly.

## Scope

This repository is a focused tool: pull KPI numbers out of email-delivered Excel reports, store them in SQLite, render a daily comparison dashboard. We tend to **decline**:

- New transports (IMAP / Graph / POP3) unless they replace EWS entirely
- Database backends other than SQLite (PostgreSQL fork would be a separate project)
- Multi-tenancy / role-based access control
- Embedded chat, comments, annotations, alerting back to chat platforms
- Generic "make it pluggable" refactors that defer concrete decisions

We tend to **welcome**:

- Bug fixes
- Performance improvements with benchmarks
- Documentation clarifications
- New how-to guides for specific deployment scenarios (Docker, Kubernetes, NixOS, …) — kept in `docs/how-to/`
- New optional features behind env-var flags

When in doubt, **open an issue first** and we'll tell you whether a PR will be considered.

## Local development

```bash
git clone https://github.com/<your-account>/excel-mail-kpi-dashboard
cd excel-mail-kpi-dashboard

python3 -m venv venv
. venv/bin/activate
pip install -U pip
pip install -r requirements.txt
pip install pytest ruff

# Lint
ruff check .
ruff format --check .

# Tests
pytest
```

The test suite uses in-memory SQLite and does not touch the network. CI runs the same commands on Python 3.10–3.12.

## Style

- **Python**: ruff defaults, 100-char lines (see `.ruff.toml`)
- **Commits**: imperative-mood subject line, body wraps at 72 cols
- **Docs**: write for someone who has never seen the codebase; show examples; link to other doc pages instead of repeating yourself

## Pull request checklist

Before opening a PR, please confirm:

- [ ] `ruff check .` passes
- [ ] `pytest` passes
- [ ] You added a test if you fixed a bug or added a feature
- [ ] You updated `CHANGELOG.md` under `## [Unreleased]`
- [ ] You did **not** include `CLAUDE.md`, `TODO.md`, marketing drafts, `.env`, or any database file
- [ ] You did **not** add personal paths (`/home/<your-name>/...`) or real IPs/hostnames to the code or docs
- [ ] If you changed the DB schema, you mentioned the `ALTER TABLE` in the PR description

## Reporting bugs

Please open an issue with:

1. Your Python version, OS, and the version of this project (commit SHA is fine)
2. The exact steps you took
3. What you expected to happen
4. What actually happened (include relevant log lines, redacted)
5. Whether the issue is reproducible

## Security

See [`SECURITY.md`](SECURITY.md) for the vulnerability-reporting process. Do **not** open public issues for security bugs.

## Code of Conduct

By participating, you agree to abide by [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).

## License

By contributing, you agree that your contributions will be licensed under the project's [MIT license](LICENSE).
