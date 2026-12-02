from fastapi import FastAPI

app = FastAPI()

@app.get('/health/live')
async def read_main():
    return {"msg": "Status OK"}