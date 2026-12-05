"""运行参数配置：统一默认值、校验与读写。"""
from typing import Any, Dict

from store import store

DEFAULTS: Dict[str, Any] = {
    # 性能
    "concurrency": 40,          # 点播接口探测并发
    "live_concurrency": 16,     # 直播清单校验并发
    "timeout": 10,              # 单请求超时（秒）
    # 采集范围
    "max_configs": 90,          # 单次最多解析配置数
    "max_repos": 14,            # 单次最多抓取 GitHub 仓库数
    "max_files_per_repo": 10,   # 每个仓库最多解析文件数
    "discovery": True,          # 启用 GitHub 全网发现
    "search_check": True,       # 追加关键词搜索验证
    "search_keywords": "",      # 仓库搜索关键词（逗号/换行分隔，空=内置）
    "code_search": True,        # GitHub 代码搜索（需 Token）
    "code_keywords": "",        # 代码搜索语句（空=内置）
    "max_code_files": 40,       # 代码搜索最多解析文件数
    # 评分权重（会自动归一化）
    "score_speed": 45,
    "score_library": 30,
    "score_search": 20,
    "score_https": 5,
    # 巡检
    "auto_scan": True,
    "interval_hours": 6,
    # 导出
    "export_limit": 200,
    "export_min_score": 0,      # 导出时默认最低评分
    # 访问令牌
    "github_token": "",
    # 访问控制
    "admin_password": "",       # 控制台密码，空=自动生成
    "api_token": "",            # 远程控制令牌（sha256 哈希，空=未启用）
    "public_readonly": True,    # 前台只读（订阅与源列表公开）
}

RANGES = {
    "concurrency": (1, 200),
    "live_concurrency": (1, 64),
    "timeout": (3, 60),
    "max_configs": (10, 500),
    "max_repos": (0, 60),
    "max_files_per_repo": (1, 40),
    "max_code_files": (1, 200),
    "export_min_score": (0, 100),
    "interval_hours": (1, 168),
    "export_limit": (10, 500),
    "score_speed": (0, 100),
    "score_library": (0, 100),
    "score_search": (0, 100),
    "score_https": (0, 100),
}
BOOLS = ("discovery", "search_check", "auto_scan", "code_search", "public_readonly")
TEXTS = ("search_keywords", "code_keywords", "admin_password", "api_token")
LEGACY = {"github_discovery": "discovery"}


def load() -> Dict[str, Any]:
    cfg = dict(DEFAULTS)
    for k, v in store.get_settings_all().items():
        key = LEGACY.get(k, k)
        if key in DEFAULTS and v is not None:
            cfg[key] = v
    return cfg


def public(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """对外输出：隐藏完整 token。"""
    out = dict(cfg)
    tok = cfg.get("github_token") or ""
    out["github_token"] = ""
    out["github_token_set"] = bool(tok)
    out["github_token_hint"] = (tok[:4] + "…" + tok[-4:]) if len(tok) > 12 else ("已配置" if tok else "")
    return out


def save(patch: Dict[str, Any]) -> Dict[str, Any]:
    cfg = load()
    for k, v in (patch or {}).items():
        if k not in DEFAULTS:
            continue
        if k in BOOLS:
            cfg[k] = bool(v)
        elif k == "github_token":
            cfg[k] = str(v or "").strip()[:200]
        elif k in TEXTS:
            cfg[k] = str(v or "").strip()[:2000]
        elif k in RANGES:
            try:
                n = int(float(v))
            except Exception:
                continue
            lo, hi = RANGES[k]
            cfg[k] = max(lo, min(hi, n))
        else:
            cfg[k] = v
    # 权重全 0 时回退默认
    if sum(cfg[k] for k in ("score_speed", "score_library", "score_search", "score_https")) <= 0:
        for k in ("score_speed", "score_library", "score_search", "score_https"):
            cfg[k] = DEFAULTS[k]
    for k, v in cfg.items():
        store.set_setting(k, v)
    return cfg


def weights(cfg: Dict[str, Any]):
    s = sum(cfg[k] for k in ("score_speed", "score_library", "score_search", "score_https")) or 100
    return (cfg["score_speed"] / s, cfg["score_library"] / s,
            cfg["score_search"] / s, cfg["score_https"] / s)
