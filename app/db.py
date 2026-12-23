import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from .models import Base

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./growth_desk.db")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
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
