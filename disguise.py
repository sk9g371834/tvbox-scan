"""伪装配置解码器。

TVBox 生态里大量配置不是直白的 JSON，而是藏在图片 / 压缩包 / 混淆前缀后面：

1. 图片尾部追加     —— PNG 的 IEND、JPEG 的 EOI、GIF 的 trailer 之后接 base64
2. 混淆前缀         —— `DhAHthsI2e**<base64>`，前缀是固定或随机魔术串
3. 纯 base64        —— 整个响应体就是一段 base64
4. 简单异或         —— 配置被单字节 XOR 后再 base64

本模块不依赖任何具体域名，一律用「容器尾部 + base64 候选串扫描 + 结构校验」来识别。
"""
import base64
import binascii
import json
import re
from typing import Any, Dict, Optional, Tuple

# 各类二进制容器的结束标记：这些位置之后的数据不会被解码器读取，最适合藏东西
CONTAINER_END = [
    (b"IEND", 4, "PNG 图片"),        # PNG：IEND 块 + 4 字节 CRC
    (b"\xff\xd9", 0, "JPEG 图片"),    # JPEG：EOI
    (b";", 0, "GIF 图片"),            # 占位，GIF 单独判断
    (b"PK\x05\x06", 0, "ZIP 压缩包"),  # ZIP：EOCD 起点
]

B64_CHARS = re.compile(rb"[A-Za-z0-9+/_-]{120,}={0,2}")


def _try_json(raw: bytes) -> Optional[dict]:
    """字节流 -> dict，容忍 BOM、前后杂质、GBK 编码。"""
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin1"):
        try:
            text = raw.decode(enc)
        except Exception:
            continue
        t = text.strip().lstrip("\ufeff")
        i, j = t.find("{"), t.rfind("}")
        if i < 0 or j <= i:
            continue
        try:
            d = json.loads(t[i:j + 1])
        except Exception:
            continue
        if isinstance(d, dict):
            return d
    return None


def looks_like_config(d: Any) -> bool:
    """判断一个 dict 是否像 TVBox 配置。"""
    if not isinstance(d, dict):
        return False
    keys = set(d.keys())
    if "sites" in keys and isinstance(d.get("sites"), list):
        return True
    if "urls" in keys and isinstance(d.get("urls"), list):
        return True
    if "lives" in keys and isinstance(d.get("lives"), list):
        return True
    if "spider" in keys and isinstance(d.get("spider"), str):
        return True
    return False


def _b64_variants(seg: bytes):
    """base64 的几种变体：标准 / URL-safe / 缺 padding。"""
    s = seg.strip()
    out = []
    for trans in (None, bytes.maketrans(b"-_", b"+/")):
        t = s if trans is None else s.translate(trans)
        t = re.sub(rb"[^A-Za-z0-9+/=]", b"", t)
        if len(t) < 80:
            continue
        t += b"=" * (-len(t) % 4)
        try:
            out.append(base64.b64decode(t))
        except (binascii.Error, ValueError):
            continue
    return out


def _xor_keys(data: bytes):
    """常见 TVBox 配置异或密钥，也尝试用首字节自推断。"""
    for k in (0x5A, 0xA5, 0x33, 0x66, 0x88, 0xFF):
        yield bytes(b ^ k for b in data)
    # 自推断：JSON 一定以 { 或 [ 开头
    if data:
        for head in (b"{", b"["):
            k = data[0] ^ head[0]
            if k:
                yield bytes(b ^ k for b in data)


def find_hidden_config(body: bytes) -> Tuple[Optional[dict], Dict[str, Any]]:
    """从任意响应体里挖出配置。

    返回 (config_dict 或 None, 元信息)。
    元信息包含 carrier（载体类型）、offset（隐藏数据起始位置）、prefix（混淆前缀）。
    """
    meta: Dict[str, Any] = {"carrier": None, "offset": None, "prefix": "", "method": ""}
    if not body:
        return None, meta

    # 0. 先按纯 JSON 试一次（最常见，避免无谓扫描）
    if body.lstrip()[:1] in (b"{", b"["):
        d = _try_json(body)
        if looks_like_config(d):
            meta.update(carrier="plain", offset=0, method="直出 JSON")
            return d, meta

    # 1. 定位二进制容器结束位置
    starts = []
    if body.startswith(b"\x89PNG"):
        idx = body.rfind(b"IEND")
        if idx > 0:
            starts.append((idx + 8, "PNG 图片"))
    if body.startswith(b"\xff\xd8"):
        idx = body.rfind(b"\xff\xd9")
        if idx > 0:
            starts.append((idx + 2, "JPEG 图片"))
    if body[:6] in (b"GIF87a", b"GIF89a"):
        idx = body.rfind(b"\x3b")
        if idx > 0:
            starts.append((idx + 1, "GIF 图片"))
    if body.startswith(b"PK\x03\x04"):
        idx = body.rfind(b"PK\x05\x06")
        if idx > 0:
            starts.append((idx + 22, "ZIP 压缩包"))

    # 2. 优先在容器尾部找
    for start, name in starts:
        tail = body[start:]
        if len(tail) < 80:
            continue
        # 前缀：base64 起点之前的可打印字符
        m = B64_CHARS.search(tail)
        if not m:
            continue
        prefix = tail[:m.start()]
        prefix_txt = "".join(chr(c) for c in prefix if 32 <= c < 127)[-16:]
        for raw in _b64_variants(tail[m.start():]):
            for cand in [raw] + list(_xor_keys(raw)):
                d = _try_json(cand)
                if looks_like_config(d):
                    meta.update(carrier=name, offset=start + m.start(),
                                prefix=prefix_txt, method="容器尾部追加 base64")
                    return d, meta

    # 3. 全文扫描 base64 候选串（应对纯文本里塞 base64、或非标准容器）
    for m in B64_CHARS.finditer(body):
        seg = m.group(0)
        prefix_txt = "".join(chr(c) for c in body[max(0, m.start() - 16):m.start()]
                             if 32 <= c < 127)
        for raw in _b64_variants(seg):
            for cand in [raw] + list(_xor_keys(raw)):
                d = _try_json(cand)
                if looks_like_config(d):
                    meta.update(carrier=meta["carrier"] or "文本内嵌",
                                offset=m.start(), prefix=prefix_txt, method="内嵌 base64")
                    return d, meta

    # 4. 整体 base64（响应体本身就是一长串 base64）
    stripped = re.sub(rb"\s", b"", body)
    if len(stripped) > 200 and re.fullmatch(rb"[A-Za-z0-9+/=_-]+", stripped):
        for raw in _b64_variants(stripped):
            d = _try_json(raw)
            if looks_like_config(d):
                meta.update(carrier="纯 base64", offset=0, method="整体 base64")
                return d, meta

    return None, meta


def summarize(d: dict) -> Dict[str, Any]:
    """从配置里统计站点 / 直播 / 接口数量，给前端展示。"""
    sites = [s for s in (d.get("sites") or []) if isinstance(s, dict)]
    http_sites = [s for s in sites if str(s.get("api", "")).lower().startswith("http")]
    lives = d.get("lives") or []
    live_urls = []
    for l in lives:
        if isinstance(l, dict) and l.get("url"):
            live_urls.append(str(l["url"]))
        elif isinstance(l, str):
            live_urls.append(l)
    return {
        "sites": len(sites),
        "cms": len(http_sites),
        "lives": len(live_urls),
        "spider": bool(d.get("spider")),
        "sample": [str(s.get("name") or s.get("key") or "")[:18] for s in sites[:6]],
    }
