from importlib import import_module
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import plugins

PLUGIN_PATHS = {
    "recall": "/api/me/recall/settings",
    "assistance": "/api/seat/login",
    "voice": "/api/me/voice/capabilities",
    "billvision": "/api/me/bills",
    "rag": "/api/me/kb/documents",
}


@pytest.fixture(autouse=True)
def isolated_runtime(monkeypatch):
    monkeypatch.setenv("BA_ENV", "dev")
    monkeypatch.delenv("BA_PG_DSN", raising=False)
    monkeypatch.delenv("BA_PG_MIGRATION_DSN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("BA091_AUTH_MODE", "secure")
    monkeypatch.setenv("BA_STORAGE_BACKEND", "postgres")
    monkeypatch.setenv("BA_PAYMENT_AUTH_ENABLED", "0")
    for feature in PLUGIN_PATHS:
        monkeypatch.delenv(f"BA_ENABLE_{feature.upper()}", raising=False)


def test_core_routes_work_with_plugins_disabled():
    app = import_module("api.app").app
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        paths = client.get("/openapi.json").json()["paths"]
        internal_routes = {"/internal/build-info", "/internal/storage-status"}
        assert internal_routes <= {getattr(route, "path", None) for route in app.routes}
        assert not internal_routes.intersection(paths)
        assert not set(PLUGIN_PATHS.values()) & paths.keys()
        assert not any(path.startswith(("/api/v1/", "/api/v2/")) for path in paths)
        for route in (
            "/health",
            "/auth/login",
            "/auth/logout",
            "/me/read",
            "/me/data/query",
            "/me/payment-documents",
            "/me/dialogues",
        ):
            assert f"/api{route}" in paths

        assert client.post("/api/me/read", json={"tool": "get_cards"}).status_code == 401
        assert client.post("/api/auth/login", json={"unknown": "private-input"}).status_code == 422
        html = client.get("/ui/")
        assert html.status_code == 200
        assert "/ui/assets/" in html.text


@pytest.mark.parametrize("feature", PLUGIN_PATHS)
def test_plugin_flag_registers_only_the_selected_routes(monkeypatch, feature):
    monkeypatch.setenv(f"BA_ENABLE_{feature.upper()}", "1")
    app = FastAPI()
    if feature == "recall":
        from recall_bridge.worker import worker

        start = Mock()
        stop = Mock()
        monkeypatch.setattr(worker, "start", start)
        monkeypatch.setattr(worker, "stop", stop)

    plugins.register_optional_plugins(app)
    with TestClient(app):
        expected = {PLUGIN_PATHS[feature]}
        assert set(PLUGIN_PATHS.values()) & app.openapi()["paths"].keys() == expected
        if feature == "recall":
            start.assert_called_once_with()
            stop.assert_not_called()

    if feature == "recall":
        stop.assert_called_once_with()


def test_missing_optional_dependency_does_not_block_registration(monkeypatch):
    monkeypatch.setenv("BA_ENABLE_BILLVISION", "1")
    monkeypatch.setenv("BA_ENABLE_VOICE", "1")

    def load(name):
        if name == "billvision.routes":
            raise ModuleNotFoundError("optional dependency missing", name="optional_image_library")
        return import_module(name)

    monkeypatch.setattr(plugins, "import_module", load)
    app = FastAPI()
    plugins.register_optional_plugins(app)
    with TestClient(app):
        paths = app.openapi()["paths"]
        assert PLUGIN_PATHS["billvision"] not in paths
        assert PLUGIN_PATHS["voice"] in paths
