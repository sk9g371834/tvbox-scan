"""GitHub 全网发现：仓库搜索 -> 文件树 -> json/py/js/txt/m3u/m3u8 抽取接口与直播源。"""
import asyncio
import json
import re
from typing import Dict, List, Optional, Set
from urllib.parse import quote, urljoin, urlsplit

import httpx

from store import store

GH_API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
UA = "Mozilla/5.0 (compatible; TVBoxScanner/1.0)"

SEARCH_QUERIES = [
    "tvbox",
    "影视仓 tvbox",
    "tvbox 接口",
    "tvbox config",
    "苹果cms 采集接口",
    "iptv m3u 直播源",
]

# 代码搜索：直接命中「文件内容」，比仓库搜索更精准，但需要 Token
CODE_QUERIES = [
    '"api.php/provide/vod" extension:json',
    '"sites" "spider" extension:json',
    'apijson.php extension:json',
    '"provide/vod" extension:txt',
    'tvbox extension:json "sites"',
]

EXTS = (".json", ".txt", ".py", ".js", ".m3u", ".m3u8")
SKIP_PARTS = ("jar/", "img/", "image/", "images/", "node_modules/", "dist/", "assets/",
              "screenshot", "logo", ".github/", "vendor/")
API_RE = re.compile(r"https?://[^\s\"'`<>)\(\]\\]+", re.I)
API_HINT = re.compile(r"(api\.php|apijson|provide/vod|/api/vod|\.php\?)", re.I)

MAX_FILE_BYTES = 400 * 1024


def _score_path(path: str) -> int:
    p = path.lower()
    s = 0
    if p.count("/") <= 1:
        s += 4
    elif p.count("/") <= 2:
        s += 2
    for kw in ("api", "config", "tvbox", "接口", "源", "cms", "live", "直播"):
        if kw in p:
            s += 2
    if p.endswith(".json"):
        s += 3
    if p.endswith((".m3u", ".m3u8")):
        s += 3
    if p.endswith((".py", ".js")):
        s += 1
    if p.endswith(".md"):
        s -= 2
    return s


def _candidate_files(paths: List[str], limit: int = 10) -> List[str]:
    out = []
    for p in paths:
        low = p.lower()
        if not low.endswith(EXTS):
            continue
        if any(x in low for x in SKIP_PARTS):
            continue
        if low.endswith(".min.js"):
            continue
        out.append(p)
    out.sort(key=_score_path, reverse=True)
    return out[:limit]


class Discovery:
    def __init__(self, log=None, cfg=None):
        from config import load as load_cfg
        self.cfg = cfg or load_cfg()
        self.max_repos = int(self.cfg.get("max_repos", 14))
        self.max_files = int(self.cfg.get("max_files_per_repo", 10))
        self.token = (self.cfg.get("github_token") or "").strip()
        kws = self.cfg.get("search_keywords") or ""
        self.search_queries = [x.strip() for x in re.split(r"[\n,;]+", kws) if x.strip()] or list(SEARCH_QUERIES)
        ckws = self.cfg.get("code_keywords") or ""
        self.code_queries = [x.strip() for x in re.split(r"[\n,;]+", ckws) if x.strip()] or list(CODE_QUERIES)
        self.code_search = bool(self.cfg.get("code_search", True)) and bool(self.token)
        self.code_files: List[Dict] = []
        self.gh_headers = {"Accept": "application/vnd.github+json"}
        if self.token:
            self.gh_headers["Authorization"] = f"Bearer {self.token}"
        self.log = log or (lambda *a, **k: None)
        self.sites: Dict[str, Dict] = {}
        self.lives: Dict[str, Dict] = {}
        self.child_configs: Set[str] = set()
        self.repos_done = 0
        self.files_done = 0

    # ---------- github ----------
    async def search_repos(self, client: httpx.AsyncClient) -> List[Dict]:
        found: Dict[str, Dict] = {}
        for q in self.search_queries:
            try:
                r = await client.get(f"{GH_API}/search/repositories",
                                     params={"q": q, "sort": "stars", "per_page": 20},
                                     headers=self.gh_headers)
                if r.status_code != 200:
                    await self.log(f"GitHub 搜索受限（{r.status_code}），跳过「{q}」", "warn")
                    await asyncio.sleep(2)
                    continue
                for it in r.json().get("items", []):
                    found[it["full_name"]] = {
                        "full_name": it["full_name"],
                        "branch": it.get("default_branch") or "main",
                        "stars": it.get("stargazers_count", 0),
                        "desc": (it.get("description") or "")[:90],
                    }
                await self.log(f"GitHub 搜索「{q}」命中 {len(r.json().get('items', []))} 个仓库")
            except Exception as e:
                await self.log(f"GitHub 搜索异常：{type(e).__name__}", "warn")
            await asyncio.sleep(1.2)

        def rank(r):
            s = r["stars"]
            d = (r["full_name"] + " " + r["desc"]).lower()
            for kw, b in (("tvbox", 400), ("影视", 300), ("tv", 150), ("api", 120), ("直播", 100), ("m3u", 80)):
                if kw in d:
                    s += b
            return s

        repos = sorted(found.values(), key=rank, reverse=True)
        return repos

    async def search_code(self, client: httpx.AsyncClient) -> List[Dict]:
        """GitHub 代码搜索：直接按文件内容命中，需要 Token（未认证会 401）。"""
        if not self.code_search:
            if self.cfg.get("code_search", True) and not self.token:
                await self.log("代码搜索已跳过：GitHub Code Search 需要配置 Token", "warn")
            return []
        hits: Dict[str, Dict] = {}
        for q in self.code_queries:
            try:
                r = await client.get(f"{GH_API}/search/code",
                                     params={"q": q, "per_page": 30},
                                     headers={**self.gh_headers,
                                              "Accept": "application/vnd.github.text-match+json"})
                if r.status_code == 401:
                    await self.log("代码搜索鉴权失败，Token 无效或无 code 权限", "warn")
                    break
                if r.status_code == 403:
                    await self.log("代码搜索被限流，稍后重试", "warn")
                    break
                if r.status_code == 422:
                    await self.log(f"代码搜索语法不被接受，跳过「{q[:40]}」", "warn")
                    continue
                if r.status_code != 200:
                    await self.log(f"代码搜索返回 {r.status_code}，跳过", "warn")
                    continue
                items = r.json().get("items", [])
                for it in items:
                    repo = (it.get("repository") or {}).get("full_name")
                    path = it.get("path")
                    if not repo or not path:
                        continue
                    key = f"{repo}:{path}"
                    if key in hits:
                        continue
                    hits[key] = {"repo": repo, "path": path,
                                 "branch": (it.get("repository") or {}).get("default_branch") or "main"}
                await self.log(f"代码搜索「{q[:36]}」命中 {len(items)} 个文件")
            except Exception as e:
                await self.log(f"代码搜索异常：{type(e).__name__}", "warn")
            await asyncio.sleep(2.5)  # code search 限流较严，30 次/分钟
        self.code_files = list(hits.values())[: int(self.cfg.get("max_code_files", 40))]
        return self.code_files

    async def crawl(self, client: httpx.AsyncClient) -> Dict:
        repos = await self.search_repos(client)
        await self.log(f"GitHub 共发现 {len(repos)} 个候选仓库，开始抓取文件树")
        queue = [r for r in repos if not store.repo_crawled(r["full_name"])][:self.max_repos]
        if self.token:
            await self.log("已启用 GitHub Token，API 额度提升至 5000 次/小时")

        for repo in queue:
            name, branch = repo["full_name"], repo["branch"]
            try:
                r = await client.get(f"{GH_API}/repos/{name}/git/trees/{quote(branch, safe='')}",
                                     params={"recursive": "1"},
                                     headers=self.gh_headers)
                if r.status_code in (403, 429):
                    await self.log("GitHub API 额度用尽，本轮停止抓取仓库（结果已缓存）", "warn")
                    break
                if r.status_code != 200:
                    store.mark_repo(name, branch, 0, 0, False)
                    continue
                paths = [t["path"] for t in r.json().get("tree", []) if t.get("type") == "blob"]
            except Exception as e:
                await self.log(f"{name} 文件树失败：{type(e).__name__}", "warn")
                continue

            files = _candidate_files(paths, self.max_files)
            self.repos_done += 1
            await self.log(f"扫描仓库 {name}（{len(paths)} 个文件，选中 {len(files)} 个）")
            before = len(self.sites) + len(self.lives)

            sem = asyncio.Semaphore(8)

            async def one(p):
                async with sem:
                    await self.parse_file(client, name, branch, p)

            await asyncio.gather(*[one(f) for f in files], return_exceptions=True)
            self.files_done += len(files)
            store.mark_repo(name, branch, len(files), len(self.sites) + len(self.lives) - before)
            await self.log(f"仓库 {name} 新增 {len(self.sites) + len(self.lives) - before} 个线索")

        # 代码搜索结果：直接抓具体文件，不再依赖文件树
        if self.cfg.get("code_search", True):
            cf = await self.search_code(client)
            if cf:
                await self.log(f"代码搜索命中 {len(cf)} 个文件，开始解析")
                sem = asyncio.Semaphore(6)

                async def one_code(it):
                    async with sem:
                        try:
                            await self.parse_file(client, it["repo"], it["branch"], it["path"])
                            self.files_done += 1
                        except Exception:
                            pass

                await asyncio.gather(*[one_code(x) for x in cf], return_exceptions=True)
                await self.log(f"代码搜索解析完成，累计线索 {len(self.sites) + len(self.lives)} 个")

        return {"sites": self.sites, "lives": self.lives,
                "configs": list(self.child_configs),
                "repos": self.repos_done, "files": self.files_done,
                "code_files": len(self.code_files)}

    # ---------- 解析 ----------
    async def parse_file(self, client: httpx.AsyncClient, repo: str, branch: str, path: str):
        ext = path.lower().rsplit(".", 1)[-1]
        raw_url = f"{RAW}/{repo}/{quote(branch, safe='')}/{quote(path)}"
        origin = f"GitHub·{repo}"

        if ext in ("m3u", "m3u8"):
            self._add_live(raw_url, path.rsplit("/", 1)[-1], "m3u", origin)
            return
        hdrs = {"User-Agent": UA}
        if self.token:
            hdrs["Authorization"] = f"Bearer {self.token}"
        try:
            r = await client.get(raw_url, headers=hdrs)
            if r.status_code != 200 or len(r.content) > MAX_FILE_BYTES:
                if r.status_code in (403, 404) and self.token:
                    r = await client.get(
                        f"{GH_API}/repos/{repo}/contents/{quote(path)}",
                        headers={**self.gh_headers, "Accept": "application/vnd.github.raw"})
                if r.status_code != 200 or len(r.content) > MAX_FILE_BYTES:
                    return
            text = r.text
        except Exception:
            return

        if ext == "json":
            self._parse_json(text, origin, raw_url)
        elif ext == "txt":
            self._parse_txt(text, origin)
        else:  # py / js
            self._parse_code(text, origin)

    def _parse_json(self, text: str, origin: str, base: str):
        try:
            doc = json.loads(text)
        except Exception:
            return
        if isinstance(doc, list):
            doc = {"sites": doc}
        if not isinstance(doc, dict):
            return
        for s in (doc.get("sites") or []):
            if not isinstance(s, dict):
                continue
            api = str(s.get("api") or "").strip()
            if not api.lower().startswith("http"):
                continue
            try:
                stype = int(s.get("type", 1))
            except Exception:
                stype = 1
            if stype not in (0, 1, 2) or not API_HINT.search(api):
                continue
            self._add_site(api, str(s.get("name") or s.get("key") or ""), stype, origin)
        for u in (doc.get("urls") or []):
            child = u.get("url") if isinstance(u, dict) else u
            if isinstance(child, str):
                from scanner import is_local_url, resolve_child
                child = resolve_child(child, base)
                if child and not is_local_url(child):
                    self.child_configs.add(child)
        for lv in (doc.get("lives") or []):
            if not isinstance(lv, dict):
                continue
            u = str(lv.get("url") or "")
            if u.startswith("http"):
                self._add_live(u, str(lv.get("name") or ""), "m3u", origin)

    def _parse_txt(self, text: str, origin: str):
        if "#genre#" in text or text.lstrip().startswith("#EXTM3U"):
            return  # 这是直播清单文件，需要直接作为 URL 使用
        for line in text.splitlines()[:4000]:
            line = line.strip()
            if not line.lower().startswith("http"):
                continue
            if ".m3u" in line.lower():
                self._add_live(line.split()[0], "txt 清单", "m3u", origin)
            elif API_HINT.search(line):
                self._add_site(line.split()[0], "", 1, origin)

    def _parse_code(self, text: str, origin: str):
        for m in API_RE.finditer(text):
            u = m.group(0).rstrip(".,;")
            if len(u) > 300:
                continue
            low = u.lower()
            if ".m3u8" in low or ".m3u" in low:
                self._add_live(u, "代码内直播源", "m3u", origin)
            elif API_HINT.search(u):
                self._add_site(u, "", 1, origin)

    def _add_site(self, api: str, name: str, stype: int, origin: str):
        from scanner import clean_name, normalize_api
        key, norm = normalize_api(api)
        if not key or len(norm) < 12:
            return
        host = urlsplit(norm).netloc
        if key in self.sites:
            return
        self.sites[key] = {"api_key": key, "api": norm,
                           "name": clean_name(name or host), "raw_name": name or host,
                           "type": stype, "origin": origin}

    def _add_live(self, url: str, name: str, kind: str, origin: str):
        if not url.lower().startswith("http") or len(url) > 500:
            return
        if url in self.lives:
            return
        nm = (name or urlsplit(url).netloc).rsplit("/", 1)[-1]
        nm = re.sub(r"\.(m3u8?|txt)$", "", nm, flags=re.I)[:60]
        self.lives[url] = {"url": url, "name": nm or urlsplit(url).netloc,
                           "kind": kind, "origin": origin}
