# 这台机器还能跑什么 · 部署清单

> 对象：Render 免费 Web Service（512 MB / 0.1 CPU / 15 分钟无访问休眠 / 无持久盘 / 仅 HTTP 入口）。
> 同类平台（Koyeb 免费档、Zeabur 试用、Fly.io 付费小机）约束接近，可对照参考。

## 0. 先看四条硬约束

能不能跑，不取决于软件本身，而取决于这四件事：

| 约束 | 数值 | 直接后果 |
| --- | --- | --- |
| 内存 | 512 MB（0.1 vCPU） | JVM 系（Jenkins、Elasticsearch）、转码、大模型全部出局 |
| 磁盘 | 临时，重启即清空 | 任何"状态"必须放外部（数据库 / 对象存储 / Git） |
| 休眠 | 15 分钟无 HTTP 请求即睡 | 常驻机器人、长任务、定时任务会被打断 |
| 端口 | 只有 80/443 的 HTTP(S) | 数据库、SSH、游戏服、VPN、MQTT 的 TCP 端口都开不了 |

记住一句话：**它是一台"无状态 HTTP 函数机"，不是一个 VPS。**

## 1. 监控与状态页

| 项目 | 内存 | 结论 | 备注 |
| --- | --- | --- | --- |
| Uptime Kuma | ~120 MB | ✅ 很合适 | 监控数据在 SQLite，重启会丢；可接外部 PG |
| Gatus | ~40 MB | ✅ 最轻 | 配置文件驱动，适合纯 HTTP 探活 |
| Statping-ng | ~80 MB | ✅ 可以 | 界面好看，维护一般 |
| Grafana + Prometheus | > 512 MB | ❌ | 内存不够，且需要持久盘 |
| Netdata | ~200 MB | ⚠️ 勉强 | 单机指标没意义（容器不是宿主机） |

## 2. 自动化与集成

| 项目 | 内存 | 结论 | 备注 |
| --- | --- | --- | --- |
| n8n | 300–450 MB | ⚠️ 勉强 | 能起，跑几个工作流就吃满；建议换 1 GB 档 |
| Node-RED | ~120 MB | ✅ 合适 | 流程数据在本地文件，重启丢；可挂外部存储 |
| Huginn | ~300 MB | ⚠️ | Ruby 内存偏大 |
| changedetection.io | ~150 MB | ✅ 合适 | 网页变更监控，数据需持久化 |
| RSSHub | ~120 MB | ✅ 合适 | 把任何网站变成 RSS，无状态，天生适合 |
| AutoBangumi / qBittorrent | — | ❌ | 需要长期运行 + 大磁盘 |
| 各类 webhook 中转 / 签名服务 | < 50 MB | ✅ | 最适合，几乎零成本 |

## 3. AI 与模型网关

| 项目 | 内存 | 结论 | 备注 |
| --- | --- | --- | --- |
| one-api / new-api | ~80 MB | ✅ 很合适 | 多模型 API 聚合、Key 管理、额度统计 |
| LiteLLM Proxy | ~150 MB | ✅ 合适 | 统一 OpenAI 协议，接 100+ 模型 |
| LobeChat / ChatGPT-Next-Web | ~100 MB | ✅ | 前端为主，会话存浏览器或外部 DB |
| Open WebUI | ~250 MB | ⚠️ | 能起，配外部 Ollama 才可用 |
| Ollama / vLLM / SD WebUI | 数 GB | ❌ | 无 GPU、内存不够 |
| Whisper（small）转写 | ~500 MB | ⚠️ | 短音频可以，长音频会超时 |
| 向量库（Qdrant/Weaviate） | ~200 MB+ | ⚠️ | 小规模可以，数据必须外置 |
| RAG 检索服务（FastAPI + 外部向量库） | ~150 MB | ✅ | 典型用法：自己写 200 行，外接 Supabase/pgvector |

## 4. 开发与代码

| 项目 | 内存 | 结论 | 备注 |
| --- | --- | --- | --- |
| Gitea（SQLite） | ~150 MB | ✅ 可以 | 仓库数据必须外置，否则重启全丢 |
| Gitea Actions Runner | ~200 MB | ⚠️ | 跑 CI 会瞬间打满 CPU |
| code-server（VS Code） | 300–500 MB | ⚠️ | 能开，装几个插件就 OOM |
| Theia / Eclipse Che | > 512 MB | ❌ | |
| Jenkins / Drone | > 512 MB | ❌ | |
| 各种 API Mock / JSON Server | < 50 MB | ✅ | |
| 短链服务（如 Shlink） | ~100 MB | ✅ | 需外部 MySQL/PG |
| 文档站（MkDocs / Docusaurus / VitePress） | 构建期 | ✅ 更适合用 Static Site | 免费且不占实例 |

## 5. 内容、阅读与笔记

| 项目 | 内存 | 结论 | 备注 |
| --- | --- | --- | --- |
| Memos | ~60 MB | ✅ 很合适 | 轻量笔记，数据在 SQLite，需外置 |
| Linkding / Hoarder | ~120 MB | ✅ 合适 | 书签 / 稍后读 |
| FreshRSS / Miniflux | ~80 MB | ✅ 合适 | RSS 阅读器，需外部 PG |
| Wallabag | ~150 MB | ✅ | 稍后读，需外部 DB |
| Wiki.js | ~250 MB | ⚠️ | 需外部 PG |
| Outline | ~400 MB | ⚠️ | 需 PG + Redis + S3，链条长 |
| WordPress | ~300 MB | ⚠️ | 需 MySQL，冷启动慢，不推荐 |
| Ghost | ~250 MB | ⚠️ | 需 MySQL |
| Hexo / Hugo / Astro | 构建期 | ✅ 用 Static Site | 免费、秒开、无休眠 |

## 6. 文件与协作

| 项目 | 内存 | 结论 | 备注 |
| --- | --- | --- | --- |
| Filebrowser | ~50 MB | ✅ | 但没盘可挂，只能接 S3 网关 |
| Alist | ~100 MB | ✅ | 聚合各种网盘，本身无状态，很合适 |
| Cloudreve | ~150 MB | ⚠️ | 需外部存储 |
| Nextcloud / Seafile | > 512 MB | ❌ | 太重，且强依赖持久盘 |
| Syncthing | ~100 MB | ❌ | 需要常驻 + 端口 |
| Excalidraw / draw.io / tldraw | 前端 | ✅ | 纯静态，用 Static Site 更好 |

## 7. 通信与机器人

| 项目 | 内存 | 结论 | 备注 |
| --- | --- | --- | --- |
| Telegram Bot（webhook 模式） | < 50 MB | ✅ 完美 | webhook 是 HTTP 入口，天生适配 |
| 企业微信 / 钉钉 / 飞书机器人回调 | < 50 MB | ✅ 完美 | 同上 |
| Discord Bot（gateway 长连接） | ~80 MB | ⚠️ | 长连接会被休眠掐断，需改 HTTP 交互 |
| Slack Bot（Events API） | < 50 MB | ✅ | |
| Matrix Synapse | > 512 MB | ❌ | |
| Mattermost / Rocket.Chat | > 512 MB | ❌ | |
| 邮件服务器（SMTP） | — | ❌ | 25 端口被封 |

## 8. 媒体

| 项目 | 内存 | 结论 | 备注 |
| --- | --- | --- | --- |
| Navidrome / Jellyfin / Emby | 200 MB+ | ❌ | 需要音乐库和大磁盘 |
| 播客转 RSS / 音频转码 | ~150 MB | ⚠️ | 短音频可以，长音频 CPU 超时 |
| yt-dlp 下载服务 | ~100 MB | ⚠️ | 会被平台风控，且文件没处存 |
| 图片压缩 / 格式转换 API | ~150 MB | ✅ | 单张处理，注意超时 |
| 图床（PicGo 服务端 / Lychee） | ~100 MB | ⚠️ | 需 S3，否则重启丢图 |

## 9. 数据库与中间件

| 项目 | 结论 | 备注 |
| --- | --- | --- |
| PostgreSQL / MySQL | ❌ 自建 | 免费档有托管 PG（约 30 天有效期），别自己跑 |
| Redis | ❌ 自建 | 用 Upstash 免费档（10 MB / 1 万次/天） |
| SQLite | ⚠️ | 能用，但每次部署清零 |
| MQTT（EMQX / Mosquitto） | ❌ | 需要 TCP 端口 |
| MinIO | ❌ | 需要持久盘 |
| Supabase / Neon / Turso / Upstash | ✅ | **这才是正确的数据库姿势**：外置 |

## 10. 网络与代理

| 项目 | 结论 | 备注 |
| --- | --- | --- |
| 订阅转换（subconverter） | ✅ 很合适 | 无状态、纯 HTTP，社区常用 |
| Clash / Sing-box 订阅生成器 | ✅ | 只生成配置，不跑流量 |
| 反代 / frp 服务端 | ❌ | 需要自定义端口 |
| WireGuard / Tailscale 出口节点 | ❌ | 需要 TUN 与 UDP |
| Cloudflare Tunnel 连接器 | ⚠️ | 能跑，但容器里没有"内网"可暴露，意义不大 |
| HTTP 正向代理 | ❌ | 平台不允许开放代理 |

## 11. 明确跑不动的（省得你试）

- 任何 **JVM 重应用**：Jenkins、Elasticsearch、Kafka、SonarQube
- 任何**需要 GPU** 的：Stable Diffusion、Ollama 大模型、视频转码
- 任何**需要常驻长连接**的：游戏服、Minecraft、SSH 跳板、VPN
- 任何**需要持久磁盘**的：Nextcloud、Immich、Photoprism、MinIO、GitLab
- 任何**需要自定义端口**的：MySQL、Redis、MQTT、SMTP、DNS

## 12. 想要"什么都能跑"，三条升级路

| 方案 | 代价 | 能解决什么 |
| --- | --- | --- |
| Render 加持久盘 + Starter（$7/月起） | 钱 | 磁盘、不休眠、Cron Job |
| Oracle Cloud 永久免费 ARM（4 核 24 G） | 信用卡验证 | 真 VPS：任意端口、持久盘、常驻进程 |
| 家里旧电脑 / 软路由 + Cloudflare Tunnel | 电费 | 无限存储，公网访问靠隧道 |

## 13. 三套现成组合

**A. 个人工具站（最省心）**
`RSSHub` + `Uptime Kuma` + `Memos` + 一个短链服务 → 全部 < 400 MB，数据放 Supabase。

**B. AI 中转站**
`one-api`（或 LiteLLM）+ `LobeChat` + 一个 RAG 检索服务 → 约 350 MB，向量库用外部。

**C. 自动化中枢**
`n8n` + `changedetection.io` + `Telegram Bot` → 约 500 MB，刚好卡线，建议 1 GB 档。

## 14. 通用部署套路

绝大多数项目都能用同一个模板落地：

```yaml
services:
  - type: web
    name: 你的服务
    runtime: docker
    plan: free
    region: singapore
    healthCheckPath: /
    envVars:
      - key: DATABASE_URL
        sync: false          # 在控制台填，别写进仓库
```

要点只有三条：

1. **监听 `0.0.0.0` 和平台给的 `PORT`**，不要写死 8000；
2. **数据外置**（PG / S3 / Redis 用托管免费档），容器当无状态；
3. **别做长任务**，超过 30 秒的活拆成"提交 + 轮询"两段。
