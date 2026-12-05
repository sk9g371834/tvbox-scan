# 免费服务器 & 远程后台 · 选型与部署

目标：让扫源台有一个**别人能访问、你能远程管**的地址，且尽量不花钱。

## 0. 先看结论

| 方案 | 免费额度 | 地址 | 会不会睡 | 门槛 |
| --- | --- | --- | --- | --- |
| **本机沙箱 + 隧道**（当前在用） | 无限制 | 每次重建就变 | 沙箱休眠即断 | 无，已就绪 |
| **Render** | 512 MB / 750 小时每月 | 固定 `xxx.onrender.com` | 15 分钟无访问休眠 | GitHub 账号 |
| **Hugging Face Spaces** | 2 vCPU / 16 GB | 固定 `xxx.hf.space` | 48 小时无访问休眠 | HF 账号 |
| **Oracle Cloud 永久免费** | 4 核 24 G ARM 或 2 台 AMD 小机 | 固定公网 IP | 不休眠 | 信用卡验证（不扣费） |
| Koyeb / Zeabur / ClawCloud | 小额免费额度 | 固定 | 会缩容到 0 | 账号 + 绑卡 |

一句话建议：

- **只想马上能用** → 第 1 节，已经跑着了，复制地址就能进后台。
- **要固定地址、不想管机器** → 第 2 节 Render，5 分钟，最省事。
- **要真服务器、能跑长任务、数据不丢** → 第 4 节 Oracle 永久免费，`deploy/install.sh` 一条命令装完。

> 免费档共同的天花板：**磁盘是临时的**（容器重启 SQLite 就没了），**空闲会休眠**（冷启动 30–60 秒）。
> 要长期稳定，最后都要落到「自有域名 + 一台不会睡的机器」上。

---

## 1. 现在就能用（0 成本，已在运行）

沙箱里服务 + Cloudflare 隧道都在跑，直接访问：

| 入口 | 地址 |
| --- | --- |
| 前台（公开只读） | https://hip-distributor-angela-skirts.trycloudflare.com/ |
| 后台（需密码） | https://hip-distributor-angela-skirts.trycloudflare.com/admin |
| 备用线路 | https://xcxbi-129-226-158-223.run.pinggy-free.link/ |
| 订阅地址 | 后台首页「订阅」卡片里复制 |

后台密码在 `data/admin_password.txt`。

**局限**：地址随隧道重建而变；沙箱休眠会清掉所有进程。掉线后在项目目录跑一条：

```bash
bash revive.sh
```

它会重新拉起服务 + 双隧道 + 守护，并打印新地址。这套方案适合自己用、临时分享，
不适合当长期服务——所以往下看。

---

## 2. Render（推荐先试，5 分钟）

免费 Docker Web Service，固定子域，自带 HTTPS，不用管系统。

1. 把项目推到自己的 GitHub 仓库（私有库也行）。
2. 打开 https://dashboard.render.com → **New → Blueprint** → 选这个仓库。
3. Render 自动读到根目录的 `deploy/render.yaml`（Docker、free、新加坡），点 **Apply**。
   - 或者走 **New → Web Service** 手动选 Docker，Plan 选 **Free**。
4. 等 3–5 分钟构建完成，拿到 `https://tvbox-scanner-xxxx.onrender.com`。
5. 首次启动的密码在 Render 的 **Logs** 里搜 `已生成后台密码`，登录 `/admin` 后立刻改密。

**没有 GitHub 也能部署**：Render 支持「Public Git repository」。
本项目的源码已经镜像到 Hugging Face 的免费静态仓库
`https://huggingface.co/spaces/ds8b9/tvbox-scan`（可匿名 `git clone`），
Render → New → Web Service → 选 **Public Git repository**，粘贴这个地址即可：

| 配置项 | 值 |
| --- | --- |
| Branch | `main` |
| Runtime | Docker |
| Dockerfile Path | `./Dockerfile` |
| Region | Singapore |
| Instance Type | Free |
| Health Check Path | `/api/public/overview` |

有 API Key 的话也可以全自动：

```bash
export RENDER_API_KEY=rnd_xxxxxxxx
python3 deploy/render/deploy.py
```

**注意**

- 免费实例 15 分钟没有 HTTP 请求就休眠，下次访问冷启动约 30 秒。
- **长扫描可能被休眠打断**：扫描是后台任务，不算「访问」。要跑全量扫描，先打开后台页面挂着，
  或用第 6 节的令牌每 10 分钟 `curl` 一次 `/api/overview` 保活。
- 免费档没有持久盘，重启后数据清空。想保留就升级 Starter 挂盘，并设环境变量
  `DATA_DIR=/var/data`（本版已支持，SQLite 与密码文件都会写到这里）。

---

## 3. Hugging Face Spaces

> **2026-12 实测：免费档已不能跑 Docker Space。**
> `POST /api/repos/create` 直接返回 `402 Payment Required`：
> 「Static Spaces are free for everyone, but hosting Gradio and Docker Spaces on
> free cpu-basic requires a PRO subscription」。也就是说免费额度只剩**静态 Space**，
> 只能放网页文件，跑不了 FastAPI 后端。要用 HF 跑，只能开 PRO（$9/月）。
>
> 变通用法（已在本项目验证）：用**免费的静态 Space 当公开 Git 仓库**，
> 把源码放上去（`https://huggingface.co/spaces/<用户名>/<空间名>` 可匿名 `git clone`），
> 再让 Render 以「Public Git repository」方式拉取构建。仓库
> `ds8b9/tvbox-scan` 就是这么来的。

如果你有 HF PRO，或者想用免费静态 Space 托管代码：

**一条命令部署**（先去 https://huggingface.co/settings/tokens 建一个 **Write** 令牌）：

```bash
export HF_TOKEN=hf_xxxxxxxxxxxxxxxx
python3 deploy/huggingface/deploy.py
```

脚本会建 Space、注入后台密码、上传文件、等构建完成，最后打印前台 / 后台地址。
换仓库名 `--repo 用户名/xxx`，指定密码 `--password xxx`，只看不传 `--dry-run`。
细节见 [`deploy/huggingface/README.md`](../deploy/huggingface/README.md)。

---

## 4. Oracle Cloud 永久免费（最像「真服务器」）

Always Free 额度长期有效：ARM 最高 4 核 24 G，或 2 台 AMD 微型机，固定公网 IP，不休眠，
可以随便跑定时任务、挂域名。注册要**信用卡验证**（验证扣 1 美元左右，会退），这是唯一门槛。

1. 注册 https://www.oracle.com/cloud/free/ ，区域选**日本/新加坡/韩国**（国内延迟低）。
2. 控制台 → Compute → Instances → **Create Instance**：
   - Image：**Ubuntu 22.04**
   - Shape：`VM.Standard.A1.Flex`（ARM，1–4 OCPU、6–24 GB 随便给）；抢不到就先用 `VM.Standard.E2.1.Micro`
   - 勾选 **Assign a public IPv4 address**，下载保存 SSH 私钥
3. 开端口（两处都要）：
   - 实例所在子网的 **Security List** → Add Ingress Rule：`0.0.0.0/0`，TCP `8000`
   - 机器上：`sudo iptables -I INPUT -p tcp --dport 8000 -j ACCEPT`（Oracle 镜像默认带 iptables 规则）
4. 上传代码并安装：

```bash
# 本机打包
bash package.sh                       # 生成 tvbox-scanner-v1.3.7.zip
scp -i 私钥 tvbox-scanner-v1.3.7.zip ubuntu@<公网IP>:~
ssh -i 私钥 ubuntu@<公网IP>
sudo apt-get install -y unzip && unzip -q tvbox-scanner-v1.3.7.zip -d tvbox-scan
cd tvbox-scan && sudo bash deploy/install.sh
```

脚本会装依赖、建 venv、写 systemd、开防火墙、自检，最后打印后台地址与初始密码。

**没有公网 IP 或被墙**时加一个参数，顺手装 Cloudflare 临时隧道：

```bash
sudo bash deploy/install.sh --tunnel
```

**ARM 实例常见问题**：`Out of host capacity` 就是没库存。换可用域（AD-1/2/3）、换区域，
或写个脚本每 5 分钟重试一次，通常一两天内能抢到。

---

## 5. 域名 + HTTPS（可选，但强烈建议）

有了固定机器后，给个域名就不用记 IP 和端口。

**方式 A：Cloudflare Tunnel（不用开端口，最省事）**

```bash
cloudflared tunnel login
cloudflared tunnel create tvbox
cloudflared tunnel route dns tvbox tv.你的域名.com
cloudflared tunnel run --url http://127.0.0.1:8000 tvbox
```

**方式 B：Caddy 反代（自动签证书）**

```bash
sudo apt install -y caddy
sudo tee /etc/caddy/Caddyfile >/dev/null <<'EOF'
tv.你的域名.com {
    reverse_proxy 127.0.0.1:8000
}
EOF
sudo systemctl reload caddy
```

---

## 6. 外接后台控制（远程令牌）

后台不再是「只能浏览器点」。在 **后台 → 设置 → 远程令牌 → 生成 / 重置**，
会得到一个 `tvb_...` 的令牌（只显示一次，自动复制到剪贴板）。之后任何设备、任何脚本，
带上 `X-Admin-Token` 头就等于登录状态，**不需要 Cookie、不会 7 天过期**。

```bash
BASE=https://你的地址
TOK=tvb_xxxxxxxxxxxxxxxx

# 看状态
curl -s -H "X-Admin-Token: $TOK" $BASE/api/overview | jq '.stats'

# 触发全量扫描
curl -s -X POST -H "X-Admin-Token: $TOK" -H 'Content-Type: application/json' \
     -d '{"mode":"full"}' $BASE/api/scan

# 只扫指定地址
curl -s -X POST -H "X-Admin-Token: $TOK" -H 'Content-Type: application/json' \
     -d '{"mode":"manual","urls":["http://example.com/api.php/provide/vod"]}' $BASE/api/scan

# 停止 / 看日志 / 导出配置
curl -s -X POST -H "X-Admin-Token: $TOK" $BASE/api/scan/stop
curl -s -H "X-Admin-Token: $TOK" $BASE/api/logs | jq -r '.[-10:][]'
curl -s -H "X-Admin-Token: $TOK" "$BASE/api/export?fmt=json" -o tvbox.json
```

可以直接接：**iOS 快捷指令**（Get Contents of URL + Header）、**安卓 HTTP Shortcuts**、
**青龙面板**、**n8n / 群晖任务**、**Uptime Kuma 保活**。

安全提醒：令牌等价于后台密码。泄露就在设置里点一次「生成 / 重置」，旧令牌立刻失效。

---

## 7. 常见坑

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 打开很慢，第一次 30 秒才出页面 | 免费实例冷启动 | 正常，或加个定时探活 |
| 扫到一半停了 | 实例休眠 / 被杀 | 换 HF 或 Oracle；或定时 curl 保活 |
| 重启后源库空了 | 免费档磁盘是临时的 | 挂持久盘 + `DATA_DIR`，或定期导出 JSON |
| 后台 401 | 会话过期或换机器重启 | 重新登录，或改用远程令牌 |
| 隧道地址打不开 | 免费隧道被网络拦截 / 已重建 | `bash revive.sh` 取新地址 |
| 采集站全超时 | 机器在境外、目标在国内 | 属正常，境外站成功率反而更高 |
