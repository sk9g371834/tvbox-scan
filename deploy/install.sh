#!/usr/bin/env bash
# TVBox 扫源台 · VPS 一键部署（Ubuntu / Debian）
#
# 用法（在项目根目录执行）：
#   bash deploy/install.sh                 # 装到 /opt/tvbox-scanner，端口 8000
#   PORT=9000 bash deploy/install.sh       # 换端口
#   DIR=/srv/tvbox bash deploy/install.sh  # 换目录
#   bash deploy/install.sh --tunnel        # 额外装 Cloudflare 临时隧道（机器没有公网 IP 时用）
#
# 适用：Oracle Cloud 永久免费 ARM/AMD 实例、GCP e2-micro、腾讯云/阿里云轻量、任意 Ubuntu 22.04+。
set -euo pipefail

PORT="${PORT:-8000}"
DIR="${DIR:-/opt/tvbox-scanner}"
SERVICE="tvbox-scanner"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WANT_TUNNEL=0
[[ "${1:-}" == "--tunnel" ]] && WANT_TUNNEL=1

say() { printf '\033[36m[TVBox]\033[0m %s\n' "$*"; }
die() { printf '\033[31m[TVBox] 失败：%s\033[0m\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "请用 root 运行（sudo bash deploy/install.sh）"
command -v apt-get >/dev/null || die "仅支持 Debian/Ubuntu 系"

say "1/6 安装系统依赖"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip curl ca-certificates rsync >/dev/null

say "2/6 复制程序到 $DIR"
mkdir -p "$DIR"
if [[ "$(readlink -f "$ROOT")" == "$(readlink -f "$DIR")" ]]; then
  say "已在目标目录，跳过复制"
elif command -v rsync >/dev/null; then
  rsync -a --delete \
    --exclude '.venv' --exclude '__pycache__' --exclude 'data/*.db*' \
    --exclude '*.log' --exclude '.git' \
    "$ROOT"/ "$DIR"/
else
  ( cd "$ROOT" && tar -cf - --exclude=.venv --exclude=__pycache__ --exclude='*.log' --exclude=.git . ) \
    | ( cd "$DIR" && tar -xf - )
fi
mkdir -p "$DIR/data"

say "3/6 创建虚拟环境并安装依赖"
[[ -d "$DIR/.venv" ]] || python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q --upgrade pip
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"

say "4/6 写入 systemd 服务"
cat > "/etc/systemd/system/${SERVICE}.service" <<EOF
[Unit]
Description=TVBox Scanner
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$DIR
Environment=PORT=$PORT
Environment=PYTHONUNBUFFERED=1
Environment=TZ=Asia/Shanghai
ExecStart=$DIR/.venv/bin/python -m uvicorn main:app --host 0.0.0.0 --port $PORT
Restart=always
RestartSec=5
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now "$SERVICE" >/dev/null
sleep 2
systemctl is-active --quiet "$SERVICE" || { journalctl -u "$SERVICE" -n 30 --no-pager; die "服务未能启动"; }

say "5/6 自检"
for i in $(seq 1 15); do
  if curl -fsS --max-time 3 "http://127.0.0.1:${PORT}/api/public/overview" >/dev/null; then break; fi
  sleep 1
done
curl -fsS --max-time 5 "http://127.0.0.1:${PORT}/api/public/overview" >/dev/null || die "接口无响应，看 journalctl -u $SERVICE -f"
[[ -f /etc/ufw/ufw.conf ]] && ufw allow "${PORT}/tcp" >/dev/null 2>&1 || true

say "6/6 完成"
IP="$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || echo '服务器IP')"
PW="$(cat "$DIR/data/admin_password.txt" 2>/dev/null || echo '见日志')"
cat <<EOF

  前台（公开只读）: http://${IP}:${PORT}/
  后台（需密码）  : http://${IP}:${PORT}/admin
  后台密码        : ${PW}
  安装目录        : ${DIR}
  日志            : journalctl -u ${SERVICE} -f
  重启            : systemctl restart ${SERVICE}

  下一步建议：
    1) 登录后台 → 参数配置 → 填 GitHub Token（不填也能跑，填了发现能力更强）
    2) 改掉初始密码，并 rm ${DIR}/data/admin_password.txt
    3) 想用域名 + HTTPS：见 docs/FREE-HOSTING.md 第 4 节

EOF

if [[ $WANT_TUNNEL -eq 1 ]]; then
  say "安装 Cloudflare 临时隧道（无公网 IP 时用）"
  ARCH="$(uname -m)"; case "$ARCH" in x86_64) A=amd64;; aarch64|arm64) A=arm64;; *) die "不支持的架构 $ARCH";; esac
  curl -fsSL -o /usr/local/bin/cloudflared \
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${A}"
  chmod +x /usr/local/bin/cloudflared
  cat > /etc/systemd/system/tvbox-tunnel.service <<EOF
[Unit]
Description=TVBox Cloudflare Quick Tunnel
After=network-online.target ${SERVICE}.service

[Service]
ExecStart=/usr/local/bin/cloudflared tunnel --no-autoupdate --url http://127.0.0.1:${PORT}
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now tvbox-tunnel >/dev/null
  say "等隧道分配地址（约 20 秒）"
  for i in $(seq 1 20); do
    URL="$(journalctl -u tvbox-tunnel --no-pager 2>/dev/null | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | tail -1 || true)"
    [[ -n "$URL" ]] && break
    sleep 2
  done
  if [[ -n "${URL:-}" ]]; then
    echo "$URL" > "$DIR/data/tunnel_url.txt"
    cat <<EOF

  公网地址: ${URL}
  后台     : ${URL}/admin
  （临时域名，隧道重启会变；要固定地址请配自有域名，见 docs/FREE-HOSTING.md）

EOF
  else
    echo "  隧道已启动但暂未取到地址，稍后执行：journalctl -u tvbox-tunnel | grep trycloudflare"
  fi
fi
