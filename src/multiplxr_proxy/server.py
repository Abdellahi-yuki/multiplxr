import asyncio
import json
import logging
from urllib.parse import urljoin

import aiohttp
from aiohttp import web

from .config import Config, ModelRoute

log = logging.getLogger("multiplxr")


async def _find_model(body: bytes, cfg: Config) -> tuple[dict, ModelRoute]:
    try:
        data = json.loads(body) if body else {}
    except json.JSONDecodeError:
        data = {}

    model_name = data.get("model", "")

    if not model_name:
        if cfg.models:
            return data, cfg.models[0]
        raise web.HTTPBadRequest(text=json.dumps({"error": "no model specified"}))

    for m in cfg.models:
        if m.name == model_name:
            return data, m

    raise web.HTTPBadRequest(
        text=json.dumps({"error": f"unknown model '{model_name}'"})
    )


def _build_headers(req_headers: dict, route: ModelRoute, key: str) -> dict:
    stripped = {k: v for k, v in req_headers.items() if k.lower() not in ("host", "content-length")}

    if route.auth_header == "x-api-key":
        stripped["x-api-key"] = key
        if "anthropic-version" not in stripped:
            stripped["anthropic-version"] = "2023-06-01"
    elif route.auth_header == "api-key":
        stripped["api-key"] = key
    else:
        stripped["Authorization"] = f"Bearer {key}"

    return stripped


def _build_url(path: str, route: ModelRoute) -> str:
    base = route.base_url.rstrip("/") if route.base_url else ""
    return urljoin(base + "/", "/" + path) if base else ""


async def _forward(request: web.Request, cfg: Config, cancel_event: asyncio.Event | None = None) -> web.StreamResponse:
    path = request.match_info.get("path", "")
    body = await request.read()

    data, route = await _find_model(body, cfg)

    data["model"] = route.model
    modified_body = json.dumps(data).encode()
    url = _build_url(path, route)

    async with aiohttp.ClientSession() as session:
        while True:
            if cancel_event and cancel_event.is_set():
                return web.json_response({"error": "request cancelled"}, status=502)

            key_idx, wait = route.select_key()
            if wait > 0:
                log.info(f"  all keys cooling down, waiting {wait:.1f}s")
                await asyncio.sleep(wait)
                key_idx, wait = route.select_key()

            key = route.api_keys[key_idx]
            headers = _build_headers(dict(request.headers), route, key)

            log.info(
                f"-> {request.method} {url}  model={route.name} -> {route.model} "
                f"(key {key_idx + 1}/{route.key_count})"
            )
            log.debug(f"   provider={route.provider}  base={route.base_url}")
            log.debug(f"   body: {modified_body[:4096]}")

            try:
                req_task = asyncio.create_task(
                    session.request(
                        method=request.method,
                        url=url,
                        headers=headers,
                        data=modified_body,
                        timeout=aiohttp.ClientTimeout(total=600),
                        raise_for_status=False,
                    )
                )

                if cancel_event:
                    cancel_wait = asyncio.create_task(cancel_event.wait())
                    done, pending = await asyncio.wait(
                        [req_task, cancel_wait],
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for t in pending:
                        t.cancel()

                    if cancel_event.is_set():
                        try:
                            await req_task
                        except (asyncio.CancelledError, Exception):
                            pass
                        log.info(f"  drop: aborted request to {url}")
                        return web.json_response({"error": "request cancelled"}, status=502)

                    cancel_wait.cancel()

                async with await req_task as resp:
                    if resp.status != 429:
                        route.record_status(key_idx, resp.status)

                        response = web.StreamResponse(
                            status=resp.status,
                            headers={
                                k: v
                                for k, v in resp.headers.items()
                                if k.lower()
                                not in ("content-encoding", "content-length", "transfer-encoding")
                            },
                        )
                        await response.prepare(request)

                        response_body = bytearray()
                        async for chunk in resp.content:
                            if cancel_event and cancel_event.is_set():
                                break
                            response_body.extend(chunk)
                            try:
                                await response.write(chunk)
                            except ConnectionResetError:
                                break

                        await response.write_eof()

                        if resp.status >= 400:
                            log.warning(
                                f"<- {resp.status} {url} -> "
                                f"{response_body.decode(errors='replace')[:2048]}"
                            )
                        else:
                            log.info(f"<- {resp.status} {url} ({len(response_body)} bytes)")

                        return response

                    route.record_status(key_idx, 429)
                    log.warning(
                        f"429 on {route.name} (key {key_idx + 1}/{route.key_count}) "
                        f"- backoff now {route._backoff[key_idx]:.1f}s"
                    )
                    response_body = await resp.read()
                    log.debug(f"   429 body: {response_body.decode(errors='replace')[:512]}")

            except aiohttp.ClientError as e:
                log.error(f"Request failed: {e}")
                return web.json_response({"error": str(e)}, status=502)
            except Exception as e:
                log.error(f"Unexpected error: {e}")
                return web.json_response({"error": "internal proxy error"}, status=500)


async def _health(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def _models_endpoint(_request: web.Request, cfg: Config) -> web.Response:
    model_list = [
        {
            "id": m.name,
            "object": "model",
            "created": 0,
            "owned_by": m.provider or "unknown",
        }
        for m in cfg.models
    ]
    return web.json_response({"object": "list", "data": model_list})


def _make_app(cfg: Config, cancel_event: asyncio.Event | None = None) -> web.Application:
    app = web.Application()

    async def handler(request: web.Request) -> web.StreamResponse:
        return await _forward(request, cfg, cancel_event)

    async def models_handler(request: web.Request) -> web.Response:
        return await _models_endpoint(request, cfg)

    app.router.add_get("/health", _health)
    app.router.add_get("/v1/models", models_handler)
    app.router.add_route("*", "/{path:.*}", handler)
    return app


async def run(cfg: Config, stop_event: asyncio.Event | None = None, cancel_event: asyncio.Event | None = None) -> None:
    app = _make_app(cfg, cancel_event)

    runner = web.AppRunner(app)
    await runner.setup()

    host = cfg.host
    port = cfg.port
    site = web.TCPSite(runner, host, port)

    model_count = len(cfg.models)
    log.info(f"Proxy listening on http://{host}:{port}")
    log.info(f"Loaded {model_count} model(s)")
    for m in cfg.models:
        plural = "s" if m.key_count > 1 else ""
        log.info(f"  {m.name} -> {m.provider}/{m.model} @ {m.base_url or 'default'} ({m.key_count} key{plural})")

    log.info("Ready")

    await site.start()

    try:
        if stop_event is None:
            while True:
                await asyncio.sleep(3600)
        else:
            await stop_event.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        log.info("Shutting down...")
    finally:
        await runner.cleanup()
