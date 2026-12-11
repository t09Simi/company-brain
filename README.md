# Company Brain

## Run the local authentication demo

Start Docker Desktop in Linux container mode. From the repository root in
PowerShell, keep the existing `.env` or copy the example on your first run.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --wait db
docker compose build backend frontend
docker compose run --rm --no-deps backend python -m alembic upgrade head
docker compose run --rm --no-deps backend python -m app.seed_demo
docker compose up -d --wait backend frontend
```

Open [Company Brain](http://localhost:5173). Sign in with
`ravi@example.test` and `CompanyBrainDemo-2026`. This fictional account is
for the local demo. Rerunning the seed preserves existing passwords and
refreshes the demo roles and group memberships.

Open DevTools → Network, turn on **Preserve log**, and sign in. The browser
sends `POST /auth/login` and then asks `GET /me` for the profile. Reload the
tab to see how `GET /me` restores the profile from the cookie. Click **Record
activity** to see `POST /auth/activity`. Other clicks and key presses can also
report activity at most once a minute. Finally, use **Sign out** to see
`POST /auth/logout`.

Vite proxies these requests to FastAPI while the browser stays on
`localhost:5173`. This lets the browser send the same-origin session cookie
and lets the page read the CSRF header. FastAPI enforces a 15-minute idle
timeout and a 24-hour maximum from sign-in.

## Run the classified PDF demo

Run the setup commands above so Alembic applies the document migration before
`python -m app.seed_demo`. That seed configures Maya as a curator in Finance
and Ravi as an employee in Engineering. Both use the local demo password above.

1. Sign in as `maya@example.test`. In **Upload a PDF**, enter a title and
   choose a PDF of at most 10 MiB and 50 pages.
2. Upload one PDF as **Company** and link it to **AI Onboarding Assistant**.
   Upload a second as **Restricted**, select **Finance**, and use the same
   project. Each upload should return HTTP `201` and show **pending processing**.
3. Sign out and sign in as `ravi@example.test`. Confirm Ravi can open
   **AI Onboarding Assistant** and the upload form is absent.

The metadata endpoint returns `404` while a PDF is pending. The PostgreSQL
tests use a ready fixture to verify that Maya can read a Finance document and
Ravi receives `404` for the same document.
