# 架构说明 · v1.3.7

## 1. 数据流

```
种子配置 / 用户地址
        │
        ▼
   [采集 collect]  ── 解析 sites / urls（多仓 $$$ 语法）+ lives ──▶ 候选接口 + 直播清单
        │              伪装文件先经 disguise 解码（图片尾部 base64 / XOR）
        │
        ▼
 [GitHub 发现 discover] ── 仓库搜索 → 文件树 → json/py/js/txt/m3u ──▶ 候选接口 + 直播清单
        │                   代码搜索 /search/code 按内容命中（需 Token）
        │
        ▼
   [归一化 normalize] ── 按 host+path 去重，https/http 合并，写入 SQLite
        │
        ▼
   [探测 probe] ── 并发请求 ?ac=videolist&pg=1 → 失败换 ac=detail → 失败换协议
        │              ├─ 200 + 片单 > 0  → alive
        │              ├─ 200 + 空片单    → empty
        │              ├─ 401/403/429    → blocked
        │              └─ 超时/5xx/非JSON → dead / invalid
        ▼
   [搜索验证] ── ?ac=detail&wd=庆余年 → 判断 searchable
        │
        ▼
   [评分排序] ── speed/library/search/https 加权 → score
        │
        ▼
   [直播校验] ── m3u/txt 解析 → 频道数 + 抽样 2 条流 → score
        │
        ▼
   导出 / 订阅 / WebSocket 推送
```

## 2. 模块职责

| 文件 | 职责 | 关键点 |
| --- | --- | --- |
| `main.py` | HTTP 路由、生命周期、定时任务 | 前后台分离；公开接口 `/api/public/*`；后台接口 `Depends(admin)` |
| `scanner.py` | 采集、探测、评分、状态机 | 单例 `ScanManager`，WebSocket 广播，支持中途停止 |
| `discovery.py` | GitHub 仓库发现 + 代码搜索 | 关键词可配；仓库树缓存 24h；`/search/code` 需 Token |
| `disguise.py` | 伪装配置解码 | 定位 PNG/JPEG/GIF/ZIP 结束标记 → 扫 base64 → 结构校验 → XOR 兜底 |
| `smart.py` | 网址嗅探 | 只看内容不看扩展名；伪装文件优先解码再判定 |
| `auth.py` | 登录与会话 | SHA-256 加盐、内存会话 7 天、Cookie / X-Admin-Token |
| `live.py` | 直播清单校验 | 兼容 `#EXTM3U` 与 `#genre#` 两种格式 |
| `config.py` | 参数中心 | 默认值 + 范围校验 + 权重归一化 |
| `store.py` | SQLite | WAL 模式，单连接 + 可重入锁 |
| `exporter.py` | 导出 | 名称去重、key 编号 `src001`；JSON/TXT/CSV/M3U/ZIP |

## 3. 数据表

| 表 | 说明 |
| --- | --- |
| `sites` | 点播接口：`api_key` 唯一，状态、延迟、片库量、评分、来源 |
| `lives` | 直播清单：频道数、分组、抽样可播率、评分 |
| `scans` | 巡检记录：模式、耗时、验证数、可用数 |
| `seeds` | 种子：`kind` = config / api / live |
| `repos` | GitHub 仓库缓存：抓取时间、文件数、新增线索数 |
| `settings` | 键值配置（JSON 序列化） |

## 4. 评分公式

```
speed   = clamp(100 - latency/25, 0, 100)          // 500ms→80, 2000ms→20
library = clamp(log10(total+1)/5 * 100, 0, 100)     // 10万→100, 1万→80
search  = 100 if 搜索命中 else 0
https   = 100 if https 可用 else 0

score = w1*speed + w2*library + w3*search + w4*https   // 权重归一化
```

默认 `45/30/20/5`，可在「参数配置」调整。

## 5. 并发与限流

- `asyncio.Semaphore(concurrency)` 控制探测并发，默认 40，可调至 200。
- `httpx.Limits` 连接池随并发放大（`concurrency*2`）。
- 每个接口最多 4 次尝试（2 组参数 × 2 种协议）；连接类错误直接短路，避免无效等待。
- GitHub：搜索接口 10 次/分钟，仓库树 60 次/小时（未认证）；Token 后 5000 次/小时；结果缓存 24h。

## 6. 状态语义

| 状态 | 含义 | 处理建议 |
| --- | --- | --- |
| `alive` | 可访问且有片单 | 纳入导出 |
| `empty` | 可访问但片单为空 | 观察，可能临时维护 |
| `blocked` | 401/403/429 或被 Cloudflare 挑战 | 换网络可能可用，不导出 |
| `dead` | 超时 / 连接失败 / 5xx | 不导出 |
| `invalid` | 返回非 JSON/XML | 不导出 |

## 7. 安全

- **鉴权分层**：`/` 与 `/api/public/*`、`/api/export`、`/sub/*` 公开只读；其余 `/api/*` 需登录，
  未登录返回 401。Cookie 为 `HttpOnly` + `SameSite=Lax`，HTTPS 下自动加 `Secure`。
- **密码**：只存 `sha256$<salt>$<hash>`，不落明文；明文仅在首次生成时写入 `data/admin_password.txt`（权限 600）。
  改密会清空全部会话。登录失败固定延时 0.6 秒，压制爆破。
- **会话**：内存字典，7 天过期，服务重启即失效（不落盘，避免数据库泄露后会话可复用）。
- GitHub Token 以明文存于本地 SQLite，接口返回时脱敏（仅显示首尾 4 位）。
- 探测关闭 TLS 校验（`verify=False`），因为大量采集站证书过期；不要在承载敏感数据的机器上复用该客户端。
- 公开页不暴露配置细节与 Token，只给统计与源列表；订阅 token 随机 11 位，不可枚举。
