#!/bin/bash
# 打包发布：生成 ../tvbox-scanner-v<版本>.zip
cd "$(dirname "$0")" || exit 1
V=$(cat VERSION)
OUT="../tvbox-scanner-v${V}.zip"
rm -f "$OUT"
mkdir -p data && touch data/.gitkeep

zip -rq "$OUT" . \
  -x "data/*" "__pycache__/*" "*.pyc" ".pid" ".tunnel_pid" \
     "server.log" "tunnel.log" "tunnel_lhr.log" "keepalive.log" "lhr.log" \
     ".git/*" ".DS_Store"
zip -q "$OUT" data/.gitkeep
echo "已生成: $(cd .. && pwd)/tvbox-scanner-v${V}.zip"
echo "大小: $(du -h "$OUT" | cut -f1)"
