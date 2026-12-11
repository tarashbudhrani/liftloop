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

## G. Costs

$0/month on GitHub + Render free + Vercel Hobby for this workload. The only
paid triggers would be choosing Render's always-on instance (removes cold
starts, ~$7/mo) or a persistent database — neither needed now, both are
one-click upgrades later if a CTO demo demands it.
