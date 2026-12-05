"""访问控制：后台控制台密码登录，前台公开只读。

设计要点：
- 密码只存哈希（sha256 + 随机盐），不落明文；
- 会话存在内存，7 天过期，服务重启后需重新登录（安全优先）；
- 支持 Cookie（浏览器）与 X-Admin-Token（脚本/curl）两种携带方式。
"""
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Dict, Optional, Tuple

from fastapi import HTTPException, Request, Response

import config as appconfig

COOKIE = "tvbox_sid"
TTL = 7 * 24 * 3600
SESSIONS: Dict[str, float] = {}   # sid -> 过期时间戳

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(BASE, "data")
PW_FILE = os.path.join(DATA_DIR, "admin_password.txt")


def _hash(password: str, salt: str) -> str:
    return hashlib.sha256((salt + password).encode("utf-8")).hexdigest()


def _read_store() -> Dict[str, str]:
    cfg = appconfig.load()
    raw = cfg.get("admin_password") or ""
    if raw.startswith("sha256$"):
        parts = raw.split("$")
        if len(parts) == 3:
            return {"salt": parts[1], "hash": parts[2]}
    return {}


def ensure_password() -> str:
    """确保存在密码；首次运行生成随机密码并写入 data/admin_password.txt。

    返回明文密码（仅在刚生成时非空，方便运维读取）。
    """
    cfg = appconfig.load()
    raw = cfg.get("admin_password") or ""
    if raw.startswith("sha256$"):
        return ""
    # 云托管（HF Space / Render）可用 ADMIN_PASSWORD 指定初始密码，省得去翻日志
    plain = (os.environ.get("ADMIN_PASSWORD") or "").strip() or raw or secrets.token_urlsafe(9)
    salt = secrets.token_hex(8)
    appconfig.save({"admin_password": f"sha256${salt}${_hash(plain, salt)}"})
    os.makedirs(os.path.dirname(PW_FILE), exist_ok=True)
    with open(PW_FILE, "w", encoding="utf-8") as f:
        f.write(plain + "\n")
    try:
        os.chmod(PW_FILE, 0o600)
    except Exception:
        pass
    return plain


def set_password(new_password: str):
    salt = secrets.token_hex(8)
    appconfig.save({"admin_password": f"sha256${salt}${_hash(new_password, salt)}"})
    os.makedirs(os.path.dirname(PW_FILE), exist_ok=True)
    with open(PW_FILE, "w", encoding="utf-8") as f:
        f.write(new_password + "\n")
    try:
        os.chmod(PW_FILE, 0o600)
    except Exception:
        pass
    SESSIONS.clear()   # 改密后所有会话失效


def check_password(password: str) -> bool:
    st = _read_store()
    if not st:
        return False
    return hmac.compare_digest(_hash(password or "", st["salt"]), st["hash"])


# ---------------------------------------------------------------- 远程令牌
# 用于脚本 / 手机快捷指令 / 第三方后台调用，不需要走登录会话。
def _read_token() -> Dict[str, str]:
    raw = appconfig.load().get("api_token") or ""
    if raw.startswith("sha256$"):
        parts = raw.split("$")
        if len(parts) == 3:
            return {"salt": parts[1], "hash": parts[2]}
    return {}


def has_api_token() -> bool:
    return bool(_read_token())


def set_api_token(plain: str):
    salt = secrets.token_hex(8)
    appconfig.save({"api_token": f"sha256${salt}${_hash(plain, salt)}"})


def clear_api_token():
    appconfig.save({"api_token": ""})


def check_api_token(token: str) -> bool:
    st = _read_token()
    if not st or not token:
        return False
    return hmac.compare_digest(_hash(token, st["salt"]), st["hash"])


def create_session() -> str:
    sid = secrets.token_urlsafe(24)
    SESSIONS[sid] = time.time() + TTL
    return sid


def destroy_session(sid: str):
    SESSIONS.pop(sid, None)


def _gc():
    now = time.time()
    for k, exp in list(SESSIONS.items()):
        if exp < now:
            SESSIONS.pop(k, None)


def current_sid(request: Request) -> Optional[str]:
    sid = request.cookies.get(COOKIE)
    if sid:
        return sid
    auth = request.headers.get("x-admin-token") or ""
    if auth:
        return auth.strip()
    bearer = request.headers.get("authorization") or ""
    if bearer.lower().startswith("bearer "):
        return bearer[7:].strip()
    return None


def is_authed(request: Request) -> bool:
    sid = current_sid(request)
    if not sid:
        return False
    _gc()
    exp = SESSIONS.get(sid)
    if exp and exp > time.time():
        return True
    # Cookie 里只会是会话；X-Admin-Token / Bearer 还允许长期远程令牌
    return check_api_token(sid)


def require_admin(request: Request):
    """FastAPI 依赖：未登录抛 401。"""
    if not is_authed(request):
        raise HTTPException(401, "未登录或会话已过期")
    return True


def set_cookie(resp: Response, sid: str, secure: bool = False):
    resp.set_cookie(COOKIE, sid, max_age=TTL, httponly=True, samesite="lax",
                    path="/", secure=secure)


def clear_cookie(resp: Response):
    resp.delete_cookie(COOKIE, path="/")


def session_count() -> int:
    _gc()
    return len(SESSIONS)
