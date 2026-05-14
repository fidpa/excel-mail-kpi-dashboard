# Authentication design

The dashboard runs behind a login form, optionally with TOTP-based 2FA. There is no user database, no session store, and no third-party identity provider. This page explains why.

## Threat model

The protected resource is a daily numbers dashboard. Compromise costs are:

- **Confidentiality:** Someone external sees yesterday's operations numbers. Mildly embarrassing, not catastrophic.
- **Integrity:** There is no write path through the UI — everything goes through `extract_metrics.py`. So tampering via the web doesn't exist.
- **Availability:** A DOS would prevent operations from seeing today's data, but the underlying mailbox and DB remain intact. Recovery is a restart.

This is **not** a banking app. The auth bar is "keep casual snoopers out, frustrate determined attackers enough that they go bother someone else." Anything fancier would be over-engineered.

## Password + HMAC cookie

The login flow:

1. User submits a password via `POST /login`
2. Server compares it against `bcrypt.checkpw(password, AUTH_PASSWORD_HASH)` — constant time, work factor 12
3. On success, server sets `app_auth=<token>` cookie

The cookie is an HMAC-signed timestamp:

```
token = base64(ts || "." || HMAC_SHA256(AUTH_SECRET, ts))
```

To verify:

1. Decode the cookie
2. Recompute the HMAC; constant-time compare against the one in the cookie
3. Check `time.time() - ts < 90 days`

No session storage. The HMAC secret is a 32-byte random hex stored in `.env`. Rotating it invalidates every existing cookie — useful for security incidents.

## Why HMAC, not JWT

JWT could do the same job. It would add a JSON header, a signing-algorithm field, a library dependency, and a known surface for [confusion attacks](https://auth0.com/blog/critical-vulnerabilities-in-json-web-token-libraries/). For a single secret on a single server, plain HMAC is shorter, faster, and harder to misuse.

If you ever need multi-server validation, swap to JWT later.

## Rate limiting

`POST /login` and `POST /totp` are rate-limited to 5 failed attempts per 60 seconds per source IP. The state is in process memory:

```python
_login_attempts: dict[str, list[float]] = defaultdict(list)
```

This is intentionally not in Redis. Trade-offs:

- **Single-process.** A multi-worker uvicorn deployment has independent counters per worker. With `--workers 1` (the default in `dashboard.service`), this is fine.
- **Resets on restart.** A restart clears the counter; an attacker could theoretically force a restart to bypass it. But: the attacker would need to brute-force the password to *trigger* a restart, and the password is bcrypt(work factor 12). The math doesn't work for an attacker.

## TOTP

When `DASHBOARD_TOTP_SECRET` is set, the login flow gains a second step:

1. Password OK → redirect to `/totp` with a short-lived (10 min) `app_pending` cookie
2. User enters 6-digit code → server `pyotp.TOTP(secret).verify(code, valid_window=1)`
3. On success → set `app_auth` AND `app_totp` (90-day trusted-device marker)

The trusted-device cookie is the important UX detail. The first time you log in from a device, you need both factors. For 90 days after, only the password — because the device itself is the second factor.

`/logout` clears `app_auth` but **intentionally leaves `app_totp` alone**. Otherwise every logout would force a fresh TOTP code, which is annoying enough that people stop using 2FA.

### Replay protection

`pyotp.TOTP.verify(..., valid_window=1)` accepts codes that are still within 30 seconds of the previous step. Someone who shoulder-surfs a code has a small window to replay it.

To close that window, the server remembers every accepted code for 90 seconds:

```python
_totp_used_codes: dict[str, float] = {}
```

A second `/totp` POST with the same code returns `401`. After 90 seconds the entry expires.

### `DASHBOARD_INTERNAL_HOST`

For mixed deployments — same dashboard reachable both on a public hostname and an internal one — 2FA is required on the public host but skipped on the internal one. The reasoning: people on a trusted internal network have already passed a network-layer perimeter, and forcing TOTP on every browser refresh costs more than it gains.

To enable this, set `DASHBOARD_INTERNAL_HOST=dashboard.internal.example.com`. Requests where `Host:` matches that value skip the TOTP step.

If you don't have an internal/external split, leave it empty.

## Security headers

Every response gets:

```
X-Frame-Options: DENY
X-Content-Type-Options: nosniff
Referrer-Policy: strict-origin-when-cross-origin
Content-Security-Policy: default-src 'self'; ...
```

`X-Frame-Options: DENY` prevents the dashboard from being embedded in an iframe — defeats clickjacking. The CSP is permissive for inline styles because the dashboard ships its CSS in `<style>` blocks; tightening it requires extracting the CSS and adding a nonce.

## Cookie flags

All auth cookies are set with:

- `httponly=true` — not readable from JavaScript
- `samesite=lax` — sent on top-level navigations but not on cross-site embedded requests
- `secure=true` — only sent over HTTPS

`secure=true` is unconditional. The dashboard assumes you deploy it with TLS in front. If you're running on plain HTTP for local dev, browsers will silently drop the cookies and you won't stay logged in — that's a feature, not a bug.

## Where this falls short

- **No password reset.** Forgot your password? Re-hash one with the snippet in `.env.example`, restart the service.
- **No audit log.** Successful logins go into the structured log (`journalctl`). Failed attempts are logged. There's no separate audit table.
- **No CAPTCHA.** The rate limit + bcrypt cost is enough for this threat model. If you face password spraying from large botnets, add Cloudflare Turnstile in front.
- **One password for everyone.** This is a single-tenant dashboard. To split per-user, replace the bcrypt check with a lookup in a `users` table — but consider whether OIDC + an existing IdP is the better move at that point.
