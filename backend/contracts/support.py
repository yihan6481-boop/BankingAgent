from typing import Literal

from pydantic import ConfigDict

from .base import StrictModel


class SupportView(StrictModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["human_service"] = "human_service"
    state: Literal["idle", "waiting", "connected", "no_agents", "disconnected", "ended"] = "idle"
    automation_paused: bool = False
    human_connected: bool = False
    case_id: str | None = None
