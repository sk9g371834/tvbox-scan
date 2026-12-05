# 卸载指南 · v1.3.7

## 1. 停止运行

```bash
cd /opt/tvbox-scanner

# 停守护
pkill -f keepalive.sh

# 停服务
kill "$(cat .pid 2>/dev/null)" 2>/dev/null
pkill -f "uvicorn main:app"

# 停隧道
pkill -f "cloudflared tunnel"
pkill -f "localhost.run"
```

## 2. 删除文件

```bash
cd /opt
rm -rf tvbox-scanner
```

> 数据库在 `tvbox-scanner/data/tvbox.db`，后台密码明文在 `data/admin_password.txt`，删除目录即彻底清除。
> 如需保留源库与配置，先 `cp -r data /path/to/backup`；仅迁移数据时带上 `data/` 即可，密码与订阅 token 都会保留。

## 3. 清理 systemd

```bash
systemctl disable --now tvbox-scanner
rm -f /etc/systemd/system/tvbox-scanner.service
systemctl daemon-reload
```

## 4. 清理 Docker

```bash
docker rm -f tvbox-scanner
docker rmi tvbox-scanner:1.3.7
docker volume rm tvbox-data          # 若使用了命名卷
```

## 5. 清理 Nginx

```bash
rm -f /etc/nginx/sites-enabled/tvbox.conf
nginx -t && systemctl reload nginx
```

## 6. 清理隧道与客户端

```bash
# Cloudflare 隧道（自有域名模式）
cloudflared tunnel delete tvbox
rm -rf ~/.cloudflared

# 卸载 cloudflared 本体（按安装方式选择）
rm -f /usr/local/bin/cloudflared
# apt remove cloudflared
```

## 7. 清理 Python 环境

```bash
rm -rf /opt/tvbox-scanner/.venv
# 若装在全局环境：
pip uninstall fastapi uvicorn httpx websockets
```

## 8. 清理防火墙规则（可选）

```bash
ufw delete allow 8000/tcp
```

## 9. 检查残留

```bash
pgrep -af "uvicorn|cloudflared|keepalive"
ls /etc/systemd/system | grep tvbox
```

无输出即清理完成。
