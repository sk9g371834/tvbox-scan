"""导出 TVBox 配置 / TXT / CSV。"""
import csv
import io
import json
import time
from typing import Dict, List

from store import store


def _dedupe_names(sites: List[Dict]) -> List[Dict]:
    seen = {}
    out = []
    for s in sites:
        base = (s.get("name") or "源").strip()
        seen[base] = seen.get(base, 0) + 1
        name = base if seen[base] == 1 else f"{base} {seen[base]}"
        item = dict(s)
        item["display_name"] = name
        out.append(item)
    return out


def build_config(limit: int = 200, min_score: float = 0, tag: bool = False,
                 title: str = "TVBox 扫源精选") -> Dict:
    rows = _dedupe_names(store.export_sites(limit=limit, min_score=min_score))
    sites = []
    for i, s in enumerate(rows, 1):
        name = s["display_name"]
        if tag:
            name = f"{name}·{int(s['score'])}"
        sites.append({
            "key": f"src{i:03d}",
            "name": name,
            "type": 1,
            "api": s["api"],
            "searchable": 1,
            "quickSearch": 1,
            "filterable": 1,
        })
    return {
        "name": title,
        "version": time.strftime("%Y-%m-%d %H:%M"),
        "sites": sites,
        "lives": build_lives(),
    }


def build_lives(limit: int = 30) -> List[Dict]:
    rows = store.export_lives(limit=limit)
    out = []
    for lv in rows:
        out.append({
            "name": (lv["name"] or "直播")[:20],
            "type": 0,
            "url": lv["url"],
            "playerType": 1,
            "epg": "https://epg.112114.xyz/?ch={name}&date={date}",
        })
    return out


def build_lives_txt(limit: int = 200) -> str:
    rows = store.list_lives(status="alive", limit=limit)["items"]
    lines = [f"# TVBox 直播清单 {time.strftime('%Y-%m-%d %H:%M')} 共 {len(rows)} 个"]
    for lv in rows:
        lines.append(f"{lv['name']}\t{lv['channels']}\t{lv['score']}\t{lv['url']}")
    return "\n".join(lines)


def build_txt(limit: int = 200, min_score: float = 0) -> str:
    rows = store.export_sites(limit=limit, min_score=min_score)
    lines = [f"# TVBox 可用源 {time.strftime('%Y-%m-%d %H:%M')} 共 {len(rows)} 个"]
    for s in rows:
        lines.append(f"{s['name']}\t{s['api']}\t{s['score']}\t{s['latency']}ms")
    return "\n".join(lines)


def build_csv(limit: int = 200, min_score: float = 0) -> str:
    rows = store.export_sites(limit=limit, min_score=min_score)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["排名", "名称", "接口", "评分", "延迟ms", "资源量", "可搜索", "HTTPS", "状态", "来源"])
    for i, s in enumerate(rows, 1):
        w.writerow([i, s["name"], s["api"], s["score"], s["latency"], s["total"],
                    "是" if s["searchable"] else "否", "是" if s["https"] else "否",
                    s["status"], (s["origin"] or "")[:60]])
    return buf.getvalue()


def build_m3u(limit: int = 100) -> str:
    """导出为 M3U 直播清单，可直接丢给播放器。"""
    rows = store.list_lives(status="alive", limit=limit)["items"]
    lines = ["#EXTM3U", f"# 由 TVBox 扫源台生成 {time.strftime('%Y-%m-%d %H:%M')}"]
    for i, lv in enumerate(rows, 1):
        name = (lv["name"] or f"清单{i}")[:40]
        lines.append(f'#EXTINF:-1 tvg-name="{name}" group-title="直播源",{name}')
        lines.append(lv["url"])
    return "\n".join(lines) + "\n"


def build_json_pretty(limit: int = 200, min_score: float = 0, tag: bool = False) -> str:
    return json.dumps(build_config(limit=limit, min_score=min_score, tag=tag),
                      ensure_ascii=False, indent=2)


def build_zip(limit: int = 200, min_score: float = 0) -> bytes:
    """一次打包全部导出格式，方便整包下载。"""
    import zipfile
    buf = io.BytesIO()
    stamp = time.strftime("%Y%m%d-%H%M")
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("tvbox-config.json", build_json_pretty(limit, min_score))
        z.writestr("tvbox-sources.txt", build_txt(limit, min_score))
        z.writestr("tvbox-sources.csv", "\ufeff" + build_csv(limit, min_score))
        z.writestr("tvbox-lives.txt", build_lives_txt(200))
        z.writestr("tvbox-lives.m3u", build_m3u(200))
        readme = (
            "TVBox 扫源台导出包\n"
            f"生成时间：{time.strftime('%Y-%m-%d %H:%M')}\n\n"
            "tvbox-config.json  —— 直接填入 TVBox「配置地址」，或上传到你的服务器/网盘后用其直链\n"
            "tvbox-sources.txt  —— 接口清单，每行：名称 / 接口 / 评分 / 延迟\n"
            "tvbox-sources.csv  —— 表格格式，可用 Excel 打开\n"
            "tvbox-lives.txt    —— 直播清单（名称 / 频道数 / 评分 / 地址）\n"
            "tvbox-lives.m3u    —— 播放器可直接打开的直播清单\n"
        )
        z.writestr("README.txt", readme)
    return buf.getvalue()
