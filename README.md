# StillValid — SSL & domain expiry monitoring (MVP)

Free SSL certificate + domain expiry checker that converts visitors into
email-alert subscribers. Free plan monitors 1 domain; Pro ($9/month via
Gumroad) monitors 25. Alerts at 30 / 14 / 7 / 1 days before expiry.

**Zero dependencies** — Python 3.10+ standard library only, so it runs on
any free Python host without a build step.

## Run locally

```bash
cd site-health-monitor
python3 app.py            # http://127.0.0.1:8000
```

Open the page, enter a domain (e.g. `example.com`), check it, then add an
email to monitor it. Data lands in `stillvalid.db` (SQLite, auto-created).

Daily alert sweep (what cron runs):

```bash
python3 check_due.py
```

Without SMTP env vars, alert emails are printed to the log instead of sent —
handy for local testing.

Tests (includes a real local TLS server with a 10-day self-signed cert):

```bash
python3 -m unittest discover -s tests -v
```

## How it works

| File | Role |
|---|---|
| `app.py` | Web server + JSON API (`/api/check`, `/api/monitor`, `/api/activate`, `/api/cron/check`) |
| `checker.py` | Live TLS handshake (SNI, reads expired/self-signed certs too), trust verification, RDAP domain-expiry lookup, SSRF guard (public IPs only) |
| `store.py` | SQLite: users (email + `plan` free/pro), monitors, alert de-duplication |
| `check_due.py` | Daily sweep; emails at 30/14/7/1-day thresholds, once per threshold per expiry date |
| `mailer.py` | SMTP via env vars; log-only fallback |
| `payments.py` | Gumroad license-key verification (integration point) |
| `static/index.html` | Landing page + checker + pricing + FAQ, SEO meta/OG/JSON-LD |

Notes:

- If `HTTPS_PROXY` is set, TLS checks tunnel through that HTTP CONNECT proxy
  (useful behind corporate egress). Unset it in production unless needed —
  a TLS-intercepting proxy would make every certificate look like the proxy's.
- `ALLOW_FAKE_IP_DNS=1` exists only for sandboxes with fake-IP DNS
  (198.18.0.0/15). Never enable it in production.
- The public checker is rate-limited to 20 checks / 10 min per IP.

## Deploy free

### Option A: Render (free web service)

1. Push this folder to a GitHub repo.
2. Render → New → Blueprint → pick the repo (`render.yaml` is included), or
   New → Web Service with build command `true` and start `python3 app.py`,
   env `HOST=0.0.0.0`.
3. Caveats: free services sleep when idle (first visit is slow) and the
   filesystem is ephemeral — **SQLite data is wiped on restart/redeploy**.
   Fine for validating demand; before real users, attach a persistent disk
   (paid) or move `store.py` to Postgres (e.g. Supabase/Neon free tier).

### Option B: Fly.io / Railway / a small VPS

Same start command; set `HOST=0.0.0.0` and `PORT` from the platform.
Anywhere with a persistent volume keeps SQLite viable much longer.

### Daily checks without a paid cron

Render cron jobs have no free plan. Free alternatives:

- **GitHub Actions schedule (built in)**: `.github/workflows/daily-check.yml`
  runs daily at 08:00 UTC and calls `POST /api/cron/check` with header
  `X-Cron-Secret`. Set repo secrets `SITE_URL` (e.g.
  `https://stillvalid.onrender.com`) and `CRON_SECRET` (same value as the
  Render env var). The endpoint returns 503 if `CRON_SECRET` is unset on the
  server and 401 on a wrong secret; on success it returns
  `{"ok": true, "checked": N, "failures": F, "alerts_sent": A}`.
  Note: the first call after idle wakes the free Render service (~1 min).
- **cron-job.org / UptimeRobot**: free HTTP pingers can hit the same
  endpoint daily (and keep a free Render service warm).

### Email sending

Set `SMTP_HOST/PORT/USER/PASS/FROM` (see `.env.example`). Free tiers to
evaluate: Resend, Brevo, Mailjet — verify current limits and whether a
custom sending domain is required (deliverability for alerts matters;
a domain you control + SPF/DKIM is strongly recommended before launch).

## Connect Gumroad (payments)

1. Create a Gumroad **membership product** ($9/month), enable **license keys**.
2. Replace `https://gumroad.com/l/REPLACE_ME` in `static/index.html` with the
   real product URL.
3. Set `GUMROAD_PRODUCT_ID` in the host env. `/api/activate` then verifies
   keys against `api.gumroad.com/v2/licenses/verify` and flips the user to
   `plan='pro'` (25-domain limit). Refunded/cancelled subscriptions are
   rejected at activation time.
4. Still to build for production: periodic re-verification that Pro
   subscriptions are still active (downgrade on cancel/refund), and ideally
   Gumroad ping/webhook handling instead of manual key pasting.

## Before public launch checklist

- [ ] Pick final name/domain; check trademark + domain availability
      ("StillValid" was chosen after CertBeacon/CertPing/RenewRadar etc.
      were found taken by similar products; not a legal clearance)
- [ ] Replace `stillvalid.example` in canonical/OG/sitemap/robots with the real domain
- [ ] Persistent database (disk or Postgres)
- [ ] Real SMTP with SPF/DKIM; double-opt-in for monitor signups (anti-spam:
      currently anyone can subscribe any email — add a confirmation link)
- [x] Privacy policy + terms pages (`/privacy`, `/terms`); delete-my-data via contact email (replace `support@stillvalid.example` with a real inbox)
- [ ] Gumroad product + `GUMROAD_PRODUCT_ID`; test a real purchase end-to-end
- [ ] Google Search Console + sitemap submission for the checker page
