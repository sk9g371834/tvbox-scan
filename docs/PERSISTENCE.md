# 数据持久化：停机不丢源

## 问题出在哪

Render / Unikraft 这类平台的**容器磁盘是临时的**：进程一重启（部署、休眠唤醒、平台迁移），
`data/tvbox.db` 就回到初始状态。扫描结果、种子、参数、密码哈希全在里面，所以"每次停机就清空"。

这不是 bug，是免费档的设计。要解决只有三条路：

| 思路 | 成本 | 效果 |
| --- | --- | --- |
| **A. 云端快照**（本版内置） | 0 元，需一个对象存储账号 | 重启自动拉回，数据几乎不丢 |
| **B. 换有盘的托管** | 0–7 美元/月 | 根治，但要迁移 |
| **C. 手动导出 / 重扫** | 0 元 | 每次丢，90 秒能重建 |

---

## A. 云端快照（推荐，已内置）

原理：把 SQLite 做一致性快照（`sqlite3.backup`，WAL 下也安全），gzip 后 PUT 到 S3 兼容
对象存储；启动时发现本地库不存在，就自动 GET 回来。上传有三个时机：

| 时机 | 说明 |
| --- | --- |
| **扫描结束立刻** | 不等定时器，扫完就传，避免实例在下一拍之前被回收 |
| **定时检查** | 默认每 300 秒看一次库文件 mtime，**变了才传**，空闲时零流量 |
| **进程退出前** | 收到 SIGTERM 时最后再传一次，超时 20 秒即放弃 |

### A1. 准备一个免费对象存储

**Backblaze B2（推荐：10 GB 免费，不用信用卡）**

1. 注册 https://www.backblaze.com/cloud-storage
2. **Buckets → Create a Bucket**：名字 `tvbox-backup`，Private，
   区域选 **美国西部**（`us-west-004`，加州萨克拉门托，到新加坡的 Render 机房路径最短）
3. 记下桶的 **Endpoint**，形如 `s3.us-west-004.backblazeb2.com`
4. **Application Keys → Add a New Application Key**：只勾这个桶，权限 Read and Write
5. 记下 `keyID` 和 `applicationKey`（只显示一次）
6. ⚠️ **必做**：桶的 **Lifecycle Settings** 改成
   **Keep only the last version of the file**。B2 默认保留每个文件的全部历史版本，
   而快照用的是固定对象名，不改这一项的话每传一次就多存一份，体积会一直涨。

**Supabase Storage（已有 Supabase 项目就用这个，1 GB 免费）**

- Endpoint：`https://<项目ref>.supabase.co/storage/v1/s3`
- Region：项目所在区域（如 `ap-southeast-1`）
- Key：Storage → S3 access keys 里生成

**Cloudflare R2（10 GB 免费，但开通需要绑卡）**

- Endpoint：`https://<accountid>.r2.cloudflarestorage.com`
- Region：`auto`

### A2. 在 Render 加环境变量

控制台 → 你的服务 → **Environment** → Add Environment Variable：

| Key | 值 |
| --- | --- |
| `BACKUP_S3_ENDPOINT` | `https://s3.us-west-004.backblazeb2.com` |
| `BACKUP_S3_BUCKET` | `tvbox-backup` |
| `BACKUP_S3_KEY_ID` | 你的 keyID |
| `BACKUP_S3_SECRET` | 你的 applicationKey |
| `BACKUP_S3_REGION` | `us-west-004`（B2）/ `auto`（R2）/ 项目区域（Supabase） |
| `BACKUP_INTERVAL` | `300`（可选，秒；**必须小于 900**，见下方说明） |

保存后 Render 会自动重启一次 —— **注意：这次重启会清空当前数据**，
所以顺序是：先加变量 → 重启 → 重新扫一次（约 90 秒）→ 之后自动上传。

**为什么是 300 秒，不是更久**

免费实例在**最后一次请求之后 15 分钟**休眠，休眠即丢盘。如果定时器间隔 ≥ 900 秒，
一次扫描的改动可能永远等不到上传就被回收。300 秒留了三次机会，加上「扫完立刻传」，
实际丢失窗口接近 0。反过来说，**调长是危险的，调短没有收益**：上传只在库文件变化时发生，
空闲时一次都不传，单次约 20 KB。

### A3. 验证

后台 →「导出订阅」→「巡检策略」卡片：

- 显示 `已启用 · 12:03 · 22 KB` 表示正常
- 点「立即备份」可以手动推一次
- 想看真的能恢复：Render 控制台点 **Restart**，再看源库数量是否还在

### A4. 手动 API

```bash
curl -H "X-Admin-Token: tvb_xxx" https://你的域名/api/backup
curl -X POST -H "X-Admin-Token: tvb_xxx" https://你的域名/api/backup/run
```

---

## A5. Render 免费档的真实行为（实测）

| 项 | 官方/实测值 |
| --- | --- |
| 休眠触发 | **15 分钟**无任何入站流量（HTTP / WebSocket 都算） |
| 冷启动 | 官方说「约 1 分钟」，本项目实测 **13 秒**（新加坡节点，uvicorn 直接起） |
| 实例额度 | **750 小时/月**，休眠期间不扣；一个服务全天在线约 730 小时，刚好够 |
| 磁盘 | 临时盘，休眠 / 重启 / 重新部署都会清空，免费档不能挂盘 |
| 外联流量 | 平台会限制「异常高的出站流量」，其中明确点名了「与外部对象存储传输数据」——所以别把间隔设成几十秒 |

---

## B. 换一个有磁盘的托管

| 方案 | 磁盘 | 价格 | 适合 |
| --- | --- | --- | --- |
| Render Starter + Disk | 1 GB 起 | $7/月 | 不想改代码，只想加块盘 |
| Unikraft Hobby | 8 GB 卷 | 免费 | 能接受本地 Docker 构建 |
| Oracle Cloud 永久免费 | 50 GB+ | 免费（需信用卡验证） | 想彻底当 VPS 用 |

Render 加盘的配置：

```yaml
services:
  - type: web
    name: tvbox-scanner
    runtime: docker
    plan: starter
    disk:
      name: data
      mountPath: /var/data
      sizeGB: 1
    envVars:
      - key: DATA_DIR
        value: /var/data
```

`DATA_DIR` 本版已支持，数据库和密码文件都会跟着走。

---

## C. 什么都不配的兜底

1. 后台「导出订阅」→ 下载 **整包 ZIP** 或 **配置 JSON**（含全部源与评分）
2. 重启后重新点「开始扫描」，全量约 90 秒，能恢复大部分可用源
3. 自定义种子会丢，建议把常用地址记在 `data/seeds` 或文档里

---

## 常见问题

**Q：备份文件多大？**
现在 81 个源约 22 KB（gzip 后）。就算上万源也就几 MB，B2 免费 10 GB 够用几十年。

**Q：会不会把密码传上去？**
会。SQLite 里存的是 `admin_password` 的 **sha256 加盐哈希**，不是明文；`api_token` 同理。
桶设为 Private，只有你的密钥能读。

**Q：休眠期间会备份吗？**
不会，进程都停了。但休眠不销毁磁盘，唤醒后数据还在；备份是防"重启"，不是防"休眠"。

**Q：上传失败会影响服务吗？**
不会。备份在线程里跑，失败只记 `last_error`，接口和扫描都不受影响。
