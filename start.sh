#!/bin/bash
# TVBox 扫源台 启动脚本
cd "$(dirname "$0")" || exit 1

if [ -f .pid ]; then
  kill "$(cat .pid)" 2>/dev/null
  sleep 1
fi
pkill -f "uvicorn main:app" 2>/dev/null
sleep 1

nohup python3 -m uvicorn main:app --host 0.0.0.0 --port "${PORT:-8000}" > server.log 2>&1 &
echo $! > .pid
sleep 2

if curl -s -o /dev/null "http://127.0.0.1:${PORT:-8000}/api/overview"; then
  echo "服务已启动: http://127.0.0.1:${PORT:-8000}"
else
  echo "启动失败，请查看 server.log"
  tail -20 server.log
fi
