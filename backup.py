"""数据库快照备份 / 恢复（S3 兼容对象存储）。

云托管（Render / Unikraft 等）容器磁盘是临时的，重启即清空。这里把 SQLite
定期快照成 gzip 传到对象存储，启动时若本地库不存在则自动拉回。

只需要四个环境变量：
    BACKUP_S3_ENDPOINT   https://xxx.r2.cloudflarestorage.com 或 https://s3.us-west-004.backblazeb2.com
    BACKUP_S3_BUCKET     桶名
    BACKUP_S3_KEY_ID     访问密钥 ID
    BACKUP_S3_SECRET     访问密钥
可选：
    BACKUP_S3_REGION     默认 auto（R2 用 auto，B2 用具体区域，MinIO 用 us-east-1）
    BACKUP_S3_PREFIX     对象前缀，默认 tvbox
    BACKUP_INTERVAL      定时检查间隔秒数，默认 300（必须小于实例休眠窗口 900 秒）
"""
import datetime
import gzip
import hashlib
import hmac
import os
import sqlite3
import tempfile
import threading
import time
from urllib.parse import quote, urlparse

import httpx

STATE = {
    "enabled": False,
    "last_upload": 0,
    "last_size": 0,
    "last_error": "",
    "last_restore": 0,
}
_LOCK = threading.Lock()
_LAST_MTIME = 0.0


def _env(key: str, default: str = "") -> str:
    return (os.environ.get(key) or default).strip()


class S3:
    """极简 S3 客户端：只做 PUT / GET 单个对象，够用且不引入 boto3。"""

    def __init__(self):
        self.endpoint = _env("BACKUP_S3_ENDPOINT").rstrip("/")
        self.bucket = _env("BACKUP_S3_BUCKET")
        self.key_id = _env("BACKUP_S3_KEY_ID")
        self.secret = _env("BACKUP_S3_SECRET")
        self.region = _env("BACKUP_S3_REGION", "auto")
        prefix = _env("BACKUP_S3_PREFIX", "tvbox").strip("/")
        self.key = f"{prefix}/tvbox.db.gz" if prefix else "tvbox.db.gz"

    @property
    def enabled(self) -> bool:
        return bool(self.endpoint and self.bucket and self.key_id and self.secret)

    # -------------------------------------------------- SigV4
    def _sign(self, method: str, path: str, body: bytes, extra: dict = None):
        host = urlparse(self.endpoint).netloc
        now = datetime.datetime.utcnow()
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(body).hexdigest()

        headers = {
            "host": host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        if extra:
            headers.update({k.lower(): v for k, v in extra.items()})

        signed = ";".join(sorted(headers))
        canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in sorted(headers))
        canonical_request = "\n".join([
            method, path, "", canonical_headers, signed, payload_hash,
        ])
        scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        string_to_sign = "\n".join([
            "AWS4-HMAC-SHA256", amz_date, scope,
            hashlib.sha256(canonical_request.encode()).hexdigest(),
        ])

        def _hmac(k, m):
            return hmac.new(k, m.encode(), hashlib.sha256).digest()

        k_date = _hmac(("AWS4" + self.secret).encode(), date_stamp)
        k_region = _hmac(k_date, self.region)
        k_service = _hmac(k_region, "s3")
        k_signing = _hmac(k_service, "aws4_request")
        signature = hmac.new(k_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()

        headers["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={self.key_id}/{scope}, "
            f"SignedHeaders={signed}, Signature={signature}"
        )
        headers.pop("host")
        return headers

    def _url(self) -> str:
        return f"{self.endpoint}/{self.bucket}/{quote(self.key, safe='/')}"

    def put(self, body: bytes) -> None:
        url = self._url()
        path = "/" + self.bucket + "/" + quote(self.key, safe="/")
        headers = self._sign("PUT", path, body, {"content-type": "application/gzip"})
        r = httpx.put(url, content=body, headers=headers, timeout=90)
        if r.status_code >= 300:
            raise RuntimeError(f"PUT {r.status_code}: {r.text[:200]}")

    def get(self) -> bytes:
        url = self._url()
        path = "/" + self.bucket + "/" + quote(self.key, safe="/")
        headers = self._sign("GET", path, b"")
        r = httpx.get(url, headers=headers, timeout=90)
        if r.status_code == 404:
            return b""
        if r.status_code >= 300:
            raise RuntimeError(f"GET {r.status_code}: {r.text[:200]}")
        return r.content


def snapshot_bytes(db_path: str) -> bytes:
    """用 SQLite 在线备份 API 取一致快照（WAL 下也安全），再 gzip。"""
    tmp = tempfile.mktemp(suffix=".db")
    src = sqlite3.connect(db_path)
    try:
        dst = sqlite3.connect(tmp)
        try:
            with dst:
                src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    with open(tmp, "rb") as f:
        data = f.read()
    try:
        os.unlink(tmp)
    except OSError:
        pass
    return gzip.compress(data, 6)


def restore_if_needed(db_path: str) -> bool:
    """本地库不存在或为空时，从对象存储拉回快照。"""
    client = S3()
    STATE["enabled"] = client.enabled
    if not client.enabled:
        return False
    if os.path.exists(db_path) and os.path.getsize(db_path) > 0:
        with open(db_path, "rb") as f:
            head = f.read(16)
        if head.startswith(b"SQLite format 3\x00"):
            return False
        # 本地文件存在但不是有效库（半截写入、被别的文件顶掉），交给快照覆盖
        print("[backup] 本地库文件无效，尝试用快照覆盖", flush=True)
    try:
        blob = client.get()
    except Exception as e:
        STATE["last_error"] = f"恢复失败：{e}"
        print(f"[backup] 恢复失败：{e}", flush=True)
        return False
    if not blob:
        return False
    try:
        raw = gzip.decompress(blob)
    except OSError:
        raw = blob
    # 必须确认拿回来的确实是 SQLite 库，否则宁可空库启动，也不要把坏文件写进去
    if not raw.startswith(b"SQLite format 3\x00"):
        STATE["last_error"] = f"快照不是有效的 SQLite 库（{len(raw)} 字节），已忽略"
        print(f"[backup] 快照无效（{len(raw)} 字节），跳过恢复", flush=True)
        return False
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    with open(db_path, "wb") as f:
        f.write(raw)
    STATE["last_restore"] = int(time.time())
    print(f"[backup] 已从对象存储恢复 {len(raw) // 1024} KB 数据", flush=True)
    return True


def upload(db_path: str, force: bool = False) -> bool:
    client = S3()
    STATE["enabled"] = client.enabled
    if not client.enabled:
        return False
    if not force and not os.path.exists(db_path):
        return False
    try:
        blob = snapshot_bytes(db_path)
        client.put(blob)
        with _LOCK:
            STATE["last_upload"] = int(time.time())
            STATE["last_size"] = len(blob)
            STATE["last_error"] = ""
        print(f"[backup] 已上传快照 {len(blob) // 1024} KB", flush=True)
        return True
    except Exception as e:
        STATE["last_error"] = str(e)[:300]
        print(f"[backup] 上传失败：{e}", flush=True)
        return False


def status() -> dict:
    return dict(STATE, interval=int(_env("BACKUP_INTERVAL", "300") or 300))


def _loop(db_path: str, interval: int):
    global _LAST_MTIME
    while True:
        time.sleep(interval)
        try:
            if not os.path.exists(db_path):
                continue
            mtime = os.path.getmtime(db_path)
            # 顺带看 WAL，数据可能还在 wal 里没落盘
            for suffix in ("-wal", "-shm"):
                p = db_path + suffix
                if os.path.exists(p):
                    mtime = max(mtime, os.path.getmtime(p))
            if mtime <= _LAST_MTIME:
                continue
            if upload(db_path):
                _LAST_MTIME = mtime
        except Exception as e:
            STATE["last_error"] = str(e)[:300]


def start_loop(db_path: str) -> bool:
    client = S3()
    STATE["enabled"] = client.enabled
    if not client.enabled:
        return False
    interval = max(60, int(_env("BACKUP_INTERVAL", "300") or 300))
    t = threading.Thread(target=_loop, args=(db_path, interval), daemon=True)
    t.start()
    print(f"[backup] 自动快照已启用，每 {interval} 秒检查一次", flush=True)
    return True
