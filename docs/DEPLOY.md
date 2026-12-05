# 部署指南 · v1.3.7

## 1. 环境要求

- Python 3.9+（推荐 3.11），pip
- 1 核 512 MB 起；并发 40 时峰值内存约 120–150 MB
- 可访问公网；部分采集站位于境外，国内机器可用率会偏低（属正常现象）
- 端口 8000（可用 `PORT` 环境变量修改）
- 数据目录默认 `./data`，可用 `DATA_DIR` 改到持久盘（Docker/云托管常用）
- 无需 MySQL/Redis，SQLite 内嵌

## 0. 免费托管

不想自己管机器？[`FREE-HOSTING.md`](FREE-HOSTING.md) 里有 Render / Hugging Face /
Oracle 永久免费 VPS 的对比与步骤；VPS 场景直接跑：

```bash
sudo bash deploy/install.sh            # 装到 /opt/tvbox-scanner:8000
sudo bash deploy/install.sh --tunnel   # 顺带开 Cloudflare 临时隧道
```

## 1.5 首次启动会生成后台密码

服务第一次启动时自动生成管理密码，并打印在日志里：

```
[TVBox 扫源台] 已生成后台密码：xxxxxxxxxxx（保存在 data/admin_password.txt）
```

- 查看：`cat data/admin_password.txt`
- 登录：`http://你的地址/login`
- 公开页：`http://你的地址/`（无需登录）
- 忘记密码：`rm data/admin_password.txt && bash start.sh`，会重新生成

> 生产环境请立即登录改密（参数配置 → 后台密码），并删除 `data/admin_password.txt`。

## 2. 解压与安装

```bash
unzip tvbox-scanner-v1.3.7.zip -d /opt
cd /opt/tvbox-scanner
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
bash start.sh
```

访问 `http://服务器IP:8000`。

## 3. 后台常驻

### 3.1 systemd（推荐）

```ini
# /etc/systemd/system/tvbox-scanner.service
[Unit]
Description=TVBox Scanner
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/tvbox-scanner
Environment=PORT=8000
ExecStart=/opt/tvbox-scanner/.venv/bin/python -m uvicorn main:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
systemctl daemon-reload
systemctl enable --now tvbox-scanner
systemctl status tvbox-scanner
journalctl -u tvbox-scanner -f
```

### 3.2 Docker

```bash
docker build -t tvbox-scanner:1.3.7 .
docker run -d --name tvbox-scanner \
  -p 8000:8000 \
  -v /opt/tvbox-data:/app/data \
  --restart unless-stopped \
  tvbox-scanner:1.3.7
```

### 3.3 简单后台（脚本）

```bash
cd /opt/tvbox-scanner
setsid nohup bash keepalive.sh > keepalive.log 2>&1 &
```

`keepalive.sh` 每 30 秒检查服务与隧道，掉线自动拉起。

## 4. Nginx 反向代理

```nginx
server {
    listen 80;
    server_name tv.example.com;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;      # WebSocket
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 300s;
    }
}
```

> WebSocket 必须转发 `Upgrade` 头，否则进度条不刷新。

如需鉴权：

```bash
htpasswd -c /etc/nginx/.htpasswd admin
# 程序已内置登录鉴权，通常不需要再加 auth_basic；
# 如需在网关层再加一道，可启用：
# auth_basic "TVBox"; auth_basic_user_file /etc/nginx/.htpasswd;
```

## 5. 公网隧道

```bash
bash tunnel.sh cf    # Cloudflare，地址写入 data/tunnel_url.txt
bash tunnel.sh lhr   # localhost.run 备用
```

生产建议自有域名：

```bash
cloudflared tunnel login
cloudflared tunnel create tvbox
cloudflared tunnel route dns tvbox tv.example.com
cloudflared tunnel run --url http://127.0.0.1:8000 tvbox
```

免费隧道为临时地址，进程退出即失效，且部分地区可能无法访问。

## 6. 防火墙

```bash
ufw allow 8000/tcp        # 直接暴露
# 或只允许本机 + Nginx
ufw allow 80,443/tcp
```

## 7. 数据备份与迁移

```bash
tar czf tvbox-data-$(date +%F).tgz data/
```

迁移：新机器装好代码后，把 `data/` 覆盖过去再启动即可，无需初始化。

## 7.5 掉线了怎么办

容器 / 沙箱 / 云主机休眠后，所有进程（uvicorn、cloudflared、keepalive）会被一起清掉，
表现为公网地址打不开。一条命令恢复：

```bash
bash revive.sh
```

它会依次检查本地服务、Cloudflare 隧道、Pinggy 隧道、守护进程，缺哪个补哪个，
最后打印当前可用地址与订阅链接。**隧道重建后地址会变**，以输出为准。

只想看状态：

```bash
bash tunnel.sh status
```

判断是哪一层挂了：

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `127.0.0.1:8000` 也不通 | 服务进程被杀 | `bash start.sh` |
| 本地通、公网 502/000 | 隧道进程被杀或域名未生效 | `bash tunnel.sh cf`，等 20–40 秒 |
| 公网 200 但页面空白 | 前端缓存旧地址 | 强刷 Ctrl+F5 |
| 只有 Pinggy 地址失效 | 免费档 60 分钟过期 | `bash tunnel.sh pinggy` |

> 需要真正 7×24 不掉线，别用免费隧道：把服务部署到 VPS，用 systemd 托管（见 3.1），
> 再配自有域名 + Cloudflare Tunnel（见 5）。免费隧道只适合临时演示。

## 8. 健康检查

```bash
curl -s http://127.0.0.1:8000/api/overview | head -c 200
```

返回 JSON 即正常。可配合 `curl -f` 做探活。
