# Deploying LiftLoop — GitHub + Render (backend) + Vercel (frontend)

Total cost: **$0** on free tiers. Total time: ~20 minutes, most of it waiting
for first builds. You create the accounts; everything in the repo is already
configured (`render.yaml` for the backend, env-var-driven frontend).

Architecture once deployed:

```
Browser -> Vercel (Next.js frontend, root dir: frontend/)
             |  server-side fetch, AGENT_API_URL
             v
           Render (FastAPI backend, render.yaml blueprint, free tier)
             |
             v
           SQLite in /tmp (ephemeral — SAMPLE + SIMULATED auto-seed on boot)
```

Honest free-tier limits, up front:

- **Render free web services sleep** after ~15 minutes without traffic. The
  first visit after sleep takes **~30–60 seconds** while it wakes (the
  frontend will look slow or briefly error — refresh once). After that it's
  fast. This is normal; warn anyone you send the link to, or open it yourself
  a minute before a call.
- **SQLite resets on every redeploy/restart.** That's fine for the demo:
  the SAMPLE trial workspace and the SIMULATED realistic workspace re-seed
  automatically on startup. The GA4 REAL workspace only exists after a live
  pull and does **not** persist across redeploys (see section F).
- Render free: 750 instance-hours/month, 512 MB RAM. Vercel Hobby: generous
  bandwidth/build limits for a demo. Neither asks for a credit card.

---

## A. Push the code to your GitHub

1. Create accounts if needed: [github.com](https://github.com),
   [render.com](https://render.com) (sign up **with GitHub** — it makes the
   next steps one-click), [vercel.com](https://vercel.com) (also sign up
   with GitHub).
2. On GitHub: **New repository** → name it `liftloop` → **Private** or Public
   (your call; public is better for a portfolio link) → do **not** add a
   README/.gitignore (the repo already has them) → **Create repository**.
3. From your local copy of this repo, run (replace `<your-username>`):

   ```bash
   git remote add origin https://github.com/<your-username>/liftloop.git
   git branch -M main
   git push -u origin main
   ```

   The `.gitignore` already excludes `.venv`, `node_modules`, `.next`,
   databases, `.env` files, and credential JSON — no keys are in the repo.

## B. Deploy the backend on Render

1. Render dashboard → **New** → **Blueprint**.
2. Connect/select your `liftloop` GitHub repo. Render reads `render.yaml`
   automatically: one free Python web service named `liftloop-backend`,
   health check `/health`.
3. It will ask about env vars marked `sync: false`. **Leave them all blank**
   for now — every one is optional:
   - `CORS_ORIGINS` — optional (frontend fetches server-side).
   - `GOOGLE_CLOUD_PROJECT`, `GOOGLE_APPLICATION_CREDENTIALS` — only for
     the optional GA4 live pull (section F).
4. Click **Apply / Deploy**. First build takes a few minutes.
5. When it's live, copy the backend URL, e.g.
   `https://liftloop-backend.onrender.com`, and open
   `https://liftloop-backend.onrender.com/health` — you should see
   `{"status":"ok",...}` (first load may take ~30–60s: cold start).

## C. Deploy the frontend on Vercel

1. Vercel dashboard → **Add New** → **Project** → import the same `liftloop`
   GitHub repo.
2. **Root Directory**: click Edit → select **`frontend`**. (This is the one
   setting that matters — the Next.js app lives there, not at repo root.)
   Framework preset should auto-detect **Next.js**. No `vercel.json` needed.
3. **Environment Variables**: add one:
   - `AGENT_API_URL` = your Render backend URL from step B5,
     e.g. `https://liftloop-backend.onrender.com` (no trailing slash).
4. Click **Deploy**. When done, open the Vercel URL it gives you, e.g.
   `https://liftloop.vercel.app`. That is the link you share.

## D. Verify checklist

Open the Vercel URL and check:

- [ ] Page loads with two workspace tabs: **SAMPLE** (Sample Company, 6,240
      rows) and **SIMULATED** (Realistic Sim Co, 5,350 rows, validation
      errors/warnings shown honestly — that's the messy test data doing its
      job). There is **no REAL tab yet** — correct, it appears only after a
      GA4 pull.
- [ ] Connect-your-accounts section shows honest statuses: GA4
      `pending_credentials`, Meta `pending_app_review`, Google Ads
      `pending_developer_token`.
- [ ] `https://<backend>.onrender.com/health` returns `{"status":"ok",...}`.
- [ ] `https://<backend>.onrender.com/docs` shows the API docs.
- [ ] Leave it 20 minutes, reload: first load slow (~30–60s, Render waking),
      then fast. Expected free-tier behavior, not a bug.

If the frontend shows "Backend API unreachable": check `AGENT_API_URL` on
Vercel matches the Render URL exactly (https, no trailing slash), then
redeploy the frontend (Vercel → Deployments → ⋯ → Redeploy) so the env var
takes effect, and confirm the backend `/health` opens in your browser.

## E. Future updates

Both platforms auto-deploy on push:

```bash
git add -A && git commit -m "describe the change" && git push
```

Render rebuilds the backend, Vercel rebuilds the frontend. Remember the
backend DB resets on each deploy and re-seeds SAMPLE + SIMULATED — by design
at this stage. (A persistent database comes later, when real client data
exists; it is not needed for the demo.)

## F. Optional: GA4 live pull on Render (REAL workspace)

The demo works fully without this. To also show the REAL GA4 workspace
publicly:

1. In Render → `liftloop-backend` → **Environment**:
   - `GOOGLE_CLOUD_PROJECT` = your GCP project id (e.g. `liftloop-517323`).
   - Add a **Secret File** named `gcp-service-account.json` containing your
     service-account key JSON (Render mounts it at
     `/etc/secrets/gcp-service-account.json`), and set
     `GOOGLE_APPLICATION_CREDENTIALS=/etc/secrets/gcp-service-account.json`.
     Never commit that key to GitHub.
2. Redeploy, then trigger the pull once:
   `curl -X POST https://<backend>.onrender.com/api/connectors/ga4/pull`
3. The REAL tab appears. Caveat, honestly: it vanishes on the next redeploy
   or restart (ephemeral disk) and the pull must be re-run. Fine for a demo;
   not a production data store.


## G. Phase 1 auth: Supabase (companies, logins, invite-by-email)

Until you do this, LiftLoop runs as a public demo and the login page
says auth is not configured — nothing is faked. ~10 minutes, free tier.

1. **Create the project:** [supabase.com](https://supabase.com) -> sign
   in with GitHub -> **New project** (name: `liftloop`, any region,
   save the database password somewhere safe). Wait for provisioning.
2. **Create the tables:** left sidebar **SQL Editor** -> **New query**
   -> paste the whole of `supabase/migrations/0001_init.sql` from this
   repo -> **Run**. This creates `companies` (Favorita, Walmart,
   Rossmann seeded), `memberships`, and Row Level Security so each
   person only sees their own company.
3. **Get the keys:** **Project Settings -> API**. You need three values:
   the **Project URL**, the **anon / publishable key** (safe for the
   browser), and the **service_role key** (SECRET — backend only,
   never in the frontend, never committed).
4. **Auth redirect URLs:** **Authentication -> URL Configuration**:
   set **Site URL** to your Vercel URL
   (`https://liftloop-one.vercel.app`) and add redirect URLs
   `https://liftloop-one.vercel.app/auth/callback` and
   `http://localhost:3000/auth/callback`. Invite emails and Google
   sign-in land on `/auth/callback`, where invitees set a password.
5. **Backend env (Render):** service -> **Environment** -> add
   `SUPABASE_URL` (project URL), `SUPABASE_SERVICE_ROLE_KEY` (secret),
   and add your Vercel URL to `CORS_ORIGINS` (the Team screen calls
   the API from the browser). `SUPABASE_JWT_SECRET` only if your
   project uses legacy HS256 signing (Authentication -> JWT settings);
   new projects verify via JWKS, leave it unset. Redeploy.
6. **Frontend env (Vercel):** Project -> Settings -> Environment
   Variables -> add `NEXT_PUBLIC_SUPABASE_URL`,
   `NEXT_PUBLIC_SUPABASE_ANON_KEY`, and
   `NEXT_PUBLIC_AGENT_API_URL=https://liftloop-backend.onrender.com`.
   Redeploy.
7. **First growth leader:** there is no public sign-up by design.
   Bootstrap yourself: Supabase **Authentication -> Users -> Add user**
   (your email + password), then in **SQL Editor** link yourself to a
   company (repeat per company you lead):

   ```sql
   insert into public.memberships (company_id, user_id, invited_email, role, status)
   select id, (select id from auth.users where email = 'you@example.com'),
          'you@example.com', 'growth_leader', 'active'
   from public.companies where slug = 'favorita';
   ```

   Then sign in at `/login` and invite real people from the **Team**
   screen — they get a real email, set a password, and see only their
   company.
8. **Google sign-in ("Continue with Google"):** the frontend already
   calls Supabase OAuth with redirect to `/auth/callback`; what remains
   is one-time operator config (~5 minutes, free):
   a. **Google Cloud Console** (console.cloud.google.com, use the
      existing `liftloop` project) -> **APIs & Services -> OAuth
      consent screen**: External, app name `LiftLoop`, your email as
      support/developer contact, save. While the app is in *Testing*
      status, add each person who will use Google sign-in under
      **Test users** (otherwise Google blocks them); publish later for
      anyone.
   b. **APIs & Services -> Credentials -> Create credentials -> OAuth
      client ID** -> type **Web application**, name `LiftLoop Supabase`.
      Under **Authorized redirect URIs** add exactly:
      `https://vpitjggttaswoytefdag.supabase.co/auth/v1/callback`
      (your Supabase project ref; for another project it is
      `https://<project-ref>.supabase.co/auth/v1/callback` — Supabase
      also shows it on the provider screen in step c). Create, then copy
      the **Client ID** and **Client secret**.
   c. **Supabase -> Authentication -> Providers -> Google**: toggle
      **Enable**, paste the Client ID + Client secret, **Save**.
   d. Confirm step 4's URLs are set (Site URL = Vercel URL, redirect
      `https://liftloop-one.vercel.app/auth/callback`).
   Then "Continue with Google" opens Google's real account picker and
   lands back in the app via `/auth/callback`. Until step c is done,
   the button shows a plain "Google sign-in isn't enabled yet" message
   and email/password keeps working. Note: a Google-signed-in person
   still needs a membership row (step 7 / Team invite) to see a
   company — sign-in alone grants no company access.

Free-tier notes: Supabase free projects pause after ~1 week of
inactivity (one click to restore) and invite emails use Supabase's
shared sender with low rate limits — fine for demo/pitch, custom SMTP
later.

## H. Phase 2 retail data: Favorita / Walmart M5 / Rossmann (Kaggle)

Real retail datasets, one per company. Licence first: Kaggle
competition data is **non-commercial and must not be redistributed** —
raw files are never committed to GitHub or bundled in the demo. The
connector downloads them at load time with your own Kaggle credentials
to a server cache outside the repo, aggregates to week-level rows, and
stores only those derived aggregates. The lever is promotion/price
intensity, **not ad spend** (Favorita: promotion item-days; Walmart:
estimated discount dollars; Rossmann: promotion store-days, no
geography in the source). Datasets are fixed historical snapshots, not
live feeds.

All three companies were loaded + fitted offline (Dec 11, 2026) and
their derived aggregates + fitted Channel Truth runs are seeded on
startup from `backend/app/seed_data/<slug>_seed.json.gz`
(origin `precomputed_seed`, labelled in the UI), so the workspaces
survive Render free-tier redeploys. Company scoping still applies.
Re-export after a fresh load/fit with
`tools/export_retail_seed.py --company <slug> --db <db>`. The steps
below are for re-loading from Kaggle directly.

1. **Kaggle account + rules:** sign in at kaggle.com and accept the
   rules on each competition page (required, or downloads return
   `rules_not_accepted`):
   - Favorita: kaggle.com/competitions/store-sales-time-series-forecasting/rules
   - Walmart: kaggle.com/competitions/m5-forecasting-accuracy/rules
   - Rossmann: kaggle.com/competitions/rossmann-store-sales/rules
2. **API token:** kaggle.com -> profile -> **Settings -> API ->
   Create New Token**. New-style tokens (`KGAT_...`) are preferred and
   shown once — copy it then. (Legacy `kaggle.json` username + key
   also works.) Treat the token as a secret: never paste it in chat,
   never commit it.
3. **Backend env (Render):** service -> **Environment** -> add
   `KAGGLE_API_TOKEN` (preferred; or legacy `KAGGLE_USERNAME` +
   `KAGGLE_KEY`). Optional
   `KAGGLE_DATA_DIR` (raw-file cache; default `/tmp/liftloop-kaggle`).
   Redeploy. The Connections screen then shows each company as
   "Ready to load" instead of "Pending credentials".
4. **Load each company** (idempotent; reload replaces aggregates):
   - Preferred, from a machine with repo + credentials:
     `cd backend && KAGGLE_API_TOKEN=... .venv/bin/python -m app.load_retail --company favorita`
     (repeat `walmart`, `rossmann`). Add `--dry-run` to
     download/aggregate/validate without storing, or
     `--data-dir <dir>` if you already extracted the files manually.
   - Or, signed in as that company's growth leader/admin:
     `POST /api/companies/<slug>/retail/load` with your session token.
     Warning: competition zips are 40-650 MB; on Render's free tier
     this can exceed request timeouts and the SQLite aggregates are
     ephemeral (lost on redeploy/spin-down, like the GA4 workspace) —
     reload after redeploys, or load locally for a persistent demo DB.
5. **Fit Channel Truth per company** (MCMC is a job, never a request;
   needs `backend/requirements-mmm.txt` installed):
   `.venv/bin/python -m app.fit_mmm --company favorita` (etc.).
   Until a fit is stored, Channel Truth honestly shows "not fitted".
6. **Verify scoping:** sign in as Favorita/Walmart's growth leader —
   the switcher shows Favorita, Walmart, and the Sample trial; sign in
   as Rossmann's leader — only Rossmann + trial. Company workspaces
   are invisible (404) to non-members and signed-out visitors.


## I. Costs

$0/month on GitHub + Render free + Vercel Hobby for this workload. The only
paid triggers would be choosing Render's always-on instance (removes cold
starts, ~$7/mo) or a persistent database — neither needed now, both are
one-click upgrades later if a CTO demo demands it.
