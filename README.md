# TVBox 扫源台 v1.3.7

全网采集 TVBox 源 → 自动验证可用性 → 评分排序 → 导出可用配置。

自带前后端的扫描服务：后端异步并发探测，前端实时看板，支持 GitHub 仓库搜索 + 代码搜索 + 伪装文件解码，输出可直接填入 TVBox / 影视仓的订阅地址。

---

## 1. 功能

| 模块 | 说明 |
| --- | --- |
| 配置采集 | 解析种子配置的 `sites`、多仓 `urls`（兼容 `host$$$flag$$$1$$$path`），递归跟进子配置，同时收编配置内 `lives` 直播源 |
| **伪装解码** | 图片 / 压缩包尾部追加的 base64 配置、混淆前缀、单字节 XOR、整体 base64 均可还原 |
| GitHub 发现 | 仓库搜索 → 文件树 → 并发抓取 `.json` `.py` `.js` `.txt` `.m3u` `.m3u8`，从中提取接口与直播清单 |
| **代码搜索** | 走 `/search/code` 按文件内容命中 `api.php/provide/vod`、`"sites" "spider"` 等特征（需 Token） |
| 可用性验证 | 请求 `?ac=videolist&pg=1`，校验 JSON/XML、片单数量；再验证关键词搜索；状态区分「可用 / 空源 / 被拦截 / 失效 / 无效」 |
| 直播校验 | 解析 m3u / txt 清单，统计频道数与分组，抽样 2 条流验证播放连通率 |
| 评分排序 | 速度、片库规模、搜索能力、HTTPS 四项加权，权重可在界面调整 |
| 参数中心 | 并发线程、超时、采集范围、评分权重、搜索关键词、巡检周期、Token 全部可配 |
| 网址检测器 | 粘贴任意地址，按内容嗅探判断类型，伪装配置会显示载体与混淆前缀 |
| **登录鉴权** | `/` 公开只读，`/admin` 后台需密码；SHA-256 加盐存储，支持界面改密 |
| 导出 | JSON / ZIP 整包 / TXT / CSV / M3U / 直播清单，全部带版本号文件名直接下载 |

## 2. 环境要求

| 项目 | 最低 | 推荐 |
| --- | --- | --- |
| 系统 | Linux / macOS / Windows(WSL) | Ubuntu 22.04 |
| Python | 3.9 | 3.11 |
| CPU / 内存 | 1 核 / 512 MB | 2 核 / 1 GB |
| 磁盘 | 100 MB | 500 MB |
| 网络 | 可访问公网（部分采集站需境外网络） | — |
| 依赖 | 无需数据库，SQLite 内嵌 | — |

> 并发 40、超时 10 秒时，单次全量扫描约 1–3 分钟，峰值内存 < 150 MB。

## 3. 快速部署

```bash
unzip tvbox-scanner-v1.3.7.zip -d tvbox-scanner
cd tvbox-scanner
pip3 install -r requirements.txt
bash start.sh                 # 默认 http://127.0.0.1:8000
```

首次启动会自动建库、写入内置种子、**生成后台密码**并打印到日志：

```
[TVBox 扫源台] 已生成后台密码：xxxxxxxxxxx（保存在 data/admin_password.txt）
```

**Docker：**

```bash
docker build -t tvbox-scanner:1.3.7 .
docker run -d --name tvbox-scanner -p 8000:8000 -v $PWD/data:/app/data tvbox-scanner:1.3.7
```

**systemd：** 见 [docs/DEPLOY.md](docs/DEPLOY.md)。

## 4. 访问入口（前台 / 后台）

| 地址 | 权限 | 用途 |
| --- | --- | --- |
| `/` | 公开 | 源库公开页：状态、TOP20 可用源、直播清单、订阅地址、下载 |
| `/login` | 公开 | 登录页 |
| `/admin` | 需登录 | 控制台：扫描、参数、种子池、导出、巡检记录 |
| `/sub/<token>.json` | 公开 | TVBox 订阅地址（token 随机，猜不到） |

未登录访问后台接口一律返回 `401`，前端自动跳转登录页。

**忘记密码**：删除 `data/admin_password.txt` 后重启服务，会重新生成（旧密码同时失效）。
**改密码**：登录后「参数配置 → 后台密码」，改完其它会话立即失效。

**远程控制令牌**：后台 → 设置 → 远程令牌 → 生成，得到 `tvb_...`。
之后任何设备带 `X-Admin-Token: tvb_...` 就能调用全部后台接口，不用登录、不过期，
方便接快捷指令 / 青龙 / n8n。示例见 [docs/FREE-HOSTING.md](docs/FREE-HOSTING.md) 第 6 节。

## 5. 公网访问

> **掉线了先跑 `bash revive.sh`** —— 容器/沙箱休眠会清掉全部进程（服务、隧道、守护），
> 这一条命令会重新拉起并打印当前地址。

**数据不想丢**：云托管容器重启会清空 `data/`。配置四个 `BACKUP_S3_*` 环境变量即可开启
云端快照（每 5 分钟上传、启动自动恢复），详见 [docs/PERSISTENCE.md](docs/PERSISTENCE.md)。

想要**固定地址、长期在线**的免费服务器（Render / Hugging Face / Oracle 永久免费 VPS），
看 [docs/FREE-HOSTING.md](docs/FREE-HOSTING.md)：每个方案都有实测步骤，Oracle 那档配
`bash deploy/install.sh` 一条命令装完（含 systemd、防火墙、可选隧道）。

```bash
bash tunnel.sh cf       # Cloudflare 快速隧道 → https://xxx.trycloudflare.com（默认，无时长限制）
bash tunnel.sh pinggy   # Pinggy 备用 → https://xxx.run.pinggy-free.link（响应快，免费档 60 分钟）
bash tunnel.sh lhr      # localhost.run 备用（免费档限速严重，不推荐）
bash tunnel.sh status   # 查看当前地址与连通性
bash revive.sh          # 一键恢复（服务 + 双隧道 + 守护）
```

地址写入 `data/tunnel_url.txt`（主）与 `data/tunnel_url_pinggy.txt`（备）。
`keepalive.sh` 每 30 秒探活，连续失败会自动重建隧道并更新地址文件。

生产环境建议自有域名 + Cloudflare Tunnel：

```bash
cloudflared tunnel login
cloudflared tunnel create tvbox
cloudflared tunnel route dns tvbox tv.yourdomain.com
cloudflared tunnel run --url http://127.0.0.1:8000 tvbox
```

> 免费隧道是临时地址，进程退出或机器休眠即失效；长期稳定请用自有域名或直接部署在 VPS。

守护（服务或隧道掉线自动拉起，含公网探活）：

```bash
setsid nohup bash keepalive.sh > keepalive.log 2>&1 &
```

> 免费隧道本质是临时通道，地址会变、可能被网络环境拦截。要长期稳定，请用自有域名，
> 或直接把服务部署在能公网访问的 VPS 上（`docs/DEPLOY.md` 有 systemd + Nginx 配置）。

## 6. 使用

1. **总览**：点「开始扫描」，看实时进度、状态构成、TOP10。
2. **点播源**：按状态/评分筛选，复制接口，查看延迟与片库量。
3. **直播源**：查看 m3u/txt 清单的频道数、抽样可播率。
4. **导出订阅**：复制订阅地址，或点按钮直接下载文件（见第 8 节）。
5. **参数配置**：并发、超时、评分权重、搜索关键词、GitHub Token、网址检测器、改密。
6. **种子池**：增删配置/接口/直播种子，支持一次性导入外部地址。

详细操作见 [docs/USAGE.md](docs/USAGE.md)。

## 7. 参数说明

| 参数 | 默认 | 作用 |
| --- | --- | --- |
| `concurrency` | 40 | 点播接口探测并发（线程数），1–200 |
| `live_concurrency` | 16 | 直播清单校验并发 |
| `timeout` | 10 | 单请求超时秒数，3–60 |
| `max_configs` | 90 | 单次最多解析配置数 |
| `max_repos` | 14 | 单次最多抓取 GitHub 仓库数 |
| `max_files_per_repo` | 10 | 每仓库最多解析文件数 |
| `discovery` | 开 | GitHub 全网发现开关 |
| `search_check` | 开 | 是否追加关键词搜索验证 |
| `search_keywords` | 空 | 仓库搜索关键词，逗号/换行分隔，空=内置 6 条 |
| `code_search` | 开 | 代码搜索开关（无 Token 自动跳过） |
| `code_keywords` | 空 | 代码搜索语句，空=内置 5 条 |
| `max_code_files` | 40 | 代码搜索结果最多解析文件数 |
| `score_speed/library/search/https` | 45/30/20/5 | 评分权重，自动归一化 |
| `auto_scan` / `interval_hours` | 开 / 6 | 定时复检 |
| `export_limit` / `export_min_score` | 200 / 0 | 导出默认条数与最低评分 |
| `admin_password` | 自动生成 | 后台密码（存 SHA-256 加盐值，非明文） |
| `github_token` | 空 | PAT，提升 API 额度并支持私有仓库 |

### GitHub Token（公共 / 私有）

- 生成：GitHub → Settings → Developer settings → Personal access tokens。
- 权限：只读公开仓库勾 `public_repo`；需要私有仓库或代码搜索勾 `repo`。
- 填入「参数配置 → GitHub 访问令牌」后：API 额度 60 → 5000 次/小时，仓库树结果缓存 24 小时，**代码搜索才会启用**。
- **SSH 私钥不参与**：服务端扫描通过 HTTPS API 完成，SSH key 只适用于 git 客户端，放进来既无用也不安全。

## 8. 导出方式

三种，都在「导出订阅」页：

| 方式 | 说明 |
| --- | --- |
| 订阅地址 | `https://你的域名/sub/<token>.json`，填进 TVBox 后随巡检自动更新 |
| 单个文件下载 | 配置 JSON / TXT 列表 / CSV 表格 / 直播清单 / 直播 M3U，点按钮即存本地 |
| 整包 ZIP | 一次拿到全部格式 + 说明文件，适合备份或转存 |

文件名形如 `tvbox-sources-v1.3.7-20261204-2331.zip`，带版本号与时间，不会互相覆盖。
导出参数（条数 / 最低评分 / 是否标注评分）取页面上的输入框。

## 9. 伪装配置怎么识别

TVBox 生态里大量「纯网址」源并不是直白的 JSON。典型手法：

```
HTTP 响应头: Content-Type: image/png
正文:        PNG 图片数据 + IEND + `DhAHthsI2e**` + Base64(JSON)
```

图片能正常显示，配置藏在图片结束标记之后，所以按扩展名或 Content-Type 判断都会漏掉。

本工具的解码流程不绑定任何域名：

1. **定位容器结束位置** —— PNG 的 `IEND`、JPEG 的 `EOI`、GIF 的 trailer、ZIP 的 `EOCD`；
2. **扫 base64 候选串** —— 尾部优先，找不到再全文扫描，兼容 URL-safe 与缺 padding；
3. **结构校验** —— 解码结果必须是含 `sites` / `urls` / `lives` / `spider` 的 JSON 才算命中；
4. **变体兜底** —— 单字节 XOR（含按首字节自推断密钥）、整体 base64、混淆前缀。

实测 `http://www.英格里希嗷呜.top/tv`：`Content-Type` 声明 PNG，实际是 32×32 图 + 19.7 KB 隐藏数据，
解出 **86 个站点、6 个直播源**，`spider` 字段同样是伪装 PNG。这类源在扫描时会被正常解析，
在网址检测器里显示为「伪装配置 · PNG 图片尾部隐藏配置 · 前缀 DhAHthsI2e**」。

> 注意：这 86 个站点全部是 `type: 3` 的 spider 型（`api` 为 `csp_xxx`），必须依赖 jar 才能播放，
> 无法用 HTTP 直接验证，因此不会进入「可用接口」计数。工具仍会解析并记录它们的直播源。

## 10. 目录结构

```
tvbox-scanner/
├── main.py            # FastAPI 路由、登录鉴权、定时巡检、订阅与导出
├── scanner.py         # 采集 → 探测 → 评分主流程
├── discovery.py       # GitHub 仓库发现 + 代码搜索 + 文件解析
├── disguise.py        # 伪装配置解码（图片/压缩包尾部、base64、XOR）
├── smart.py           # 网址内容嗅探
├── auth.py            # 密码、会话与远程令牌
├── backup.py          # 数据库云端快照（S3 兼容，SigV4）
├── live.py            # 直播清单校验
├── exporter.py        # JSON / TXT / CSV / M3U / ZIP 导出
├── config.py          # 参数中心（默认值、校验、权重）
├── store.py           # SQLite 数据层
├── seeds.py           # 内置种子池
├── static/            # 前端（原生 JS，无需构建）
│   ├── public.html    # 公开页
│   ├── login.html     # 登录页
│   └── index.html     # 后台控制台
├── deploy/            # 免费托管套件
│   ├── install.sh     #   VPS 一键安装（systemd + 防火墙 + 可选隧道）
│   ├── render.yaml    #   Render 蓝图
│   └── huggingface/   #   HF Space 说明文件
├── docs/              # 架构 / 部署 / 使用 / 卸载 / 免费托管
├── data/tvbox.db      # 运行数据（备份此目录即可迁移）
├── data/admin_password.txt  # 首次生成的后台密码（明文，权限 600）
├── start.sh / stop.sh # 启停
├── revive.sh          # 一键恢复（休眠后必用）
├── tunnel.sh          # 公网隧道
├── keepalive.sh       # 守护进程
├── package.sh         # 打包
└── VERSION            # 版本号
```

## 11. API

公开接口（无需登录）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/public/overview` | 统计、状态、TOP 榜、订阅地址 |
| GET | `/api/public/sites` | 源列表分页 |
| GET | `/api/public/lives` | 直播清单分页 |
| GET | `/api/export?fmt=` | 导出（json / zip / txt / csv / m3u / lives） |
| GET | `/sub/{token}.json` | TVBox 订阅 |

需登录（Cookie `tvbox_sid` 或请求头 `X-Admin-Token`）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/login` `/api/logout` | `{"password":"..."}` |
| GET | `/api/me` | 当前登录状态 |
| POST | `/api/password` | `{"new_password":"..."}` |
| GET | `/api/overview` | 含配置摘要 |
| GET | `/api/sites` `/api/lives` | 分页查询 |
| POST | `/api/scan` | `{"mode":"full","urls":[]}` |
| POST | `/api/scan/stop` | 停止 |
| GET | `/api/scans` `/api/logs` | 巡检历史与日志 |
| GET/POST | `/api/config` | 读取 / 保存参数 |
| GET | `/api/preview` | 导出内容预览 |
| POST | `/api/inspect` | `{"url":"..."}` 网址嗅探 |
| GET/POST/DELETE | `/api/seeds` | 种子管理 |
| POST | `/api/settings` | `{"rotate_api_token":true}` 生成远程令牌 |
| WS | `/ws` | 进度与日志 |

命令行示例：

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/login \
  -H 'Content-Type: application/json' \
  -d "{\"password\":\"$(cat data/admin_password.txt)\"}" -c - | grep tvbox_sid | awk '{print $7}')
curl -s -H "X-Admin-Token: $TOKEN" localhost:8000/api/overview
```

## 12. 升级

```bash
cp -r data data.bak.$(date +%Y%m%d)     # 1. 备份数据
unzip -o tvbox-scanner-vX.Y.Z.zip -d .  # 2. 覆盖代码（不要删 data/）
pip3 install -r requirements.txt        # 3. 依赖有变化时执行
bash start.sh                           # 4. 重启
```

数据库结构变更由 `CREATE TABLE IF NOT EXISTS` 自动兼容，配置项缺失时回落到默认值。
升级不会覆盖 `data/`，密码、源库、种子、订阅 token 全部保留。

## 13. 卸载

```bash
cd tvbox-scanner
bash stop.sh 2>/dev/null || (kill $(cat .pid) 2>/dev/null; pkill -f "uvicorn main:app"; pkill -f "cloudflared tunnel"; pkill -f keepalive.sh)
cd .. && rm -rf tvbox-scanner
```

Docker：`docker rm -f tvbox-scanner && docker rmi tvbox-scanner:1.3.7`。
systemd：`systemctl disable --now tvbox-scanner && rm /etc/systemd/system/tvbox-scanner.service`。
详见 [docs/UNINSTALL.md](docs/UNINSTALL.md)。

## 14. 常见问题

**Q：公网地址打不开？**
免费隧道可能被网络环境拦截或随进程退出。改用 `bash tunnel.sh lhr`，或用自有域名 + Cloudflare Tunnel。

**Q：忘记后台密码？**
删除 `data/admin_password.txt` 并重启，会生成新密码；或在服务器上直接改 `data/tvbox.db` 的 `settings` 表里 `admin_password` 为空后重启。

**Q：代码搜索没生效？**
`/search/code` 强制要求认证，未配置 Token 时会被跳过并在日志提示。配置 Token 后需勾 `repo` 权限。

**Q：可用率偏低？**
部分采集站对海外 IP 返回 Cloudflare 403，会标记为「被拦截」而非「失效」，换网络环境可能可用。

**Q：直播「抽样可播 0%」还算可用吗？**
清单本身可解析即计入可用，抽样只取 2 条流做连通性参考，不代表全部频道可播。

**Q：伪装配置解出来全是 spider 型，为什么没进可用列表？**
`type: 3` 的站点 `api` 是 `csp_xxx`，播放依赖 jar，无法用 HTTP 接口验证。工具会记录其直播源，但不会把它算作可用点播接口。
