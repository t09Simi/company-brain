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

## Run the grounded answer demo

Complete the local setup above, set `OPENAI_API_KEY` in your local `.env`, and
start the backend and document worker.

```powershell
docker compose up -d --build --wait backend document-worker
```

Upload a fictional PDF with selectable text and wait for it to finish indexing.
Use a Company document Ravi can read, and ask a question the PDF answers. The
answer service sends the question and matching excerpts to the provider.

`POST /api/v1/knowledge/ask` requires a session cookie and the `X-CSRF-Token`
header from sign-in. The JSON body takes a `question` of 1–2,000 characters after
trimming. Include a `project_id` from `GET /api/v1/projects` to search only
documents linked to that project. Omit it to search across documents the
signed-in user can read.

Run this from PowerShell to ask a question and open the first cited excerpt.

```powershell
$cb10Base = "http://localhost:8000"
$cb10LoginBody = @{
    email = "ravi@example.test"
    password = "CompanyBrainDemo-2026"
} | ConvertTo-Json -Compress
$cb10Login = Invoke-WebRequest -Method Post -Uri "$cb10Base/auth/login" `
    -ContentType "application/json" -Body $cb10LoginBody -SessionVariable cb10Session

$cb10Answer = Invoke-RestMethod -Method Post -Uri "$cb10Base/api/v1/knowledge/ask" `
    -WebSession $cb10Session `
    -Headers @{ "X-CSRF-Token" = @($cb10Login.Headers["X-CSRF-Token"])[0] } `
    -ContentType "application/json" `
    -Body (@{ question = "When does onboarding start?" } | ConvertTo-Json -Compress)
$cb10Answer | ConvertTo-Json -Depth 5

if ($cb10Answer.status -eq "answered") {
    $cb10Citation = $cb10Answer.citations[0]
    $cb10PreviewUrl = "$cb10Base/api/v1/documents/$($cb10Citation.document_id)/chunks/$($cb10Citation.ordinal)"
    Invoke-RestMethod -Uri $cb10PreviewUrl -WebSession $cb10Session
}
```

| HTTP | Result |
| --- | --- |
| `200` | `answered` includes answer text and citations with `document_id` and `ordinal`. The preview returns the cited excerpt and page spans after checking access again. |
| `200` | `insufficient_evidence` means no authorized excerpts met the relevance cutoff. |
| `200` | `access_revoked` or `invalid_provider_response` means the answer was withheld. |
| `401` / `403` | A valid session is required. The request must also pass the same-origin and CSRF checks. |
| `404` | The requested project is unavailable to the signed-in user. |
| `422` | The request body is invalid. |
| `503` | The answer service is temporarily unavailable. |
