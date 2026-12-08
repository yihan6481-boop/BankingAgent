"""Optional BankingAgent capabilities selected by process configuration."""

import os


def enabled(feature: str) -> bool:
    return os.getenv(f"BA_ENABLE_{feature.upper()}", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
