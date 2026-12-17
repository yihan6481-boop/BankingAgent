"""Lazy registration for opt-in HTTP features."""

from importlib import import_module
import logging

from fastapi import FastAPI

from features import enabled

log = logging.getLogger(__name__)

PLUGINS = {
    "recall": "recall_bridge.routes",
    "assistance": "api.assistance",
    "voice": "api.voice",
    "billvision": "billvision.routes",
    "rag": "rag.routes",
}


def register_optional_plugins(app: FastAPI) -> None:
    registered = set()
    for feature, module in PLUGINS.items():
        if not enabled(feature):
            continue
        try:
            import_module(module).register(app)
            registered.add(feature)
        except ImportError as exc:
            log.warning("Optional feature %s unavailable (%s)", feature, exc.name)
    app.state.registered_plugins = frozenset(registered)
