import os

import psycopg
from fastapi import FastAPI, HTTPException

app = FastAPI()

@app.get('/health/live')
async def read_main():
    return {"msg": "Status OK"}

@app.get("/health/ready")
def readiness():
    try:
        with psycopg.connect(
            host=os.environ["POSTGRES_HOST"],
            port=os.environ["POSTGRES_PORT"],
            dbname=os.environ["POSTGRES_DB"],
            user=os.environ["POSTGRES_USER"],
            password=os.environ["POSTGRES_PASSWORD"],
            connect_timeout=2,
            options="-c statement_timeout=2000",
        ) as connection:
            connection.execute("SELECT 1")
    except (KeyError, psycopg.Error) as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc

    return {"status": "ready"}