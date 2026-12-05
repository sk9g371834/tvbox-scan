#!/bin/bash
# 一键恢复：服务 + 双隧道 + 守护，最后打印可用地址
# 沙箱休眠/重启后所有进程会被清掉，跑这一条即可
cd "$(dirname "$0")" || exit 1
PORT="${PORT:-8000}"

echo "== 1/4 检查本地服务 =="
if curl -s -o /dev/null --max-time 4 "http://127.0.0.1:$PORT/api/public/overview"; then
  echo "   服务已在运行"
else
  echo "   启动服务…"
  bash start.sh >/dev/null 2>&1
  sleep 4
fi
curl -s -o /dev/null --max-time 5 "http://127.0.0.1:$PORT/api/public/overview" \
  && echo "   本地正常" || { echo "   启动失败，查看 server.log"; tail -20 server.log; exit 1; }

echo "== 2/4 检查隧道 =="
CF_URL=$(cat data/tunnel_url.txt 2>/dev/null)
if pgrep -f "cloudflared tunnel" >/dev/null 2>&1 && [ -n "$CF_URL" ] \
   && [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 12 "$CF_URL/" 2>/dev/null)" = "200" ]; then
  echo "   Cloudflare 隧道正常"
else
  echo "   重建 Cloudflare 隧道…"
  bash tunnel.sh cf >/dev/null 2>&1
fi

PG_URL=$(cat data/tunnel_url_pinggy.txt 2>/dev/null)
if pgrep -f "a.pinggy.io" >/dev/null 2>&1 && [ -n "$PG_URL" ] \
   && [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 12 "$PG_URL/" 2>/dev/null)" = "200" ]; then
  echo "   Pinggy 隧道正常"
else
  echo "   重建 Pinggy 隧道…"
  bash tunnel.sh pinggy >/dev/null 2>&1
fi

echo "== 3/4 启动守护 =="
if ps -eo args | grep -q "^bash keepalive.sh"; then
  echo "   守护已在运行"
else
  setsid nohup bash keepalive.sh > keepalive.log 2>&1 < /dev/null &
  sleep 2
  echo "   守护已启动"
fi

echo "== 4/4 结果 =="
bash tunnel.sh status

TOK=$(python3 -c "from store import store; print(store.get_setting('sub_token') or '')" 2>/dev/null)
CF_URL=$(cat data/tunnel_url.txt 2>/dev/null)
[ -n "$CF_URL" ] && [ -n "$TOK" ] && echo "订阅地址: $CF_URL/sub/$TOK.json"
