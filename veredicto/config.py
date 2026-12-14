"""Runtime configuration loaded from environment variables (.env).

The Anthropic SDK reads ANTHROPIC_API_KEY itself, so the key never passes through this module.
"""

import os

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://veredicto:veredicto@localhost:5432/veredicto"
)
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
ANTHROPIC_EFFORT = os.getenv("ANTHROPIC_EFFORT", "medium")
MAX_TOKENS = 16_000
MAX_AGENT_TURNS = 10
