# 部署到 Hugging Face Spaces

两条路，任选一条。

## 方式 A：一条命令（推荐）

前提：已注册 HF 账号，并建好 **Write** 令牌（https://huggingface.co/settings/tokens → New token → Write）。

```bash
cd tvbox-scanner
export HF_TOKEN=hf_xxxxxxxxxxxxxxxx
python3 deploy/huggingface/deploy.py
```

脚本会自动完成：

1. 校验令牌、读出用户名
2. 创建 Docker 类型的 Space（CPU basic 免费档）
3. 把 `ADMIN_PASSWORD` 写成 Space Secret（后台初始密码，不用翻日志）
4. 剔除本地数据库、日志、虚拟环境，写入 Space 需要的根 `README.md`，整包上传
5. 轮询构建状态，完成后打印前台 / 后台地址与密码

可选参数：

```bash
python3 deploy/huggingface/deploy.py --repo 你的用户名/tvbox      # 换个仓库名
python3 deploy/huggingface/deploy.py --password MyPw123456        # 指定后台密码
python3 deploy/huggingface/deploy.py --no-wait                    # 推完就走
python3 deploy/huggingface/deploy.py --dry-run                    # 只生成 build-space/，不联网
```

`--dry-run` 生成的目录可以直接本地验证镜像：

```bash
docker build -t tvbox-hf build-space
docker run -d -p 8000:8000 -e ADMIN_PASSWORD=Test12345 tvbox-hf
```

## 方式 B：手动推 git

1. 在 https://huggingface.co/new-space 新建 Space：SDK 选 **Docker** → **Blank**，
   硬件 **CPU basic（免费）**，可见性 **Public**（免费档不支持 Private）。
2. 把仓库推到该 Space，并让根目录的 `README.md` 带上 YAML 头（`sdk: docker`、`app_port: 8000`）。
   本目录的 `README.md` 就是这份卡片的模板，`deploy.py` 会自动生成。
3. 等 Building 变 Running，访问 `https://<用户名>-<空间名>.hf.space/admin`。
   初始密码：Space 设置里加 Secret `ADMIN_PASSWORD`，或在 Logs 里搜 `已生成后台密码`。

## 免费档的边界

| 项 | 说明 |
| --- | --- |
| 休眠 | 48 小时无访问后休眠，首次访问冷启动 30–60 秒 |
| 磁盘 | 临时的，容器重启后 `data/` 清空（扫描结果会丢） |
| 可见性 | 免费档只能公开；前台 `/` 任何人可看，后台有密码 |
| 出站 | 机房在境外，抓境外采集站成功率反而更高 |
| 资源 | 2 vCPU / 16 GB，跑全量扫描足够 |

想长期留存数据：Space 设置里开 Persistent Storage（付费），并把 `DATA_DIR` 指到挂载点。
