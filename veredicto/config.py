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

# USD per million tokens; cache_write assumes the 5-minute cache (1.25x input).
PRICES_PER_MILLION = {
    "claude-opus-5-5": {
        "input": "4.00",
        "output": "20.00",
        "cache_read": "0.20",
        "cache_write": "5.00",
    },
    "claude-sonnet-5-5": {
        "input": "2.00",
        "output": "10.00",
        "cache_read": "0.10",
        "cache_write": "2.50",
    },
    "claude-haiku-5-5": {
        "input": "0.10",
        "output": "0.50",
        "cache_read": "0.005",
        "cache_write": "0.125",
    },
}
