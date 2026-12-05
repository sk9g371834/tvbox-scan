"""直播源（m3u / txt 清单）校验：可达性、频道数、抽样播放连通率。"""
import asyncio
import math
import re
import time
from typing import Dict, List, Optional, Tuple

import httpx

UA = "okhttp/3.12.0"


def parse_playlist(text: str) -> Tuple[str, int, List[str], List[str]]:
    """返回 (kind, 频道数, 分组, 流地址列表)"""
    t = text.strip()
    if t.startswith("#EXTM3U") or "#EXTINF" in t:
        groups, names, urls = [], [], []
        lines = [x.strip() for x in t.splitlines() if x.strip()]
        for i, line in enumerate(lines):
            if line.startswith("#EXTINF"):
                g = re.search(r'group-title="([^"]*)"', line)
                if g:
                    groups.append(g.group(1))
                nm = line.rsplit(",", 1)[-1].strip()
                if nm:
                    names.append(nm)
            elif line.startswith("http") and not line.startswith("#"):
                urls.append(line.split("|")[0].strip())
        return "m3u", len(urls), sorted(set(groups))[:8], urls
    if "#genre#" in t:
        groups, urls = [], []
        for line in t.splitlines():
            line = line.strip()
            if not line:
                continue
            if "#genre#" in line:
                groups.append(line.split(",")[0].replace("#genre#", "").strip())
            elif "," in line:
                u = line.rsplit(",", 1)[-1].strip()
                if u.startswith("http"):
                    urls.append(u)
        return "txt", len(urls), sorted(set(g for g in groups if g))[:8], urls
    return "other", 0, [], []


async def _check_stream(client: httpx.AsyncClient, url: str) -> bool:
    try:
        async with client.stream("GET", url, timeout=httpx.Timeout(4.0, connect=3.0),
                                 headers={"Range": "bytes=0-2048", "User-Agent": UA}) as r:
            return r.status_code in (200, 206)
    except Exception:
        return False


async def probe_playlist(client: httpx.AsyncClient, url: str) -> Dict:
    t0 = time.perf_counter()
    try:
        r = await client.get(url, timeout=httpx.Timeout(9.0, connect=5.0))
        lat = int((time.perf_counter() - t0) * 1000)
    except Exception as e:
        note = "连接超时" if "timeout" in str(e).lower() else "无法访问"
        return {"status": "dead", "note": note, "latency": None, "channels": 0,
                "groups": [], "stream_ok": 0.0, "score": 0.0}
    if r.status_code != 200:
        return {"status": "dead", "note": f"HTTP {r.status_code}", "latency": lat,
                "channels": 0, "groups": [], "stream_ok": 0.0, "score": 0.0}

    kind, channels, groups, urls = parse_playlist(r.text or "")
    if kind == "other" or channels == 0:
        return {"status": "invalid", "note": "非有效直播清单", "latency": lat,
                "channels": 0, "groups": [], "stream_ok": 0.0, "score": 0.0}

    sample = urls[:2]
    ok = 0
    if sample:
        res = await asyncio.gather(*[_check_stream(client, u) for u in sample], return_exceptions=True)
        ok = sum(1 for x in res if x is True)
    rate = ok / len(sample) if sample else 0.0

    speed = max(0.0, min(100.0, 100 - lat / 40.0))
    vol = min(100.0, (math.log10(channels + 1) / 3.0) * 100)
    score = round(0.35 * speed + 0.40 * vol + 0.25 * rate * 100, 1)
    status = "alive"  # 清单可解析即视为有效，播放连通率单独呈现
    note = f"{channels} 个频道 · 抽样 {ok}/{len(sample)} 可播" if sample else f"{channels} 个频道"
    return {"status": status, "note": note, "latency": lat, "channels": channels,
            "groups": groups, "stream_ok": round(rate, 2), "score": score, "kind": kind}
