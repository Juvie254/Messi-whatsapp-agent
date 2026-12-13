from dotenv import load_dotenv

load_dotenv()  # must run before the other imports read environment variables

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from config import router as config_router
from dashboard import router as dashboard_router
from init_db import init_db
from webhooks import router as webhook_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create tables on startup (also creates new tables added later)
    init_db()
    yield


app = FastAPI(title="Inbox Conversion Agent", lifespan=lifespan)

app.include_router(webhook_router)
app.include_router(dashboard_router)
app.include_router(config_router)


@app.get("/")
async def health():
    return {"status": "ok"}
