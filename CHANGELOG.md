# 更新日志

## v1.3.7 — 2026-12-05

### 修复
- **坏快照会导致启动崩溃**：`restore_if_needed` 现在校验对象头必须为
  `SQLite format 3\0`，不是有效库就跳过恢复、空库启动，而不是写进去让
  `store.py` 抛 `DatabaseError: file is not a database`。
- 本地库文件存在但不是有效 SQLite 时，视为损坏并用快照覆盖（自愈）。

## v1.3.6 — 2026-12-05

### 新增
- **扫描结束立即上传快照**（`scanner.py`）：不再干等定时器，扫完就推，避免免费实例
  在下一拍之前被回收。
- **退出前兜底上传**（`main.py` lifespan）：收到 SIGTERM 时再传一次，20 秒超时即放弃。
- `docs/PERSISTENCE.md` 新增「Render 免费档的真实行为」实测表：15 分钟休眠、
  冷启动 13 秒、750 小时额度、外联流量限制；并标注 B2 必须改
  **Lifecycle → Keep only the last version**，否则历史版本会一直累积。

### 说明
- 定时检查仍是 300 秒，且只在库文件 mtime 变化时上传，空闲时零流量。

## v1.3.5 — 2026-12-05

### 新增
- **云端快照备份**（`backup.py`）：每 `BACKUP_INTERVAL` 秒把 SQLite 做一致性快照
  （`sqlite3.backup`，WAL 安全）→ gzip → PUT 到 S3 兼容存储；启动时本地库为空则自动拉回。
  兼容 Backblaze B2 / Cloudflare R2 / Supabase Storage / MinIO，自带 SigV4 签名，不引入 boto3。
- 接口：`GET /api/backup` 查状态、`POST /api/backup/run` 立即备份；
  后台「巡检策略」卡片新增状态行与「立即备份」按钮。
- `docs/PERSISTENCE.md`：停机丢数据的成因与三条解法（快照 / 加盘 / 兜底），含 B2 逐步配置。

### 说明
- 备份在线程中执行，失败只记 `last_error`，不影响扫描与接口。

## v1.3.4 — 2026-12-05

### 变更
- **Hugging Face 免费档已不能跑 Docker Space**（实测 `402 Payment Required`，仅静态 Space 免费）。
  `docs/FREE-HOSTING.md` 补充说明，并给出「静态 Space 当公开 Git 仓库 + Render 拉取构建」的变通路子。
- 新增根目录 `render.yaml`（Blueprint 用）与 `deploy/render/deploy.py`（用 Render API Key 全自动建服务）。

## v1.3.3 — 2026-12-05

### 新增
- **Hugging Face 一键部署**：`python3 deploy/huggingface/deploy.py`（配 `HF_TOKEN`）自动建
  Space、注入 `ADMIN_PASSWORD`、剔除本地数据、写根 README、上传并轮询构建，最后打印
  前台/后台地址与密码。支持 `--repo` / `--password` / `--no-wait` / `--dry-run`。
- **`ADMIN_PASSWORD` 环境变量**：云托管时直接指定初始密码，不必去翻构建日志。

### 变更
- `Dockerfile` 改为 UID 1000 非 root 用户运行，满足 Hugging Face Spaces 的硬性要求；
  本地 Docker 实测镜像可启动、`data/` 可写、密码注入生效。

## v1.3.2 — 2026-12-05

### 新增
- **远程控制令牌**：后台「设置 → 远程令牌 → 生成」拿到 `tvb_...`，任何设备带
  `X-Admin-Token` 头即可调用全部后台接口，不用 Cookie、不会 7 天过期。
  只存 sha256 哈希，明文仅生成时显示一次，重置即令旧令牌失效。方便接 iOS 快捷指令、
  青龙面板、n8n、Uptime Kuma 保活。
- **`deploy/` 免费托管套件**：`install.sh` 在 Ubuntu/Debian 上一条命令装完
  （venv + systemd + 防火墙 + 自检，`--tunnel` 追加 Cloudflare 隧道）；
  `render.yaml` 供 Render 蓝图一键部署；`huggingface/` 为 HF Space 说明文件。
- **`docs/FREE-HOSTING.md`**：五种免费方案的额度、休眠、地址稳定性对比与逐步操作，
  含域名 + HTTPS 与常见坑。
- **`DATA_DIR` 环境变量**：SQLite 与密码文件可落到指定目录，配合 Render/HF 的持久盘。

### 修复
- `docs/DEPLOY.md` 补充数据目录与免费托管入口说明。

## v1.3.1 — 2026-12-05

### 新增
- **`revive.sh` 一键恢复**：沙箱/容器休眠后所有进程会被清掉，跑一条命令即可恢复服务、双隧道、守护，
  并直接打印当前可用地址与订阅链接。
- 隧道启动后增加**探活等待**：Cloudflare 新域名 DNS 与边缘节点生效需 10–40 秒，
  之前会误报「地址不可用」，现在会等到真正 200 才返回。

### 修复
- `keepalive.sh` 增加公网探活（不只检查进程是否存在），连续失败 3 次重建隧道；
  同时托管 Cloudflare 与 Pinggy 两条通道。
- `tunnel.sh status` 可查看主备地址与连通状态。

## v1.3.0 — 2026-12-04

### 新增
- **伪装配置解码**：TVBox 生态常见的「图片 / 压缩包尾部藏 base64」配置现在可直接识别解析。
  实测 `http://www.英格里希嗷呜.top/tv` 返回 PNG，IEND 之后接 `DhAHthsI2e**` + Base64(JSON)，
  解出 86 个站点、6 个直播源。解码器不绑定域名，按「容器结束位置 + base64 候选扫描 + 结构校验」工作，
  同时支持纯 base64、单字节 XOR、混淆前缀等变体。
- **GitHub 代码搜索**：走 `/search/code`，按文件内容命中 `api.php/provide/vod`、`"sites" "spider"`
  等特征，比仓库搜索更精准；未配置 Token 时自动跳过并提示。
- **搜索关键词可配**：仓库搜索关键词、代码搜索语句、代码文件上限均可自定义。
- **前后台分离 + 登录**：`/` 公开只读页（订阅、源库、下载），`/admin` 后台控制台需密码登录。
  密码 SHA-256 加盐存储，首次启动自动生成并写入 `data/admin_password.txt`；支持界面改密。
- **文件直下**：导出新增整包 ZIP 与直播 M3U，全部格式带 `Content-Disposition` 附件名
  （含版本号与时间戳），点一下即存到本地。
- **配置内直播源**：解析配置 `lives` 字段，纳入本轮直播校验。

### 优化
- 后台接口全部要求登录，未登录返回 401 并自动跳转登录页。
- 导出支持 `download=0` 内联预览，`min_score` 默认取配置项。
- 伪装配置识别在扫描日志中单独提示载体类型与混淆前缀。
- 修复 `/api/config` 被预览接口重复注册导致路由覆盖的问题（预览改为 `/api/preview`）。

## v1.2.0 — 2026-12-04

### 新增
- **参数配置中心**：并发线程、超时、采集范围、评分权重、巡检周期、导出数量全部可在界面调整并持久化。
- **线程选择**：扫描雷达头部可快速切换并发（8/16/32/40/64/96）。
- **GitHub Token 配置**：支持 PAT，额度 60 → 5000 次/小时，可读取私有仓库；接口返回脱敏。
- **网址检测器**：按内容嗅探识别配置 / 多仓 / CMS 接口 / 直播清单 / 网页 / 图片，支持一键加入种子池。
- **直播种子类型**：种子池支持 config / api / live 三类，自动识别扩展名。
- **备用隧道**：`tunnel.sh lhr`（localhost.run）+ `keepalive.sh` 守护。

### 优化
- 评分公式改为权重可调，默认 45/30/20/5。
- 服务重启后恢复上次巡检状态，不再显示空白雷达。
- 源名称清洗：去除 `[]`、emoji、`•` 等装饰符号；纯域名来源显示为可读短名。
- 扫描时自动把库内历史源纳入复检，避免状态过期。
- 直播清单状态改为「可解析即有效」，抽样可播率单独展示。

### 修复
- 多仓地址 `host$$$flag$$$1$$$path` 解析错误导致大量子配置 404。
- 导出页右侧栏被长文本挤出视口。
- TOP10 榜单片库信息换行错位。
- 关闭 GitHub 发现后设置无法恢复的问题。
- **WebSocket 半开连接阻塞扫描任务**：广播加 1.2 秒超时，异常连接自动剔除。
- 配置内嵌的 `$$$` 链接未被解析的问题。

## v1.0.0 — 2026-12-04

- 首个版本：配置采集、可用性验证、评分排序、导出订阅、直播清单校验、WebSocket 实时进度。
