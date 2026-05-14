# Security Policy

## Supported Versions

Only the latest minor release receives security updates.

| Version       | Supported |
|---------------|-----------|
| 0.x (latest)  | ✅        |

## Reporting a Vulnerability

**Please do not open public GitHub issues for security vulnerabilities.**

Report vulnerabilities privately via one of:

1. **GitHub Security Advisories** (preferred): use the "Report a vulnerability" button on the repository's Security tab.
2. **Email**: `security@example.com`

Include in your report:

- A clear description of the vulnerability and its impact.
- Step-by-step reproduction instructions (smallest example that triggers the issue).
- Affected version(s) and configuration.
- Your suggested fix, if any.
- Whether you'd like to be credited in the advisory.

## Response Timeline

| Phase                                    | Target            |
|------------------------------------------|-------------------|
| Acknowledgement                          | within 48 hours   |
| Initial assessment                       | within 7 days     |
| Fix availability (severity-dependent)    | 14–60 days        |
| Public disclosure                        | coordinated       |

## Scope

### In scope

- The FastAPI application (`src/app.py`)
- The pipeline scripts (`scripts/`)
- The deployment templates (`setup/`)
- Authentication, session handling, security headers, rate limiting
- SQL injection, XSS, CSRF, path traversal in our code

### Out of scope

- Vulnerabilities in upstream dependencies (FastAPI, SQLite, bcrypt, exchangelib, xlrd). Report those to their maintainers.
- Misconfigurations of the deployment environment (nginx, systemd, OS firewalls).
- Issues requiring physical access to the server.
- Social engineering attacks.

## Security Best Practices for Operators

When deploying this application, please:

1. **Generate a strong `DASHBOARD_SECRET`** (32+ random bytes; the helper command in `.env.example` produces 64 hex chars).
2. **Use an Exchange app password**, never the user's primary password.
3. **Run behind HTTPS only.** Terminate TLS at nginx; bind uvicorn to `127.0.0.1`.
4. **Enable 2FA** (`DASHBOARD_TOTP_SECRET`) for any internet-facing deployment.
5. **Rotate `DASHBOARD_SECRET`** if a cookie leak is suspected — invalidates every existing session.
6. **Keep dependencies updated**: `pip install -U -r requirements.txt` regularly; review the upstream changelogs.
7. **Back up the SQLite database** with `sqlite3 ... ".backup"`.
8. **Review logs regularly** — repeated 401s from the same IP indicate brute-force attempts (the rate limiter catches the worst; persistent attackers should be banned at the firewall).

## Disclosure Policy

We follow [coordinated disclosure](https://en.wikipedia.org/wiki/Coordinated_vulnerability_disclosure). Once a fix is available:

- A GitHub Security Advisory describes the issue.
- The reporter is credited (with permission).
- The fix is documented in `CHANGELOG.md` under a `### Security` heading.

Thank you for helping keep this project safe.
