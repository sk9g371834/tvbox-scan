#!/bin/bash
# 守护脚本：服务 / 隧道掉线自动拉起
#   setsid nohup bash keepalive.sh > keepalive.log 2>&1 &
cd "$(dirname "$0")" || exit 1
PORT="${PORT:-8000}"
mkdir -p data
CF_FAIL=0
PG_FAIL=0

log() { echo "[$(date '+%F %T')] $*"; }

while true; do
  # 1. 本地服务
  if ! curl -s -o /dev/null --max-time 4 "http://127.0.0.1:$PORT/api/public/overview"; then
    log "服务不可用，重启中"
    bash start.sh >/dev/null 2>&1
    sleep 5
  fi

  # 2. Cloudflare 隧道（进程 + 公网探活）
  if ! pgrep -f "cloudflared tunnel" > /dev/null 2>&1; then
    log "Cloudflare 隧道进程不存在，重建中"
    bash tunnel.sh cf >/dev/null 2>&1
  else
    URL=$(cat data/tunnel_url.txt 2>/dev/null)
    if [ -n "$URL" ]; then
      CODE=$(curl -s -o /dev/null -w "%{http_code}" --max-time 12 "$URL/" 2>/dev/null)
      if [ "$CODE" != "200" ]; then
        CF_FAIL=$((CF_FAIL + 1))
        log "Cloudflare 隧道返回 $CODE（第 $CF_FAIL 次）"
        if [ "$CF_FAIL" -ge 3 ]; then
          log "连续失败，重建 Cloudflare 隧道"
          bash tunnel.sh cf >/dev/null 2>&1
          CF_FAIL=0
        fi
      else
        CF_FAIL=0
      fi
    fi
  fi

  # 3. Pinggy 备用隧道（免费档 60 分钟过期，靠公网探活发现）
  URL2=$(cat data/tunnel_url_pinggy.txt 2>/dev/null)
  if ! pgrep -f "a.pinggy.io" > /dev/null 2>&1; then
    log "Pinggy 隧道不存在，重建中"
    bash tunnel.sh pinggy >/dev/null 2>&1
  elif [ -n "$URL2" ]; then
    CODE2=$(curl -s -o /dev/null -w "%{http_code}" --max-time 12 "$URL2/" 2>/dev/null)
    if [ "$CODE2" != "200" ]; then
      PG_FAIL=$((PG_FAIL + 1))
      log "Pinggy 隧道返回 $CODE2（第 $PG_FAIL 次）"
      if [ "$PG_FAIL" -ge 2 ]; then
        log "重建 Pinggy 隧道"
        bash tunnel.sh pinggy >/dev/null 2>&1
        PG_FAIL=0
      fi
    else
      PG_FAIL=0
    fi
  fi

  sleep 30
done
