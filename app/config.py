"""All settings come from environment variables, so no secret is ever in the code."""
import os

from dotenv import load_dotenv

load_dotenv()  # reads .env when you run locally

DATABASE_URL = os.getenv("DATABASE_URL") or "sqlite:///./twiggy.db"  # empty in .env means SQLite
# Neon gives "postgresql://..."; SQLAlchemy needs the driver named too.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

PORT = int(os.getenv("PORT", "8000"))
SELF_URL = os.getenv("SELF_URL", f"http://127.0.0.1:{PORT}")  # Genie calls its own MCP server here

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")
PRICE_IN_PER_M = float(os.getenv("PRICE_IN_PER_M", "0"))    # USD per million input tokens
PRICE_OUT_PER_M = float(os.getenv("PRICE_OUT_PER_M", "0"))  # USD per million output tokens

ENFORCE_HOURS = os.getenv("ENFORCE_HOURS", "true").lower() == "true"
SIM_STEP_SECONDS = int(os.getenv("SIM_STEP_SECONDS", "30"))  # time spent in each order status
STT_MODEL = os.getenv("STT_MODEL", "")  # speech-to-text model, for voice orders
CONFIRM_TTL_SECONDS = 600
HIGH_VALUE_LIMIT = 2000
MINUTES_PER_KM = 3  # assumes an average delivery speed of 20 km/h
