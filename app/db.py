import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from .models import Base


def normalize_database_url(url):
    """Accept provider URLs as-is (Neon/Supabase give postgresql://...)."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


def default_database_url():
    # On Vercel the filesystem is read-only except /tmp, and /tmp is
    # EPHEMERAL: this SQLite fallback is only so the app boots for a
    # first look. Data in it resets on cold starts/redeploys.
    # Production MUST set DATABASE_URL to a free Postgres (Neon/Supabase).
    if os.environ.get("VERCEL"):
        return "sqlite:////tmp/growth_desk.db"
    return "sqlite:///./growth_desk.db"


DATABASE_URL = normalize_database_url(
    os.environ.get("DATABASE_URL", "").strip() or default_database_url())
if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(
        DATABASE_URL, connect_args={"check_same_thread": False})
else:
    # Serverless-friendly: no long-lived pool held by frozen functions.
    engine = create_engine(
        DATABASE_URL, poolclass=NullPool, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db():
    Base.metadata.create_all(engine)
    # Lightweight migration for databases created before the AI settings.
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    additions = {
        "businesses": [("ai_enabled", "BOOLEAN DEFAULT 1"),
                       ("ai_daily_limit", "INTEGER DEFAULT 50"),
                       ("slug", "VARCHAR(120) DEFAULT ''")],
        "users": [("role", "VARCHAR(20) DEFAULT 'Owner'"),
                  ("is_active", "BOOLEAN DEFAULT 1")],
        "drafts": [("source", "VARCHAR(20) DEFAULT 'template'")],
    }
    with engine.begin() as conn:
        for table, columns in additions.items():
            if table not in insp.get_table_names():
                continue
            existing = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in columns:
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
