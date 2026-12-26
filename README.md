# Company Brain

Company Brain helps employees find internal projects, ask questions about documents they can access, and express interest in project opportunities. Project leads can review those submissions. The Knowledge Assistant returns source citations so users can check answers against the supporting excerpts.

## Hosted demo

The public HTTPS URL will be added here after deployment and smoke testing.

## Tech stack

| Component | Technology | Responsibility |
| --- | --- | --- |
| Web app | React, TypeScript, Vite, Node.js 22 | Project and opportunity search, PDF upload, Knowledge Assistant, and interest review |
| API | Python 3.14, FastAPI, Uvicorn, psycopg | Authentication, permissions, search, uploads, and answer orchestration |
| Data | PostgreSQL 17, pgvector, Alembic | Application data, document chunks, vector search, and schema migrations |
| Document worker | Python, PyMuPDF | Extracts selectable PDF text, creates chunks with page spans, and indexes the chunks |
| OpenAI | `text-embedding-3-small`, `gpt-4.1-mini` | Embeds chunks and questions, and generates answers from retrieved excerpts |
| Tooling | Docker Compose, pytest, GitHub Actions | Local services, backend tests, and CI builds |

The browser uses one origin for pages and API requests. The worker processes PDFs separately from the web request. The API filters retrieval by the signed-in user's document and project permissions before sending excerpts to OpenAI, then checks access again when serving a cited excerpt.

## Run locally

### 1. Prepare the checkout

Install Git and start Docker Desktop in Linux container mode with Docker Compose available. Use PowerShell 7 from the repository root. If you already have a checkout, open that directory and run the configuration command there.

```powershell
git clone https://github.com/t09Simi/company-brain.git
Set-Location company-brain
```

```powershell
if (-not (Test-Path -LiteralPath '.env')) { Copy-Item -LiteralPath '.env.example' -Destination '.env' }
```

Compose supplies `POSTGRES_HOST=db` and `POSTGRES_PORT=5432` to the API and worker. The root `.env` supplies `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD`. Set `OPENAI_API_KEY` there when you want to run the live Knowledge Assistant. Keep `.env` with your local secrets. [Docker Compose environment variables](https://docs.docker.com/compose/how-tos/environment-variables/set-environment-variables/)

### 2. Build, migrate, seed, and start

```powershell
docker compose up -d --wait db
docker compose build backend frontend
docker compose run --rm --no-deps backend python -m alembic upgrade head
docker compose run --rm --no-deps backend python -m app.seed_demo
docker compose run --rm --no-deps backend python -m app.seed_opportunities
docker compose up -d --wait backend frontend
```

Once Uvicorn is listening, check the API. The readiness endpoint should report `status: ready` and confirms the database connection.

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health/ready' -NoProxy
```

Open the app at port `5173`, sign in, and search to exercise the migrated, seeded application. [Local app](http://127.0.0.1:5173) · [Local API readiness](http://127.0.0.1:8000/health/ready)

The current checkout seeds Maya (`maya@example.test`) and Ravi (`ravi@example.test`) with the local demo password `CompanyBrainDemo-2026`. As Ravi, search for **AI Onboarding Assistant** in Projects and **Build an onboarding checklist** in Opportunities. The Harbor Operations interview dataset is added separately before the hosted interview deployment.

### 3. Enable live PDF indexing and answers

After setting `OPENAI_API_KEY` in `.env`, run the following command. Use a funded OpenAI project with access to both models in the stack table.

```powershell
docker compose up -d --build --wait backend document-worker
docker compose logs --tail 100 document-worker
```

Sign in as Maya. Upload a fictional PDF with selectable text using **Upload a PDF**. The app accepts up to 10 MiB and 50 pages per file. Attach it to a project, wait for the document to become `ready`, and use **Ask about this project** to submit a question the PDF answers. Open the source preview to check the cited excerpt. Indexing sends PDF chunks to OpenAI. A question sends its text for embedding and the retrieved excerpts for answer generation.

### 4. Inspect or stop the stack

```powershell
docker compose ps
docker compose logs --tail 100 backend document-worker
docker compose down
```

`docker compose down` stops the services and keeps the database volume for the next run.

## Tests and build

GitHub Actions runs the backend pytest suite and the frontend production build. The default backend test command skips PostgreSQL integration tests. Those tests use `RUN_POSTGRES_TESTS=1` and PostgreSQL settings pointing at a disposable test database.

Run the backend suite in the built API image from the repository root. The read-only mount makes the local backend source and tests available inside the container.

```powershell
$backendPath = (Resolve-Path -LiteralPath 'backend').Path
docker compose run --rm --no-deps -e OPENAI_API_KEY= -e PYTHONDONTWRITEBYTECODE=1 `
  -v "${backendPath}:/app:ro" backend python -m pytest -q -p no:cacheprovider
```

Build the production frontend with Node.js 22 from the repository root. Publish the resulting `frontend/dist/` directory through the production web service. [Vite static deployment](https://vite.dev/guide/static-deploy.html)

```powershell
Push-Location frontend
npm ci
npm run build
Pop-Location
```


