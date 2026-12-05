#!/usr/bin/env python3
"""把扫源台一键部署到 Hugging Face Spaces。

用法：
    export HF_TOKEN=hf_xxxxxxxx        # 在 https://huggingface.co/settings/tokens 建 write 令牌
    python3 deploy/huggingface/deploy.py

可选参数：
    --repo   your-name/tvbox-scan      # 默认 <你的用户名>/tvbox-scan
    --password 自定义后台密码          # 默认随机生成
    --private                          # 私有 Space（免费档不支持，会失败）
    --no-wait                          # 推完就返回，不等构建完成
"""
import argparse
import os
import re
import secrets
import shutil
import string
import sys
import tempfile
import time
from pathlib import Path

from huggingface_hub import (
    HfApi,
    add_space_secret,
    create_repo,
    get_space_runtime,
    upload_folder,
    whoami,
)

ROOT = Path(__file__).resolve().parents[2]
SKIP_DIRS = {".git", ".venv", "__pycache__", "node_modules"}
SKIP_FILES = {".pid", ".tunnel_pid"}
SKIP_SUFFIX = {".log", ".pyc", ".db", ".db-shm", ".db-wal"}

CARD = """---
title: TVBox 扫源台
emoji: 📺
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 8000
pinned: false
license: mit
short_description: TVBox 点播/直播源扫描与订阅生成
---

# TVBox 扫源台

TVBox 点播接口 / 直播清单的扫描、评分与订阅生成。后台 `/admin` 需密码，
前台 `/` 公开只读。

- 扫描：手动 / 全量 / 定时复检，支持 GitHub 仓库与代码搜索发现新源
- 校验：接口可用性、片库量、搜索能力、延迟打分
- 导出：JSON / TXT / CSV / ZIP / M3U，直接生成 TVBox 订阅

初始密码由部署脚本通过 `ADMIN_PASSWORD` 注入，登录后请立即修改。
免费 Space 在 48 小时无访问后休眠，冷启动约 30–60 秒；容器重启会清空 `data/`。
"""


def log(msg):
    print(f"\033[36m[HF]\033[0m {msg}", flush=True)


def die(msg):
    print(f"\033[31m[HF] 失败：{msg}\033[0m", file=sys.stderr)
    sys.exit(1)


def should_skip(p: Path) -> bool:
    if any(part in SKIP_DIRS for part in p.parts):
        return True
    if p.name in SKIP_FILES or p.name.startswith(".DS_Store") or p.name.startswith("tunnel_url"):
        return True
    if p.suffix in SKIP_SUFFIX:
        return True
    if p.name.startswith("tvbox.db"):
        return True
    return False


def stage(dst: Path, password: str):
    """复制项目到临时目录，并写入 Space 需要的根 README。"""
    dst_r = dst.resolve()
    for item in ROOT.rglob("*"):
        rel = item.relative_to(ROOT)
        try:
            item.resolve().relative_to(dst_r)      # 跳过目标目录自身，避免递归套娃
            continue
        except ValueError:
            pass
        if should_skip(rel):
            continue
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
    # HF 只认根目录 README 的 YAML 头，项目 README 另存一份
    (dst / "PROJECT_README.md").write_text((ROOT / "README.md").read_text(encoding="utf-8"),
                                           encoding="utf-8")
    (dst / "README.md").write_text(CARD, encoding="utf-8")
    (dst / "data").mkdir(exist_ok=True)
    (dst / "data" / ".gitkeep").write_text("", encoding="utf-8")
    # 不把本地密码带上去
    pw_file = dst / "data" / "admin_password.txt"
    if pw_file.exists():
        pw_file.unlink()
    return dst


def gen_password(n=12):
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="")
    ap.add_argument("--password", default="")
    ap.add_argument("--private", action="store_true")
    ap.add_argument("--no-wait", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="只生成待上传目录，不联网")
    args = ap.parse_args()

    if args.dry_run:
        out = ROOT / "build-space"
        shutil.rmtree(out, ignore_errors=True)
        stage(out, "dry-run-password")
        n = sum(1 for _ in out.rglob("*") if _.is_file())
        log(f"已生成 {out}（{n} 个文件），可直接 docker build 验证")
        return

    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if not token:
        die("没找到 HF_TOKEN。先 export HF_TOKEN=hf_xxx（需 write 权限）")
    api = HfApi(token=token)

    try:
        me = whoami(token=token)
    except Exception as e:
        die(f"令牌无效：{e}")
    user = me.get("name") or me.get("user", "")
    if not user:
        die("拿不到用户名，令牌可能没有 read 权限")
    log(f"已登录：{user}（{me.get('type', 'user')}）")

    repo_id = args.repo or f"{user}/tvbox-scan"
    repo_id = repo_id.lower()
    if not re.fullmatch(r"[a-z0-9._-]+/[a-z0-9._-]+", repo_id):
        die(f"仓库名不合法：{repo_id}")
    password = args.password or gen_password()
    if len(password) < 8:
        die("密码至少 8 位")

    log(f"创建 Space：{repo_id}（Docker / CPU basic / {'私有' if args.private else '公开'}）")
    try:
        url = create_repo(repo_id, repo_type="space", space_sdk="docker",
                          private=args.private, exist_ok=True, token=token)
        log(f"仓库就绪：{url}")
    except Exception as e:
        msg = str(e)
        if "402" in msg or "payment" in msg.lower():
            die("免费账号不能建私有 Space，去掉 --private 重试")
        if "403" in msg:
            die("令牌没有 write 权限，去 https://huggingface.co/settings/tokens 重新建一个 write 令牌")
        die(f"创建失败：{msg}")

    log("注入后台密码（ADMIN_PASSWORD secret）")
    try:
        add_space_secret(repo_id, "ADMIN_PASSWORD", password, token=token)
    except Exception as e:
        log(f"警告：secret 写入失败（{e}），密码改从构建日志里找")

    tmp = Path(tempfile.mkdtemp(prefix="tvbox-hf-"))
    try:
        log("准备文件（剔除本地数据库、日志、虚拟环境）")
        stage(tmp, password)
        files = sum(1 for _ in tmp.rglob("*") if _.is_file())
        log(f"上传 {files} 个文件…")
        upload_folder(folder_path=str(tmp), repo_id=repo_id, repo_type="space",
                      commit_message="deploy tvbox-scanner", token=token,
                      ignore_patterns=["*.log", "data/*.db*", "__pycache__/*", ".venv/*"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    space_url = f"https://huggingface.co/spaces/{repo_id}"
    app_url = f"https://{repo_id.replace('/', '-').replace('_', '-').lower()}.hf.space"
    log(f"已推送：{space_url}")

    if not args.no_wait:
        log("等构建（首次约 3–6 分钟，Ctrl-C 可退出，构建会继续）")
        last = ""
        deadline = time.time() + 15 * 60
        while time.time() < deadline:
            try:
                stage_name = get_space_runtime(repo_id, token=token).stage
            except Exception:
                stage_name = "UNKNOWN"
            if stage_name != last:
                log(f"状态：{stage_name}")
                last = stage_name
            if stage_name in ("RUNNING",):
                break
            if stage_name in ("BUILD_ERROR", "CONFIG_ERROR", "RUNTIME_ERROR"):
                die(f"构建失败（{stage_name}），去 {space_url}/logs 看日志")
            time.sleep(6)

    print()
    print("=" * 58)
    print(f"  前台：{app_url}/")
    print(f"  后台：{app_url}/admin")
    print(f"  密码：{password}")
    print(f"  空间：{space_url}")
    print("=" * 58)
    print("  首次打开可能需要 30–60 秒冷启动；密码可在后台「参数配置」里改。")


if __name__ == "__main__":
    main()
