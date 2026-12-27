"""Vercel serverless entry point.

Vercel's Python runtime serves the ASGI ``app`` from this module; vercel.json
routes every path here. The same FastAPI app runs locally / on Render via
``uvicorn app.main:app`` — serverless differences (no background loops,
Postgres via DATABASE_URL, cron-driven checking) are detected inside
app.main from the environment, so there is one codebase for both.
"""
import os
import sys

# Make the project root importable regardless of the function's cwd.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.main import app  # noqa: E402,F401
