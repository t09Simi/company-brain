from app.auth import router as auth_router
from app.projects import router as projects_router
from app.documents import router as documents_router
from app.db import connect_database
from app.knowledge import router as knowledge_router
from app.opportunities import router as opportunities_router
from app.opportunity_interests import router as opportunity_interests_router

import psycopg
from fastapi import FastAPI, HTTPException

app = FastAPI()
app.include_router(auth_router)
app.include_router(projects_router, prefix="/api/v1")
app.include_router(documents_router, prefix="/api/v1")
app.include_router(knowledge_router, prefix="/api/v1")
app.include_router(opportunities_router, prefix="/api/v1")
app.include_router(opportunity_interests_router, prefix="/api/v1")

@app.get('/health/live')
async def read_main():
    return {"msg": "Status OK"}

@app.get("/health/ready")
def readiness():
    try:
        with connect_database() as connection:
            connection.execute("SELECT 1")

    except (KeyError, psycopg.Error) as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

    return {"status": "ready"}