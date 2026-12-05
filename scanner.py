"""TVBox 扫源引擎：采集配置 -> 归一化去重 -> 并发探测 -> 评分排序。"""
import asyncio
import json
import math
import re
import time
import uuid
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx

import config as appconfig
from seeds import API_SEEDS, CONFIG_SEEDS, LIVE_SEEDS
from store import store
from discovery import Discovery
from disguise import find_hidden_config
from live import probe_playlist

UA = "okhttp/3.12.0"
PROBE_CONCURRENCY = 40
MAX_DEPTH = 2
TIMEOUT = httpx.Timeout(10.0, connect=6.0)

DECOR = "★☆♥♡●○◆◇■□▲△┃丨¦"
DROP_Q = {"ac", "pg", "wd", "t", "at", "pagesize", "page"}


# ---------------------------------------------------------------- helpers
def clean_name(name: str) -> str:
    n = name or ""
    n = re.sub(f"[{DECOR}]", "", n)
    n = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]", "", n)
    n = re.sub(r"[\[【(（]\s*(直连|FQ|蓝光|无广|采集|官源|优质|独家)?\s*[\]】)）]", "", n)
    n = n.replace("•", "·")
    n = re.sub(r"\s*·\s*", "·", n)
    n = re.sub(r"\s+", " ", n).strip(" -_|/·")
    return n or "未命名源"


def pretty_host(host: str) -> str:
    h = (host or "").split(":")[0]
    h = re.sub(r"^(api|www|json|cj|caiji)\.", "", h)
    base = h.split(".")[0]
    return base or host or "采集站"


def normalize_api(api: str) -> Tuple[str, str]:
    """返回 (api_key, 规范化 api)。key 忽略协议差异，便于 http/https 去重。"""
    a = re.sub(r"\s+", "", api.strip())
    try:
        p = urlsplit(a)
    except Exception:
        return a, a
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k.lower() not in DROP_Q]
    path = p.path.rstrip("/")
    key = p.netloc.lower() + path + ("?" + urlencode(q) if q else "")
    return key, urlunsplit((p.scheme, p.netloc, path, urlencode(q), ""))


def is_cms_api(api: str) -> bool:
    if not api.lower().startswith("http"):
        return False
    low = api.lower()
    return ("api.php" in low or "apijson" in low or "provide/vod" in low
            or "/api/" in low or low.rstrip("/").endswith(".php"))


def is_local_url(u: str) -> bool:
    try:
        h = urlsplit(u).hostname or ""
    except Exception:
        return True
    return (h in ("127.0.0.1", "localhost", "0.0.0.0", "")
            or h.startswith(("192.168.", "10.", "172.16.", "172.17.", "172.18.", "172.19.")))


def resolve_child(raw: str, base: str = "") -> str:
    """解析 TVBox 多仓地址：https://host/$$$noproxy$$$1$$$./json/x.json"""
    raw = (raw or "").strip()
    if not raw:
        return ""
    if "$$$" in raw:
        parts = [p.strip() for p in raw.split("$$$")]
        root = parts[0]
        cand = parts[-1]
        if cand.startswith(("http://", "https://")):
            return cand
        if cand.startswith(("./", "/", "../")) or cand.lower().endswith((".json", ".txt", ".m3u", ".m3u8")):
            if not root.endswith("/"):
                root += "/"
            return urljoin(root, cand.lstrip("/"))
        return root
    if raw.startswith(("http://", "https://")):
        return raw
    if base:
        return urljoin(base, raw)
    return ""


def build_probe_url(api: str, ac: str = "videolist", extra: Optional[dict] = None) -> str:
    p = urlsplit(api)
    q = dict(parse_qsl(p.query, keep_blank_values=True))
    q["ac"] = ac
    q.setdefault("pg", "1")
    if extra:
        q.update(extra)
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))


def _json_from_text(txt: str):
    t = txt.strip().lstrip("\ufeff")
    if t.startswith("("):
        t = t[1:]
    if t.endswith(")"):
        t = t[:-1]
    i, j = t.find("{"), t.rfind("}")
    if i >= 0 and j > i:
        t = t[i:j + 1]
    return json.loads(t)


def _parse_payload(txt: str) -> Tuple[str, int, Optional[int], List[str]]:
    """返回 (kind, count, total, sample)。kind: json/xml/other"""
    low = txt.lstrip()[:300].lower()
    if low.startswith("<?xml") or "<rss" in low or "<video>" in low:
        count = len(re.findall(r"<video>", txt))
        m = re.search(r"<total>(\d+)</total>", txt)
        names = re.findall(r"<name><!\[CDATA\[(.*?)\]\]></name>", txt)[:3]
        return "xml", count, int(m.group(1)) if m else None, names
    if not txt.lstrip().startswith(("{", "[")):
        return "other", 0, None, []
    d = _json_from_text(txt)
    if isinstance(d, list):
        lst = d
        total = None
    else:
        lst = d.get("list") or d.get("data") or d.get("videos") or d.get("result") or []
        if isinstance(lst, dict):
            lst = lst.get("list") or lst.get("data") or []
        total = d.get("total") or d.get("count") or d.get("total_count")
    if not isinstance(lst, list):
        lst = []
    sample = []
    for it in lst[:3]:
        if isinstance(it, dict):
            nm = it.get("vod_name") or it.get("name") or it.get("title")
            if nm:
                sample.append(str(nm)[:24])
    try:
        total = int(total) if total is not None else None
    except Exception:
        total = None
    return "json", len(lst), total, sample


def score_of(status: str, latency: Optional[int], total: Optional[int],
             searchable: bool, https: bool, w=(0.45, 0.30, 0.20, 0.05)) -> float:
    if status != "alive":
        return 0.0
    lat = latency if latency is not None else 3000
    speed = max(0.0, min(100.0, 100 - lat / 25.0))
    vol = min(100.0, (math.log10(max(total or 1, 1)) / 5.0) * 100)
    s = (w[0] * speed + w[1] * vol + w[2] * (100 if searchable else 0)
         + w[3] * (100 if https else 0))
    return round(min(100.0, s), 1)


# ---------------------------------------------------------------- prober
async def probe_site(client: httpx.AsyncClient, api: str) -> Dict:
    """对一个接口做多策略探测，返回探测结果。"""
    schemes = [urlsplit(api).scheme]
    if schemes[0] == "https":
        schemes.append("http")
    elif schemes[0] == "http":
        schemes = ["http", "https"]

    best: Dict = {"status": "dead", "note": "无响应", "latency": None,
                  "total": None, "count": 0, "sample": [], "https": 0}
    rank = {"alive": 5, "empty": 4, "blocked": 3, "invalid": 2, "dead": 1}
    got_any = False

    for scheme in schemes:
        base = api
        if scheme != urlsplit(api).scheme:
            p = urlsplit(api)
            base = urlunsplit((scheme, p.netloc, p.path, p.query, ""))
        fatal = False
        for ac in ("videolist", "detail"):
            url = build_probe_url(base, ac)
            t0 = time.perf_counter()
            try:
                r = await client.get(url)
                lat = int((time.perf_counter() - t0) * 1000)
            except httpx.TimeoutException:
                best = max(best, {"status": "dead", "note": "连接超时", "latency": None,
                                  "total": None, "count": 0, "sample": [], "https": 0},
                           key=lambda x: rank[x["status"]])
                break
            except Exception as e:
                note = "DNS/连接失败" if "connect" in str(e).lower() else type(e).__name__
                best = max(best, {"status": "dead", "note": note, "latency": None,
                                  "total": None, "count": 0, "sample": [], "https": 0},
                           key=lambda x: rank[x["status"]])
                fatal = True  # 域名不可解析/拒绝连接，换参数无意义
                break

            txt = r.text or ""
            if r.status_code in (401, 403, 429) or "just a moment" in txt[:2000].lower() \
                    or "cloudflare" in txt[:2000].lower() and r.status_code >= 400:
                res = {"status": "blocked", "note": f"HTTP {r.status_code} 防护拦截", "latency": lat,
                       "total": None, "count": 0, "sample": [], "https": 1 if scheme == "https" else 0}
            elif r.status_code >= 500:
                res = {"status": "dead", "note": f"HTTP {r.status_code}", "latency": lat,
                       "total": None, "count": 0, "sample": [], "https": 1 if scheme == "https" else 0}
            elif r.status_code >= 400:
                res = {"status": "invalid", "note": f"HTTP {r.status_code}", "latency": lat,
                       "total": None, "count": 0, "sample": [], "https": 1 if scheme == "https" else 0}
            else:
                try:
                    kind, count, total, sample = _parse_payload(txt)
                except Exception:
                    kind, count, total, sample = "other", 0, None, []
                if kind == "other":
                    res = {"status": "invalid", "note": "返回非 JSON/XML", "latency": lat,
                           "total": None, "count": 0, "sample": [], "https": 1 if scheme == "https" else 0}
                elif count > 0:
                    res = {"status": "alive", "note": kind.upper(), "latency": lat, "total": total,
                           "count": count, "sample": sample, "https": 1 if scheme == "https" else 0}
                else:
                    res = {"status": "empty", "note": "接口可访问但无数据", "latency": lat,
                           "total": total, "count": 0, "sample": [], "https": 1 if scheme == "https" else 0}
            got_any = True
            if rank[res["status"]] > rank[best["status"]]:
                best = res
            if res["status"] == "alive":
                return best

        if fatal:
            break

    if not got_any:
        best["note"] = best.get("note") or "不可达"
    return best


async def check_search(client: httpx.AsyncClient, api: str) -> bool:
    url = build_probe_url(api, "detail", {"wd": "庆余年"})
    try:
        r = await client.get(url)
        if r.status_code != 200:
            return False
        kind, count, _, _ = _parse_payload(r.text or "")
        return kind != "other" and count > 0
    except Exception:
        return False


# ---------------------------------------------------------------- manager
class ScanManager:
    def __init__(self):
        self.state = {
            "running": False, "scan_id": None, "phase": "idle", "done": 0, "total": 0,
            "alive": 0, "configs": 0, "started": None, "message": "等待扫描",
        }
        self.task: Optional[asyncio.Task] = None
        self.subs: Set = set()
        self.stop_flag = False
        self.logs: List[Dict] = []

    # -- 事件 --
    async def emit(self, event: dict):
        """广播给所有前端；单连接阻塞不得超过 1.2 秒，否则丢弃，避免拖死扫描任务。"""
        dead = []
        for ws in list(self.subs):
            try:
                await asyncio.wait_for(ws.send_json(event), timeout=1.2)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.subs.discard(ws)

    async def log(self, msg: str, level: str = "info"):
        item = {"t": int(time.time()), "msg": msg, "level": level}
        self.logs.append(item)
        self.logs = self.logs[-200:]
        await self.emit({"type": "log", **item})

    async def progress(self, **kw):
        self.state.update(kw)
        await self.emit({"type": "progress", **self.state})

    # -- 采集 --
    async def _collect(self, client: httpx.AsyncClient, extra: List[str],
                       include_seeds: bool = True, cfg: Optional[Dict] = None) -> Tuple[Dict, int]:
        cfg = cfg or appconfig.load()
        max_configs = int(cfg.get("max_configs", 90))
        seeds = [s["url"] for s in store.list_seeds()
                 if s["enabled"] and s["kind"] != "live"] if include_seeds else []
        queue: List[Tuple[str, int, str]] = [(u, 0, "种子配置") for u in seeds]
        queue += [(u, 0, "种子配置") for u in extra if u]
        if include_seeds:
            for api in API_SEEDS:
                queue.append(("api:" + api, 0, "内置接口池"))

        visited: Set[str] = set()
        sites: Dict[str, Dict] = {}
        configs = 0

        while queue and configs < max_configs and not self.stop_flag:
            batch, queue = queue[:12], queue[12:]
            results = await asyncio.gather(*[self._load(client, u, d) for u, d, _ in batch],
                                           return_exceptions=True)
            for (url, depth, origin), res in zip(batch, results):
                if url.startswith("api:"):
                    api = url[4:]
                    k, norm = normalize_api(api)
                    if k and k not in sites:
                        host = urlsplit(api).netloc
                        sites[k] = {"api_key": k, "api": norm, "name": pretty_host(host),
                                    "raw_name": host, "type": 1, "origin": "内置接口池"}
                    continue
                if isinstance(res, Exception) or not res:
                    await self.log(f"配置拉取失败 {url[:70]}", "warn")
                    continue
                if isinstance(res, dict) and res.get("__live__"):
                    self.extra_lives.append({"url": url, "name": urlsplit(url).netloc,
                                             "kind": "m3u", "origin": origin})
                    continue
                configs += 1
                doc = res
                if isinstance(doc, dict):
                    # 配置内自带的直播源，直接收进本轮校验
                    for lv in (doc.get("lives") or []):
                        lu = lv.get("url") if isinstance(lv, dict) else lv
                        if isinstance(lu, str) and lu.startswith("http"):
                            nm = (lv.get("name") if isinstance(lv, dict) else "") or urlsplit(lu).netloc
                            self.extra_lives.append({"url": lu, "name": str(nm)[:40],
                                                     "kind": "m3u", "origin": origin})
                    for s in (doc.get("sites") or []):
                        if not isinstance(s, dict):
                            continue
                        api = str(s.get("api") or "").strip()
                        stype = s.get("type", 1)
                        try:
                            stype = int(stype)
                        except Exception:
                            stype = 1
                        if not is_cms_api(api) or stype not in (0, 1, 2):
                            if str(api).startswith("csp_") or stype == 3:
                                self.spider_count = getattr(self, "spider_count", 0) + 1
                            continue
                        k, norm = normalize_api(api)
                        if not k:
                            continue
                        nm = clean_name(str(s.get("name") or s.get("key") or ""))
                        if k in sites:
                            if nm and len(nm) > len(sites[k]["name"]):
                                sites[k]["name"] = nm
                            continue
                        sites[k] = {"api_key": k, "api": norm, "name": nm,
                                    "raw_name": str(s.get("name") or ""), "type": stype, "origin": origin}
                    # 多仓 / 子配置递归
                    for u in (doc.get("urls") or []):
                        child = u.get("url") if isinstance(u, dict) else u
                        if isinstance(child, str):
                            child = resolve_child(child, url)
                            if child and not is_local_url(child) and child not in visited and depth < MAX_DEPTH:
                                queue.append((child, depth + 1, "子配置"))
                    # 配置内任意 JSON 链接也可能指向子配置
                    for m in re.findall(r"https?://[^\s\"'<>]+\.(?:json|txt)", json.dumps(doc, ensure_ascii=False)):
                        m = resolve_child(m, url)
                        if m and m not in visited and depth < MAX_DEPTH and "jar" not in m and not is_local_url(m):
                            queue.append((m, depth + 1, "配置发现"))
                visited.add(url)
                await self.progress(configs=configs, total=len(sites))

            await self.progress(configs=configs, total=len(sites),
                                message=f"已解析 {configs} 个配置，发现 {len(sites)} 个候选源")
        return sites, configs

    async def _load(self, client: httpx.AsyncClient, url: str, depth: int):
        if not url.startswith("http"):
            return None
        try:
            r = await client.get(url)
            if r.status_code != 200 or len(r.content) > 8 * 1024 * 1024:
                return None
            ct = r.headers.get("content-type", "")
            # 先试伪装解码：图片 / 压缩包尾部、内嵌 base64 都能还原成配置
            doc, meta = find_hidden_config(r.content or b"")
            if doc:
                if meta.get("carrier") not in (None, "plain"):
                    self.disguised = getattr(self, "disguised", 0) + 1
                    await self.log(
                        f"识别伪装配置：{meta['carrier']} · {meta['method']}"
                        f"{' · 前缀 ' + meta['prefix'][:14] if meta.get('prefix') else ''} {url[:60]}",
                        "ok")
                return doc
            body = r.text or ""
            head = body.lstrip()[:4000]
            if "#EXTM3U" in head or "#genre#" in head:
                return {"__live__": True}
            if "json" not in ct and not head.startswith(("{", "[")):
                return None
            return r.json()
        except Exception:
            return None

    # -- 主流程 --
    async def start(self, mode: str = "full", extra: Optional[List[str]] = None) -> Dict:
        if self.state["running"]:
            return {"ok": False, "msg": "扫描进行中"}
        self.stop_flag = False
        sid = uuid.uuid4().hex[:10]
        self.logs = []
        self.task = asyncio.create_task(self._run(sid, mode, extra or []))
        return {"ok": True, "scan_id": sid}

    def stop(self):
        self.stop_flag = True

    async def _run(self, sid: str, mode: str, extra: List[str]):
        started = time.time()
        cfg = appconfig.load()
        weights = appconfig.weights(cfg)
        self.extra_lives = []
        self.state.update({"running": True, "scan_id": sid, "phase": "collect", "done": 0,
                           "total": 0, "alive": 0, "configs": 0, "started": int(started),
                           "message": "正在采集配置源"})
        store.create_scan(sid, mode)
        await self.progress()
        await self.log(f"扫描任务 {sid} 启动（模式：{mode} · 并发 {cfg['concurrency']} · 超时 {cfg['timeout']}s）")

        conc = int(cfg["concurrency"])
        limits = httpx.Limits(max_connections=max(32, conc * 2),
                              max_keepalive_connections=max(16, conc))
        headers = {"User-Agent": UA, "Accept": "*/*", "Accept-Encoding": "gzip, deflate"}
        timeout = httpx.Timeout(float(cfg["timeout"]), connect=min(6.0, float(cfg["timeout"])))
        try:
            async with httpx.AsyncClient(timeout=timeout, limits=limits, headers=headers,
                                         verify=False, follow_redirects=True) as client:
                # 1. 采集种子配置
                sites, configs = await self._collect(client, extra, cfg=cfg)
                store.update_scan(sid, configs=configs, total=len(sites))
                await self.log(f"配置采集完成：{configs} 个配置，{len(sites)} 个候选接口")
                if self.stop_flag:
                    raise asyncio.CancelledError

                # 2. GitHub 全网发现（json / py / js / txt / m3u / m3u8）
                lives: Dict[str, Dict] = {}
                if cfg.get("discovery") and mode != "quick":
                    await self.progress(phase="discover", message="正在 GitHub 全网发现源文件")
                    await self.log("启动 GitHub 全网发现：检索 tvbox / 影视仓 / 直播源仓库，解析 json·py·js·txt·m3u·m3u8")
                    try:
                        disc = Discovery(log=self.log, cfg=cfg)
                        res = await disc.crawl(client)
                    except Exception as e:
                        res = {"sites": {}, "lives": {}, "configs": [], "repos": 0, "files": 0}
                        await self.log(f"GitHub 发现异常：{type(e).__name__}", "warn")
                    for k, v in res["sites"].items():
                        sites.setdefault(k, v)
                    lives = res["lives"]
                    configs += res["repos"]
                    store.update_scan(sid, configs=configs, total=len(sites))
                    await self.log(
                        f"GitHub 发现完成：{res['repos']} 个仓库 / {res['files']} 个文件，"
                        f"新增 {len(res['sites'])} 个接口、{len(lives)} 个直播清单", "ok")
                    if res["configs"]:
                        sub, c2 = await self._collect(client, res["configs"][:20],
                                                      include_seeds=False, cfg=cfg)
                        for k, v in sub.items():
                            sites.setdefault(k, v)
                        configs += c2
                        await self.log(f"二次解析子配置：新增 {len(sub)} 个接口")

                # 3. 入库（同时把库内已有源纳入本轮复检，保证状态不过期）
                for row in store.pending_sites(5000):
                    sites.setdefault(row["api_key"], {
                        "api_key": row["api_key"], "api": row["api"], "name": row["name"],
                        "raw_name": row["raw_name"] or row["name"], "type": row["type"] or 1,
                        "origin": row["origin"] or "历史记录",
                    })
                for lv in self.extra_lives:
                    lives.setdefault(lv["url"], lv)
                for row in store.list_lives(status="all", limit=500)["items"]:
                    lives.setdefault(row["url"], {"url": row["url"], "name": row["name"] or "",
                                                  "kind": row["kind"] or "m3u",
                                                  "origin": row["origin"] or "历史记录"})
                for s in store.list_seeds():
                    if s["enabled"] and s["kind"] == "live":
                        lives.setdefault(s["url"], {"url": s["url"], "name": s["note"] or "自定义直播",
                                                    "kind": "m3u", "origin": "种子池"})
                for lu, ln in LIVE_SEEDS:
                    lives.setdefault(lu, {"url": lu, "name": ln, "kind": "m3u", "origin": "内置直播池"})
                await self.progress(phase="normalize", total=len(sites), message="正在写入源库")
                for s in sites.values():
                    store.upsert_site(s["api_key"], s["api"], s["name"], s["raw_name"],
                                      s["type"], s["origin"])
                for lv in lives.values():
                    store.upsert_live(lv["url"], lv["name"], lv["kind"], lv["origin"])

                # 4. 点播接口探测
                await self.progress(phase="probe", done=0, total=len(sites),
                                    message="正在并发验证可用性")
                await self.log(f"开始并发探测 {len(sites)} 个接口（并发 {conc}）")
                sem = asyncio.Semaphore(conc)
                lock = asyncio.Lock()
                done = alive = 0
                last_push = 0.0

                async def work(item):
                    nonlocal done, alive, last_push
                    async with sem:
                        if self.stop_flag:
                            return
                        api = item["api"]
                        res = await probe_site(client, api)
                        searchable = False
                        if res["status"] == "alive" and cfg.get("search_check", True):
                            searchable = await check_search(client, api)
                        sc = score_of(res["status"], res["latency"], res["total"],
                                      searchable, bool(res["https"]), weights)
                        store.update_probe(
                            item["api_key"], status=res["status"], latency=res["latency"],
                            total=res["total"], sample=json.dumps(res["sample"], ensure_ascii=False),
                            score=sc, searchable=1 if searchable else 0,
                            https=res["https"], note=res["note"],
                        )
                        async with lock:
                            done += 1
                            if res["status"] == "alive":
                                alive += 1
                            now = time.time()
                            if now - last_push > 0.25 or done == len(sites):
                                last_push = now
                                store.update_scan(sid, probed=done, alive=alive)
                                await self.progress(done=done, alive=alive,
                                                    message=f"已验证 {done}/{len(sites)}，可用 {alive}")

                await asyncio.gather(*[work(s) for s in sites.values()])

                # 5. 直播清单校验
                live_items = list(lives.values())
                if live_items and not self.stop_flag:
                    await self.progress(phase="live", done=0, total=len(live_items),
                                        message="正在校验直播清单")
                    lsem = asyncio.Semaphore(int(cfg["live_concurrency"]))
                    ldone = 0

                    async def lwork(lv):
                        nonlocal ldone
                        async with lsem:
                            if self.stop_flag:
                                return
                            r = await probe_playlist(client, lv["url"])
                            store.update_live(lv["url"], status=r["status"], latency=r["latency"],
                                              channels=r["channels"],
                                              groups=json.dumps(r["groups"], ensure_ascii=False),
                                              stream_ok=r["stream_ok"], score=r["score"],
                                              note=r["note"], kind=r.get("kind") or lv["kind"])
                            async with lock:
                                ldone += 1
                                if ldone % 3 == 0 or ldone == len(live_items):
                                    await self.progress(phase="live", done=ldone,
                                                        total=len(live_items),
                                                        message=f"直播清单校验 {ldone}/{len(live_items)}")

                    await asyncio.gather(*[lwork(x) for x in live_items])
                    ls = store.live_stats()
                    await self.log(f"直播清单校验完成：{ls['alive']}/{ls['total']} 可用，"
                                   f"合计 {ls['channels']} 个频道", "ok")

                # 6. 收尾
                if self.stop_flag:
                    raise asyncio.CancelledError
                st = store.stats()
                store.update_scan(sid, status="done", finished=int(time.time()),
                                  probed=done, alive=alive)
                await self.progress(phase="done", done=done, total=len(sites), alive=alive,
                                    message=f"扫描完成，可用源 {alive} 个")
                await self.log(f"扫描完成：{alive}/{done} 个接口可用，平均延迟 {st['avg_latency']}ms", "ok")
                store.set_setting("last_scan_ts", int(time.time()))
        except asyncio.CancelledError:
            store.update_scan(sid, status="stopped", finished=int(time.time()))
            await self.log("扫描已停止", "warn")
            await self.progress(phase="stopped", message="扫描已停止")
        except Exception as e:
            store.update_scan(sid, status="error", finished=int(time.time()), msg=str(e)[:200])
            await self.log(f"扫描异常：{e}", "error")
            await self.progress(phase="error", message=f"扫描异常：{e}")
        finally:
            self.state["running"] = False
            if self.state["phase"] not in ("done", "stopped", "error"):
                self.state["phase"] = "idle"
            await self.emit({"type": "done", **self.state})
            # 扫完立刻落一次云端快照：免费实例随时可能被回收，不能干等定时器
            try:
                import backup as _backup

                await asyncio.to_thread(_backup.upload, store.path, True)
            except Exception as e:
                print(f"[backup] 扫描后快照失败：{e}", flush=True)


manager = ScanManager()
