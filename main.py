"""TVBox 扫源台 —— FastAPI 后端。

路由分两层：
  前台 /            公开只读（状态、源库、订阅、下载）
  后台 /admin       需登录（扫描、参数、种子、导出、日志）
"""
import asyncio
import json
import os
import secrets
import time
from contextlib import asynccontextmanager
from urllib.parse import quote

import httpx

from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

import auth
import backup
import config as appconfig
import exporter
import scanner
import smart
from seeds import API_SEEDS, CONFIG_SEEDS
from store import store

BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
VERSION = open(os.path.join(BASE, "VERSION"), encoding="utf-8").read().strip()

PUBLIC_PREFIX = ("/", "/login", "/admin", "/sub/", "/static", "/api/public", "/api/login",
                 "/api/logout", "/api/me", "/favicon.ico")


def ensure_seeds():
    """内置种子增量同步（不会覆盖用户新增的地址）。"""
    for url, note in CONFIG_SEEDS:
        store.add_seed(url, "config", note)
    for api in API_SEEDS:
        store.add_seed(api, "api", "内置接口池")


def sub_token() -> str:
    tok = store.get_setting("sub_token")
    if not tok:
        tok = secrets.token_urlsafe(8)
        store.set_setting("sub_token", tok)
    return tok


async def auto_loop():
    """定时巡检：默认每 6 小时复检一次。"""
    await asyncio.sleep(2)
    if store.stats()["total"] == 0:
        await scanner.manager.start("init")
    while True:
        await asyncio.sleep(60)
        try:
            if not store.get_setting("auto_scan", True):
                continue
            if scanner.manager.state["running"]:
                continue
            hours = float(store.get_setting("interval_hours", 6))
            last = store.get_setting("last_scan_ts", 0) or 0
            if time.time() - last > hours * 3600:
                await scanner.manager.start("auto")
        except Exception:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_seeds()
    sub_token()
    store.mark_stale_scans()
    plain = auth.ensure_password()
    if plain:
        print(f"[TVBox 扫源台] 已生成后台密码：{plain}（保存在 data/admin_password.txt）", flush=True)
    last = store.list_scans(1)
    if last:
        r = last[0]
        scanner.manager.state.update({
            "phase": "done" if r["status"] == "done" else "idle",
            "done": r["probed"] or 0, "total": r["total"] or 0,
            "alive": r["alive"] or 0, "configs": r["configs"] or 0,
            "message": "上次巡检完成" if r["status"] == "done" else "等待扫描",
        })
    backup.start_loop(store.path)
    task = asyncio.create_task(auto_loop())
    yield
    task.cancel()
    # 关停前再落一次快照：休眠/重启前平台只给几十秒宽限，超时就放弃，不阻塞退出
    try:
        await asyncio.wait_for(asyncio.to_thread(backup.upload, store.path, True), timeout=20)
    except Exception:
        pass


app = FastAPI(title="TVBox 扫源台", lifespan=lifespan)


# ------------------------------------------------------------------ 鉴权
def admin(request: Request):
    return auth.require_admin(request)


@app.post("/api/login")
async def login(payload: dict, request: Request):
    pw = (payload or {}).get("password") or ""
    if not auth.check_password(pw):
        await asyncio.sleep(0.6)   # 简单延时，压一下爆破速度
        raise HTTPException(401, "密码错误")
    sid = auth.create_session()
    resp = JSONResponse({"ok": True, "version": VERSION})
    auth.set_cookie(resp, sid, secure=request.url.scheme == "https")
    return resp


@app.post("/api/logout")
async def logout(request: Request):
    sid = auth.current_sid(request)
    if sid:
        auth.destroy_session(sid)
    resp = JSONResponse({"ok": True})
    auth.clear_cookie(resp)
    return resp


@app.get("/api/me")
async def me(request: Request):
    return {"authed": auth.is_authed(request), "version": VERSION}


@app.post("/api/password")
async def change_password(payload: dict, request: Request, _=Depends(admin)):
    new = (payload or {}).get("new_password") or ""
    if len(new) < 6:
        raise HTTPException(400, "新密码至少 6 位")
    auth.set_password(new)
    sid = auth.create_session()   # 改密后当前会话重新签发，其它会话失效
    resp = JSONResponse({"ok": True})
    auth.set_cookie(resp, sid, secure=request.url.scheme == "https")
    return resp


# ------------------------------------------------------------------ 公开接口（前台）
def _public_overview(request: Request):
    st = store.stats()
    cfg = appconfig.load()
    base = str(request.base_url).rstrip("/")
    return {
        "version": VERSION,
        "stats": st,
        "lives": store.live_stats(),
        "state": {k: scanner.manager.state.get(k) for k in
                  ("running", "phase", "done", "total", "alive", "message", "started")},
        "top": store.top_sites(10),
        "sub_url": f"{base}/sub/{sub_token()}.json",
        "last_update": store.get_setting("last_scan_ts", 0) or 0,
        "readonly": True,
    }


@app.get("/api/public/overview")
async def public_overview(request: Request):
    return _public_overview(request)


@app.get("/api/public/sites")
async def public_sites(status: str = "all", q: str = "", sort: str = "score",
                       limit: int = Query(50, le=200), offset: int = 0):
    return store.list_sites(status=status, q=q, sort=sort, limit=limit, offset=offset)


@app.get("/api/public/lives")
async def public_lives(status: str = "all", q: str = "",
                       limit: int = Query(50, le=200), offset: int = 0):
    return store.list_lives(status=status, q=q, limit=limit, offset=offset)


# ------------------------------------------------------------------ 后台接口
@app.get("/api/overview")
async def overview(request: Request, _=Depends(admin)):
    st = store.stats()
    tok = sub_token()
    base = str(request.base_url).rstrip("/")
    cfg = appconfig.load()
    return {
        "version": VERSION,
        "config": {"concurrency": cfg["concurrency"], "timeout": cfg["timeout"],
                   "discovery": cfg["discovery"], "search_check": cfg["search_check"],
                   "code_search": cfg["code_search"]},
        "stats": st,
        "lives": store.live_stats(),
        "state": scanner.manager.state,
        "top": store.top_sites(10),
        "sub_url": f"{base}/sub/{tok}.json",
        "auto_scan": cfg["auto_scan"],
        "interval_hours": cfg["interval_hours"],
    }


@app.get("/api/lives")
async def lives(status: str = "all", q: str = "", limit: int = Query(60, le=300),
                offset: int = 0, _=Depends(admin)):
    return store.list_lives(status=status, q=q, limit=limit, offset=offset)


@app.get("/api/sites")
async def sites(status: str = "all", q: str = "", sort: str = "score",
                limit: int = Query(50, le=500), offset: int = 0, _=Depends(admin)):
    return store.list_sites(status=status, q=q, sort=sort, limit=limit, offset=offset)


@app.post("/api/scan")
async def start_scan(payload: dict = None, _=Depends(admin)):
    payload = payload or {}
    urls = payload.get("urls") or []
    if isinstance(urls, str):
        urls = [u.strip() for u in urls.replace("\n", ",").split(",") if u.strip()]
    res = await scanner.manager.start(payload.get("mode", "manual"), urls)
    if not res.get("ok"):
        raise HTTPException(409, res.get("msg", "扫描进行中"))
    return res


@app.post("/api/scan/stop")
async def stop_scan(_=Depends(admin)):
    scanner.manager.stop()
    return {"ok": True}


@app.get("/api/scans")
async def scans(_=Depends(admin)):
    return store.list_scans(40)


@app.get("/api/logs")
async def logs(_=Depends(admin)):
    return scanner.manager.logs[-80:]


@app.get("/api/seeds")
async def seeds(_=Depends(admin)):
    return store.list_seeds()


@app.post("/api/seeds")
async def add_seed(payload: dict, _=Depends(admin)):
    url = (payload.get("url") or "").strip()
    if not url.startswith("http"):
        raise HTTPException(400, "请输入合法的 http(s) 地址")
    kind = payload.get("kind")
    if not kind:
        low = url.lower()
        if low.endswith((".m3u", ".m3u8")) or "m3u" in low:
            kind = "live"
        elif "api.php" in low or "apijson" in low or "provide/vod" in low:
            kind = "api"
        else:
            kind = "config"
    store.add_seed(url, kind, payload.get("note", "手动添加"))
    return {"ok": True}


@app.delete("/api/seeds/{sid}")
async def del_seed(sid: int, _=Depends(admin)):
    store.delete_seed(sid)
    return {"ok": True}


@app.post("/api/seeds/{sid}/toggle")
async def toggle_seed(sid: int, payload: dict, _=Depends(admin)):
    store.toggle_seed(sid, bool(payload.get("enabled")))
    return {"ok": True}


@app.get("/api/config")
async def get_config(_=Depends(admin)):
    return {"version": VERSION, "config": appconfig.public(appconfig.load())}


@app.post("/api/config")
async def set_config(payload: dict, _=Depends(admin)):
    cfg = appconfig.save(payload or {})
    return {"ok": True, "config": appconfig.public(cfg)}


@app.post("/api/inspect")
async def inspect(payload: dict, _=Depends(admin)):
    url = (payload.get("url") or "").strip()
    if not url:
        raise HTTPException(400, "请输入网址")
    cfg = appconfig.load()
    async with httpx.AsyncClient(timeout=float(cfg["timeout"]), verify=False,
                                 follow_redirects=True,
                                 headers={"User-Agent": "okhttp/3.12.0"}) as client:
        res = await smart.inspect_url(client, url, float(cfg["timeout"]))
    res["url"] = url
    return res


@app.get("/api/settings")
async def get_settings(_=Depends(admin)):
    cfg = appconfig.load()
    return {
        "auto_scan": cfg["auto_scan"],
        "github_discovery": cfg["discovery"],
        "interval_hours": cfg["interval_hours"],
        "sub_token": sub_token(),
        "api_token_set": auth.has_api_token(),
    }


@app.post("/api/settings")
async def set_settings(payload: dict, _=Depends(admin)):
    patch = {}
    if "auto_scan" in payload:
        patch["auto_scan"] = payload["auto_scan"]
    if "github_discovery" in payload:
        patch["discovery"] = payload["github_discovery"]
    if "interval_hours" in payload:
        patch["interval_hours"] = payload["interval_hours"]
    if patch:
        appconfig.save(patch)
    if payload.get("rotate_token"):
        store.set_setting("sub_token", secrets.token_urlsafe(8))
    out = {"ok": True, "sub_token": sub_token()}
    # 远程令牌：只在生成这一刻返回明文，之后只存哈希
    if payload.get("rotate_api_token"):
        plain = "tvb_" + secrets.token_urlsafe(24)
        auth.set_api_token(plain)
        out["api_token"] = plain
    elif payload.get("clear_api_token"):
        auth.clear_api_token()
        out["api_token"] = ""
    out["api_token_set"] = auth.has_api_token()
    return out


# ------------------------------------------------------------------ 备份
@app.get("/api/backup")
async def backup_status(_=Depends(admin)):
    return backup.status()


@app.post("/api/backup/run")
async def backup_run(_=Depends(admin)):
    ok = backup.upload(store.path, force=True)
    return {"ok": ok, **backup.status()}


# ------------------------------------------------------------------ 导出
def _fname(ext: str) -> str:
    return f"tvbox-sources-v{VERSION}-{time.strftime('%Y%m%d-%H%M')}.{ext}"


def _attach(data, media: str, ext: str, download: bool = True):
    headers = {}
    if download:
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(_fname(ext))}"
    return Response(data, media_type=media, headers=headers)


@app.get("/api/preview")
async def preview(limit: int = 200, min_score: float = 0, tag: int = 0, _=Depends(admin)):
    return exporter.build_config(limit=limit, min_score=min_score, tag=bool(tag))


@app.get("/api/export")
async def export(fmt: str = "json", limit: int = 0, min_score: float = -1,
                 tag: int = 0, download: int = 1):
    cfg = appconfig.load()
    limit = limit or int(cfg.get("export_limit", 200))
    if min_score < 0:
        min_score = float(cfg.get("export_min_score", 0))
    if fmt in ("zip", "all"):
        return _attach(exporter.build_zip(limit, min_score), "application/zip", "zip", bool(download))
    if fmt == "txt":
        return _attach(exporter.build_txt(limit, min_score).encode("utf-8"),
                       "text/plain; charset=utf-8", "txt", bool(download))
    if fmt == "csv":
        return _attach(("\ufeff" + exporter.build_csv(limit, min_score)).encode("utf-8"),
                       "text/csv; charset=utf-8", "csv", bool(download))
    if fmt == "m3u":
        return _attach(exporter.build_m3u(200).encode("utf-8"),
                       "audio/x-mpegurl; charset=utf-8", "m3u", bool(download))
    if fmt == "lives":
        return _attach(exporter.build_lives_txt(200).encode("utf-8"),
                       "text/plain; charset=utf-8", "txt", bool(download))
    return _attach(exporter.build_json_pretty(limit, min_score, bool(tag)).encode("utf-8"),
                   "application/json; charset=utf-8", "json", bool(download))


@app.get("/sub/{token}.json")
async def subscription(token: str):
    if token != sub_token():
        raise HTTPException(404, "订阅不存在")
    cfg = exporter.build_config(limit=500, min_score=0)
    return JSONResponse(cfg, headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------------ WebSocket
@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    scanner.manager.subs.add(ws)
    try:
        await ws.send_json({"type": "hello", "state": scanner.manager.state,
                            "logs": scanner.manager.logs[-40:]})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        scanner.manager.subs.discard(ws)


# ------------------------------------------------------------------ 页面
def _page(name: str) -> HTMLResponse:
    path = os.path.join(STATIC, name)
    with open(path, encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.get("/", response_class=HTMLResponse)
async def public_index():
    return _page("public.html")


@app.get("/login", response_class=HTMLResponse)
async def login_page():
    return _page("login.html")


@app.get("/admin", response_class=HTMLResponse)
async def admin_page():
    return _page("index.html")


@app.get("/favicon.ico")
async def favicon():
    return Response(status_code=204)


app.mount("/static", StaticFiles(directory=STATIC), name="static")
