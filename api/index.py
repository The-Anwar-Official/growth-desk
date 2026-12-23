"""Vercel Python (serverless) entrypoint for Growth Desk.

Vercel imports ``app`` from this module and serves it as an ASGI app.
All routes are rewritten here by ``vercel.json``.

Configuration comes only from environment variables set in the Vercel
dashboard: ``DATABASE_URL`` (free Postgres, e.g. Neon/Supabase),
``GEMINI_API_KEY`` (optional, free tier) and ``COOKIE_SECURE=1``.
No secret is ever stored in code or in this repository.
"""
import sys
from pathlib import Path

# Make the project root importable no matter where the function starts.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import init_db  # noqa: E402
from app.main import app  # noqa: E402,F401

# Serverless functions do not reliably run ASGI startup events, so make
# sure the tables exist on cold start. create_all is idempotent.
init_db()
