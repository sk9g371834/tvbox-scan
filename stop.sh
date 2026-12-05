#!/bin/bash
cd "$(dirname "$0")" || exit 1
pkill -f keepalive.sh 2>/dev/null
[ -f .pid ] && kill "$(cat .pid)" 2>/dev/null
pkill -f "uvicorn main:app" 2>/dev/null
pkill -f "cloudflared tunnel" 2>/dev/null
pkill -f "localhost.run" 2>/dev/null
echo "已停止服务与隧道"
