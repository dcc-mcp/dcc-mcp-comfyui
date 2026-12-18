"""Regression coverage for out-of-order live canvas requests."""

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web


@pytest.fixture
def canvas(monkeypatch):
    routes = web.RouteTableDef()
    monkeypatch.setitem(
        sys.modules, "server", SimpleNamespace(PromptServer=SimpleNamespace(instance=SimpleNamespace(routes=routes)))
    )
    path = Path(__file__).parents[1] / "src/dcc_mcp_comfyui/comfyui_custom_nodes/dcc_mcp_sync/live_canvas.py"
    spec = importlib.util.spec_from_file_location("live_canvas_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_guard", lambda *args, **kwargs: None)
    monkeypatch.setattr(module.time, "monotonic", lambda: 100.0)
    return module


async def send(module, monkeypatch, publisher, **payload):
    monkeypatch.setattr(module, "_publish_payload", AsyncMock(return_value={"publisher": publisher, **payload}))
    return await module.publish_live_canvas(None)


@pytest.mark.asyncio
async def test_late_publish_cannot_restore_stopped_snapshot(canvas, monkeypatch):
    graph = {"nodes": [], "links": []}
    await send(canvas, monkeypatch, "old", canvas=graph)
    await send(canvas, monkeypatch, "old", stop=True)
    assert canvas._active() is None
    response = await send(canvas, monkeypatch, "old", canvas=graph)
    assert response.status == 204
    assert canvas._active() is None
    await send(canvas, monkeypatch, "new", canvas=graph)
    await send(canvas, monkeypatch, "old", canvas=graph)
    assert canvas._active()[0] == "new"


@pytest.mark.asyncio
async def test_stop_before_first_publish_and_tombstone_expiry(canvas, monkeypatch):
    graph = {"nodes": [], "links": []}
    await send(canvas, monkeypatch, "old", stop=True)
    await send(canvas, monkeypatch, "old", canvas=graph)
    assert canvas._active() is None
    monkeypatch.setattr(canvas.time, "monotonic", lambda: 109.0)
    await send(canvas, monkeypatch, "old", canvas=graph)
    assert not canvas._stopped_publishers
    assert canvas._active()[0] == "old"


@pytest.mark.asyncio
async def test_stop_from_another_publisher_keeps_active_snapshot(canvas, monkeypatch):
    graph = {"nodes": [], "links": []}
    await send(canvas, monkeypatch, "active", canvas=graph)
    await send(canvas, monkeypatch, "other", stop=True)
    assert canvas._active()[0] == "active"
    with pytest.raises(web.HTTPConflict):
        await send(canvas, monkeypatch, "third", canvas=graph)
