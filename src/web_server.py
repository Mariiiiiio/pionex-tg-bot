"""儀表板的唯讀網頁。GET / 回 src/web/index.html，GET /dashboard.json 每次即時讀 Ora、bot 狀態檔和 Pionex。

對 Pionex 只打 GET。在 Docker 裡用 DASHBOARD_HOST=0.0.0.0，compose 只把埠開在主機的 127.0.0.1。

    python -m src.web_server
"""
from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Awaitable, Callable
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from src import ora
from src.config import settings
from src.dashboard import view
from src.pionex.client import PionexClient
from src.utils.exceptions import PionexAPIError

PAGE = Path(__file__).with_name("web") / "index.html"
TIMEOUT = 15
LAST: dict[str, dict[str, Any]] = {}  # 每個來源上一次成功的資料，讀取失敗時沿用


async def _pionex() -> dict[str, Any]:
    async with PionexClient(settings.pionex_api_key, settings.pionex_api_secret, settings.pionex_base_url) as c:
        pos, trig, spot, fut = await asyncio.gather(
            c._request("GET", "/uapi/v1/account/positions", signed=True),
            # ponytail: 只取最新 1000 張止損單；bot 的單比這更舊時會被誤判成缺止損，到時改成翻 nextPageCursor
            c._request("GET", "/uapi/v1/trade/allTriggers", params={"limit": 1000}, signed=True),
            c.list_spot_grid_orders("running"), c.list_bot_orders("futures_grid", "running"))
        bases = sorted({g["base"].removesuffix(".PERP") for g in fut})
        prices = await asyncio.gather(*(c.get_price(f"{b}_USDT_PERP") for b in bases))
    return {"positions": pos.get("positions") or [], "triggers": trig.get("triggers") or [], "grids": spot + fut,
            "prices": {b: float(p) for b, p in zip(bases, prices)}}


async def _state() -> dict[str, Any]:
    return ora.load_state()


FETCH: dict[str, Callable[[], Awaitable[Any]]] = {"ora": ora.all_events, "bot": _state, "pionex": _pionex}


def _why(e: BaseException) -> str:
    return e.api_message if isinstance(e, PionexAPIError) else (str(e) or type(e).__name__)[:120]


async def snapshot(fetch: dict[str, Callable[[], Awaitable[Any]]] = FETCH, now: str | None = None) -> dict[str, Any]:
    now = now or datetime.now().astimezone().isoformat(timespec="seconds")
    got = await asyncio.gather(*(asyncio.wait_for(f(), TIMEOUT) for f in fetch.values()), return_exceptions=True)
    sources = {}
    for name, r in zip(fetch, got):
        if isinstance(r, BaseException):
            prev = LAST.get(name)
            sources[name] = {"at": prev and prev["at"], "error": _why(r) + ("，顯示的是上一次的資料" if prev else "")}
        else:
            LAST[name] = {"at": now, "data": r}
            sources[name] = {"at": now, "error": None}
    data = {k: (LAST.get(k) or {}).get("data") for k in fetch}
    px = data["pionex"] or {"positions": [], "triggers": [], "grids": [], "prices": {}}
    return view(data["ora"] or [], data["bot"] or {"cursor": None, "done": [], "open": {}}, px["positions"], px["triggers"],
                px["grids"], mode=settings.ora_mode, max_open=settings.ora_max_open, sources=sources, updated=now,
                prices=px.get("prices"))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/":
            body, ctype = PAGE.read_bytes(), "text/html; charset=utf-8"
        elif path == "/dashboard.json":
            body, ctype = json.dumps(asyncio.run(snapshot()), ensure_ascii=False).encode(), "application/json; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        pass


if __name__ == "__main__":
    host, port = os.environ.get("DASHBOARD_HOST", "127.0.0.1"), int(os.environ.get("DASHBOARD_PORT", "8823"))
    print(f"儀表板：http://{host}:{port}/")
    HTTPServer((host, port), Handler).serve_forever()
