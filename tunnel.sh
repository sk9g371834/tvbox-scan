#!/bin/bash
# 启动公网隧道
#   bash tunnel.sh cf       Cloudflare 快速隧道（默认，地址稳定、无时长限制，但部分网络会被拦）
#   bash tunnel.sh pinggy   Pinggy（响应快，免费档 60 分钟需重建）
#   bash tunnel.sh lhr      localhost.run（备用，免费档限速严重）
#   bash tunnel.sh status   查看当前地址与连通性
cd "$(dirname "$0")" || exit 1
MODE="${1:-cf}"
PORT="${PORT:-8000}"
mkdir -p data

if [ "$MODE" = "status" ]; then
  echo "本地:  http://127.0.0.1:$PORT"
  [ -f data/tunnel_url.txt ] && echo "主地址: $(cat data/tunnel_url.txt)"
  [ -f data/tunnel_url_pinggy.txt ] && echo "备地址: $(cat data/tunnel_url_pinggy.txt)"
  for u in $(cat data/tunnel_url.txt 2>/dev/null) $(cat data/tunnel_url_pinggy.txt 2>/dev/null); do
    code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 15 "$u/" 2>/dev/null)
    echo "  $u -> $code"
  done
  exit 0
fi

if [ "$MODE" = "pinggy" ]; then
  pkill -f "a.pinggy.io" 2>/dev/null
  sleep 1
  : > pinggy.log
  nohup ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    -o ServerAliveInterval=30 -o ExitOnForwardFailure=yes \
    -p 443 -R0:localhost:"$PORT" a.pinggy.io > pinggy.log 2>&1 &
  echo $! > .tunnel_pid
  for _ in $(seq 1 30); do
    URL=$(grep -Eo "https://[a-z0-9.-]+\.(free\.pinggy\.net|run\.pinggy-free\.link)" pinggy.log | head -1)
    [ -n "$URL" ] && break
    sleep 1
  done
  [ -n "$URL" ] && echo "$URL" > data/tunnel_url_pinggy.txt

elif [ "$MODE" = "lhr" ]; then
  pkill -f "localhost.run" 2>/dev/null
  sleep 1
  nohup ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    -o ServerAliveInterval=30 -o ExitOnForwardFailure=yes \
    -R 80:localhost:"$PORT" nokey@localhost.run > tunnel_lhr.log 2>&1 &
  echo $! > .tunnel_pid
  for _ in $(seq 1 25); do
    URL=$(grep -Eo "https://[a-z0-9.-]+\.lhr\.life" tunnel_lhr.log | head -1)
    [ -n "$URL" ] && break
    sleep 1
  done

else
  pkill -f "cloudflared tunnel" 2>/dev/null
  sleep 1
  : > tunnel.log
  nohup cloudflared tunnel --url "http://127.0.0.1:$PORT" --no-autoupdate --protocol http2 > tunnel.log 2>&1 &
  echo $! > .tunnel_pid
  for _ in $(seq 1 30); do
    URL=$(grep -Eo "https://[a-z0-9-]+\.trycloudflare\.com" tunnel.log | head -1)
    [ -n "$URL" ] && break
    sleep 1
  done
fi

if [ -z "$URL" ]; then
  echo "隧道启动失败，请查看 tunnel*.log"
  exit 1
fi

# 新域名 DNS 与边缘节点生效需要 10–40 秒，这里等它真正可访问
for i in $(seq 1 20); do
  CODE=$(curl -s -o /dev/null -w "%{http_code}" --max-time 8 "$URL/" 2>/dev/null)
  [ "$CODE" = "200" ] && break
  sleep 3
done
if [ "$MODE" != "pinggy" ]; then
  echo "$URL" > data/tunnel_url.txt
fi
echo "公网地址: $URL"
