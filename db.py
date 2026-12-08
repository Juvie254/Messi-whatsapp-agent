import os
import re

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

load_dotenv()


def _database_url() -> str:
    """
    Production: set DATABASE_URL to a hosted Postgres (Neon / Supabase) so data
    survives Render redeploys and restarts.
    Local dev: falls back to a SQLite file (DB_PATH, default ./agent.db).
    """
    url = os.getenv("DATABASE_URL", "").strip()
    if url:
        # Providers hand out "postgres://", "postgresql://" or "postgresql+psycopg2://".
        # Force the psycopg v3 driver, which is the one listed in requirements.txt.
        url = re.sub(r"^postgres(?:ql)?(?:\+\w+)?://", "postgresql+psycopg://", url)
        return url
    return f"sqlite:///{os.getenv('DB_PATH', './agent.db')}"


DATABASE_URL = _database_url()

if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
else:
    engine = create_engine(
        DATABASE_URL,
        pool_pre_ping=True,   # drop dead connections instead of crashing
        pool_recycle=300,
    )

SessionLocal = sessionmaker(bind=engine)

Base = declarative_base()
