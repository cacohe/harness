from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import Response

_UI_ROUTES = ("/", "/tasks", "/permissions", "/audit", "/archived")
_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' data:; font-src 'self'; frame-ancestors 'none'; object-src 'none'; "
    "base-uri 'none'; form-action 'none'"
)
_SECURITY_HEADERS = {
    "Content-Security-Policy": _CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


def mount_web_ui(app: FastAPI, *, root: Path) -> None:
    resolved_root = root.resolve(strict=True)
    if root.is_symlink():
        raise ValueError("Web asset root must not be a link")
    index = _safe_file(resolved_root, "index.html")
    manifest = _manifest(resolved_root)

    async def shell() -> Response:
        return Response(
            index.read_bytes(),
            media_type="text/html",
            headers={**_SECURITY_HEADERS, "Cache-Control": "no-store"},
        )

    async def asset(asset_path: str) -> Response:
        relative = f"assets/{asset_path}"
        if relative not in manifest:
            return Response(status_code=404)
        selected = _safe_file(resolved_root, relative)
        media_type = mimetypes.guess_type(selected.name)[0] or "application/octet-stream"
        return Response(
            selected.read_bytes(),
            media_type=media_type,
            headers={
                **_SECURITY_HEADERS,
                "Cache-Control": "public, max-age=31536000, immutable",
            },
        )

    for route in _UI_ROUTES:
        app.add_api_route(route, shell, methods=["GET"], include_in_schema=False)
    app.add_api_route(
        "/assets/{asset_path:path}", asset, methods=["GET"], include_in_schema=False
    )


def _manifest(root: Path) -> frozenset[str]:
    path = _safe_file(root, ".vite/manifest.json")
    if path.stat().st_size > 1_048_576:
        raise ValueError("Web manifest is too large")
    try:
        value: Any = json.loads(path.read_bytes())
    except (ValueError, RecursionError):
        raise ValueError("Web manifest is invalid") from None
    assets: set[str] = set()

    def collect(item: Any) -> None:
        if isinstance(item, dict):
            for nested in item.values():
                collect(nested)
        elif isinstance(item, list):
            for nested in item:
                collect(nested)
        elif isinstance(item, str) and item.startswith("assets/"):
            assets.add(item)

    collect(value)
    for relative in assets:
        _safe_file(root, relative)
    return frozenset(assets)


def _safe_file(root: Path, relative: str) -> Path:
    if not relative or "\\" in relative:
        raise ValueError("Invalid Web asset path")
    selected = (root / relative).resolve(strict=True)
    if not selected.is_relative_to(root) or not selected.is_file() or selected.is_symlink():
        raise ValueError("Invalid Web asset path")
    return selected
