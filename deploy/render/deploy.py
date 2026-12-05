#!/usr/bin/env python3
"""用 Render API 创建免费 Web Service（Docker）。

前提：Render 账号 + API Key（Account Settings → API Keys → Create）。
    export RENDER_API_KEY=rnd_xxxxxxxx
    python3 deploy/render/deploy.py

可选：
    --repo     代码仓库（默认 HF 上的公开镜像仓库）
    --name     服务名
    --branch   分支（默认 main）
    --region   singapore / oregon / frankfurt / ohio / virginia
    --password 后台密码（默认随机生成，注入 ADMIN_PASSWORD）
"""
import argparse
import os
import secrets
import string
import sys
import time

import requests

API = "https://api.render.com/v1"
DEFAULT_REPO = "https://huggingface.co/spaces/ds8b9/tvbox-scan"


def log(m):
    print(f"\033[36m[Render]\033[0m {m}", flush=True)


def die(m):
    print(f"\033[31m[Render] 失败：{m}\033[0m", file=sys.stderr)
    sys.exit(1)


def gen_password(n=12):
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(n))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--name", default="tvbox-scanner")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--region", default="singapore")
    ap.add_argument("--password", default="")
    args = ap.parse_args()

    key = os.environ.get("RENDER_API_KEY")
    if not key:
        die("缺 RENDER_API_KEY")
    h = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
         "Accept": "application/json"}

    r = requests.get(f"{API}/owners?limit=20", headers=h, timeout=30)
    if r.status_code == 401:
        die("API Key 无效（401）")
    if r.status_code != 200:
        die(f"取 workspace 失败 {r.status_code}: {r.text[:200]}")
    owners = r.json()
    if not owners:
        die("账号下没有 workspace")
    owner = owners[0]["owner"]
    owner_id = owner["id"]
    log(f"workspace: {owner.get('name') or owner.get('email') or owner_id}")

    password = args.password or gen_password()
    base = {
        "type": "web_service",
        "name": args.name,
        "ownerId": owner_id,
        "repo": args.repo,
        "branch": args.branch,
        "autoDeployTrigger": "off",
        "envVars": [
            {"key": "ADMIN_PASSWORD", "value": password},
            {"key": "TZ", "value": "Asia/Shanghai"},
        ],
    }
    details = {
        "plan": "free",
        "region": args.region,
        "healthCheckPath": "/api/public/overview",
        "envSpecificDetails": {"dockerfilePath": "./Dockerfile"},
    }

    # Render 把 env 改名为 runtime，两套都试一遍
    last_err = ""
    svc = None
    for runtime_key in ("runtime", "env"):
        body = dict(base)
        body["serviceDetails"] = dict(details, **{runtime_key: "docker"})
        log(f"创建服务 {args.name}（free / {args.region} / docker）…")
        r = requests.post(f"{API}/services", headers=h, json=body, timeout=90)
        if r.status_code < 300:
            svc = r.json().get("service", r.json())
            break
        last_err = f"{r.status_code} {r.text[:300]}"
        log(f"  {runtime_key} 方式失败：{last_err}")
        if r.status_code == 402:
            die("账号需要先绑定支付方式（Render 免费实例通常不需要，请确认账号状态）")
        if r.status_code == 409:
            die(f"服务名 {args.name} 已存在，换 --name")
        if r.status_code == 400 and "region" in r.text.lower():
            log("区域不支持，改用 oregon 重试")
            details["region"] = "oregon"
    if not svc:
        die(last_err)

    sid = svc["id"]
    log(f"已创建：{sid}")
    log("等构建（首次 3–6 分钟，超时 10 分钟）")
    url = ""
    deadline = time.time() + 600
    while time.time() < deadline:
        time.sleep(8)
        try:
            d = requests.get(f"{API}/services/{sid}/deploys?limit=1", headers=h, timeout=30).json()
        except Exception:
            continue
        if not d:
            continue
        dep = d[0]["deploy"]
        st = dep.get("status")
        if st == "live":
            url = (svc.get("serviceDetails") or {}).get("url", "") or dep.get("url", "")
            break
        if st in ("build_failed", "update_failed", "canceled", "pre_deploy_failed", "deactivated"):
            die(f"部署失败（{st}）：https://dashboard.render.com/web/{sid}")

    if not url:
        s = requests.get(f"{API}/services/{sid}", headers=h, timeout=30).json()
        url = (s.get("serviceDetails") or {}).get("url", "")

    print()
    print("=" * 60)
    print(f"  前台：{url}/")
    print(f"  后台：{url}/admin")
    print(f"  密码：{password}")
    print(f"  控制台：https://dashboard.render.com/web/{sid}")
    print("=" * 60)
    print("  首次访问冷启动 30–60 秒；空闲 15 分钟会休眠。")


if __name__ == "__main__":
    main()
