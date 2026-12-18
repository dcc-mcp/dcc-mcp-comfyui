"""Opt-in, loopback-only snapshots of the active workflow topology."""

from __future__ import annotations

import ipaddress
import json
import math
import time
from urllib.parse import urlsplit
from uuid import UUID

from aiohttp import web
from server import PromptServer

_ROUTE = "/dcc-mcp-sync/live-canvas"
_TTL_SECONDS = 8
_MAX_BYTES = 256 * 1024
_snapshot: tuple[str, float, dict] | None = None
_stopped_publishers: dict[str, float] = {}


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _guard(request: web.Request, *, publisher: bool = False) -> None:
    host = urlsplit(f"//{request.host}").hostname or ""
    if not _loopback(request.remote or "") or not _loopback(host):
        raise web.HTTPForbidden(text="Live canvas requires a loopback connection")
    if publisher and request.headers.get("Origin") != f"{request.scheme}://{request.host}":
        raise web.HTTPForbidden(text="Canvas publishers must use the ComfyUI origin")


def _active() -> tuple[str, float, dict] | None:
    if _snapshot is not None and time.monotonic() - _snapshot[1] < _TTL_SECONDS:
        return _snapshot
    return None


def _id(value: object) -> str:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        raise ValueError("Invalid canvas ID")
    result = str(value)
    if not result or len(result) > 96:
        raise ValueError("Invalid canvas ID")
    return result


def _pair(value: object, *, size: bool = False) -> list[float]:
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("Invalid canvas coordinates")
    minimum = 1 if size else -1_000_000
    maximum = 10_000 if size else 1_000_000
    if not all(
        isinstance(item, (int, float))
        and not isinstance(item, bool)
        and minimum <= item <= maximum
        and math.isfinite(item)
        for item in value
    ):
        raise ValueError("Canvas coordinates are outside the supported range")
    return value


def _topology(value: object) -> dict:
    if not isinstance(value, dict):
        raise ValueError("Canvas must be an object")
    nodes, links = value.get("nodes"), value.get("links")
    if not isinstance(nodes, list) or len(nodes) > 400 or not isinstance(links, list) or len(links) > 800:
        raise ValueError("Live canvas supports up to 400 nodes and 800 links")
    projected = []
    ids: set[str] = set()
    for node in nodes:
        node_id = _id(node["id"])
        title = node["title"]
        if node_id in ids or not isinstance(title, str) or not 0 < len(title) <= 96:
            raise ValueError("Invalid or duplicate canvas node")
        ids.add(node_id)
        projected.append(
            {"id": node_id, "title": title, "position": _pair(node["position"]), "size": _pair(node["size"], size=True)}
        )
    connections = [(_id(link["source"]), _id(link["target"])) for link in links]
    if any(source not in ids or target not in ids for source, target in connections):
        raise ValueError("Canvas link references a missing node")
    return {"nodes": projected, "links": [{"source": source, "target": target} for source, target in connections]}


@PromptServer.instance.routes.get(_ROUTE)
async def read_live_canvas(request: web.Request) -> web.Response:
    _guard(request)
    current = _active()
    payload = {"status": "live", "canvas": current[2]} if current else {"status": "idle", "canvas": None}
    return web.json_response(payload, headers={"Cache-Control": "no-store"})


async def _publish_payload(request: web.Request) -> dict:
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    data = bytearray()
    async for chunk in request.content.iter_chunked(4096):
        data.extend(chunk)
        if len(data) > _MAX_BYTES:
            raise web.HTTPRequestEntityTooLarge(max_size=_MAX_BYTES, actual_size=len(data))
    try:
        payload = json.loads(data)
        payload["publisher"] = str(UUID(payload["publisher"]))
        return payload
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise web.HTTPBadRequest(text="Invalid canvas publisher") from error


@PromptServer.instance.routes.post(_ROUTE)
async def publish_live_canvas(request: web.Request) -> web.Response:
    global _snapshot
    _guard(request, publisher=True)
    payload = await _publish_payload(request)
    publisher = payload["publisher"]
    now = time.monotonic()
    for stopped, expires in list(_stopped_publishers.items()):
        if expires <= now:
            del _stopped_publishers[stopped]
    current = _active()
    if payload.get("stop") is True:
        _stopped_publishers[publisher] = now + _TTL_SECONDS
        if current and current[0] == publisher:
            _snapshot = None
        return web.Response(status=204)
    if publisher in _stopped_publishers:
        return web.Response(status=204)
    if current and current[0] != publisher:
        raise web.HTTPConflict(text="Another ComfyUI tab is already sharing")
    try:
        graph = _topology(payload["canvas"])
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
        raise web.HTTPBadRequest(text="Invalid canvas topology") from error
    _snapshot = (publisher, time.monotonic(), graph)
    return web.Response(status=204)
