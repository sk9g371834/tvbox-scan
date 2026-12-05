"""网址嗅探：不依赖扩展名，按返回内容判断是配置 / 接口 / 直播清单 / 网页 / 图片。"""
import json
import re
from typing import Any, Dict

import httpx

from disguise import find_hidden_config, summarize
from live import parse_playlist

KIND_LABEL = {
    "disguise": "伪装配置",
    "config": "TVBox 配置",
    "multi": "多仓配置",
    "api": "CMS 采集接口",
    "sites": "站点数组",
    "live": "直播清单",
    "stream": "单条直播流",
    "html": "普通网页",
    "image": "图片 / 防爬页",
    "json": "未知 JSON",
    "unreachable": "无法访问",
}


def _json_of(text: str):
    t = text.strip().lstrip("\ufeff")
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(t[i:j + 1])
    except Exception:
        return None


async def inspect_url(client: httpx.AsyncClient, url: str, timeout: float = 12.0) -> Dict[str, Any]:
    url = (url or "").strip()
    if not url:
        return {"ok": False, "kind": "unreachable", "label": KIND_LABEL["unreachable"],
                "note": "地址为空", "final_url": ""}
    if not url.startswith(("http://", "https://")):
        url = "http://" + url

    try:
        r = await client.get(url, timeout=timeout)
    except httpx.TimeoutException:
        return {"ok": False, "kind": "unreachable", "label": KIND_LABEL["unreachable"],
                "note": "请求超时", "final_url": url}
    except Exception as e:
        note = "域名无法解析" if "connect" in str(e).lower() or "name" in str(e).lower() else type(e).__name__
        return {"ok": False, "kind": "unreachable", "label": KIND_LABEL["unreachable"],
                "note": note, "final_url": url}

    ct = (r.headers.get("content-type") or "").lower()
    final = str(r.url)
    base = {"ok": r.status_code < 400, "http": r.status_code, "final_url": final,
            "redirected": final.rstrip("/") != url.rstrip("/"), "content_type": ct}

    if r.status_code >= 400:
        base.update({"kind": "unreachable", "label": KIND_LABEL["unreachable"],
                     "note": f"HTTP {r.status_code}"})
        return base

    # 伪装文件：图片 / 压缩包尾部藏 base64 配置，必须在「判为图片」之前先解码
    hidden, hmeta = find_hidden_config(r.content or b"")
    if hidden:
        info = summarize(hidden)
        note = (f"{hmeta['carrier']}尾部隐藏配置 · {info['sites']} 个站点"
                f"（{info['cms']} 个 HTTP 接口）")
        if info["lives"]:
            note += f" · {info['lives']} 个直播源"
        if hmeta["prefix"]:
            note += f" · 前缀 {hmeta['prefix'][:14]}"
        base.update({"kind": "disguise", "label": KIND_LABEL["disguise"], "note": note,
                     "sites": info["sites"], "cms": info["cms"], "suggest": "config",
                     "carrier": hmeta["carrier"], "method": hmeta["method"],
                     "prefix": hmeta["prefix"], "sample": info["sample"]})
        return base

    if "image/" in ct:
        base.update({"kind": "image", "label": KIND_LABEL["image"],
                     "note": "返回图片，且尾部未发现隐藏配置（可能是防爬统计像素或二维码页）"})
        return base

    text = ""
    try:
        text = r.text or ""
    except Exception:
        pass
    head = text[:4000]

    if "#EXTM3U" in head or "#EXTINF" in head:
        kind, channels, groups, _ = parse_playlist(text)
        base.update({"kind": "live", "label": KIND_LABEL["live"],
                     "note": f"{channels} 个频道" + (f" · 分组 {', '.join(groups[:3])}" if groups else ""),
                     "channels": channels, "suggest": "live"})
        return base

    if "#genre#" in head:
        kind, channels, groups, _ = parse_playlist(text)
        base.update({"kind": "live", "label": KIND_LABEL["live"],
                     "note": f"TXT 直播清单 · {channels} 个频道", "channels": channels, "suggest": "live"})
        return base

    doc = _json_of(text) if text.lstrip()[:1] in ("{", "[") else None
    if isinstance(doc, dict):
        if isinstance(doc.get("sites"), list):
            sites = [s for s in doc["sites"] if isinstance(s, dict)]
            cms = [s for s in sites if str(s.get("api", "")).lower().startswith("http")]
            base.update({"kind": "config", "label": KIND_LABEL["config"],
                         "note": f"{len(sites)} 个站点，其中 {len(cms)} 个 HTTP 接口",
                         "sites": len(sites), "cms": len(cms), "suggest": "config",
                         "sample": [str(s.get("name") or s.get("key") or "")[:20] for s in sites[:5]]})
            return base
        if isinstance(doc.get("urls"), list):
            base.update({"kind": "multi", "label": KIND_LABEL["multi"],
                         "note": f"多仓，包含 {len(doc['urls'])} 个子配置", "suggest": "config"})
            return base
        if isinstance(doc.get("lives"), list):
            base.update({"kind": "config", "label": KIND_LABEL["config"],
                         "note": f"含 {len(doc['lives'])} 个直播源", "suggest": "config"})
            return base
        if any(k in doc for k in ("list", "data", "videos")) or "code" in doc:
            lst = doc.get("list") or doc.get("data") or []
            n = len(lst) if isinstance(lst, list) else 0
            base.update({"kind": "api", "label": KIND_LABEL["api"],
                         "note": f"返回 {n} 条片单" + (f" · 共 {doc.get('total')} 部" if doc.get("total") else ""),
                         "suggest": "api", "sites": n})
            return base
        base.update({"kind": "json", "label": KIND_LABEL["json"],
                     "note": "JSON 结构未识别，可能不是 TVBox 配置"})
        return base

    if isinstance(doc, list) and doc and isinstance(doc[0], dict) and "api" in doc[0]:
        base.update({"kind": "sites", "label": KIND_LABEL["sites"],
                     "note": f"站点数组，共 {len(doc)} 项", "suggest": "config"})
        return base

    low = text[:2000].lower()
    if "<html" in low or "<!doctype html" in low:
        title = ""
        m = re.search(r"<title[^>]*>(.*?)</title>", text[:8000], re.I | re.S)
        if m:
            title = re.sub(r"\s+", " ", m.group(1)).strip()[:40]
        base.update({"kind": "html", "label": KIND_LABEL["html"],
                     "note": "返回网页" + (f"「{title}」" if title else "") + "，不是可用的 TVBox 配置"})
        return base

    if ".m3u8" in final.lower():
        base.update({"kind": "stream", "label": KIND_LABEL["stream"],
                     "note": "单条 m3u8 流地址"})
        return base

    base.update({"kind": "json", "label": KIND_LABEL["json"], "note": "内容无法识别"})
    return base
