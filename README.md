# 去追踪链接 Telegram Bot

把带追踪参数的链接（尤其是短链接）发给 bot，它会**展开短链 → 去掉追踪参数 → 返回干净的长链接**。

```
输入：https://b23.tv/AbCdEf
输出：https://www.bilibili.com/video/av2/?p=2
```

## 功能

- **展开短链**：b23.tv、v.douyin.com、xhslink.com、m.tb.cn、3.cn、t.cn、t.co、bit.ly、amzn.to、vm.tiktok.com、reddit `/s/` 分享链接等（完整列表见 `rules.py` 的 `SHORTENER_HOSTS`）。支持 3xx 跳转，也支持淘宝那种 HTML/JS 跳转。
- **去除参数**：通用的 `utm_*`、`fbclid`、`gclid`、`spm` 等，加上各站点专属规则（B 站、YouTube、X、抖音、TikTok、小红书、小黑盒、微博、知乎、公众号、网易云、淘宝、京东、拼多多、Amazon、Spotify、Reddit、LinkedIn…）。
- **规范化**：Amazon 简化为 `/dp/ASIN`，抖音 `iesdouyin.com/share/video/ID` 转为 `douyin.com/video/ID`，小黑盒 App 分享的 `api.xiaoheihe.cn/…/web/share?link_id=ID` 转为 `www.xiaoheihe.cn/app/bbs/link/ID`。
- **ClearURLs 兜底**：`rules.py` 没覆盖的站点，自动用 [ClearURLs 规则库](https://github.com/ClearURLs/Rules)（约 200 个站点）清理。
- **哔哩哔哩增强**：识别消息里的裸 av/BV/cv 号（如 `看这个BV1xx411c7mD`）并转成链接；解析 b23 短链跳到的 `d.bilibili.com`“下载 App”页，取出真实视频；BV 号链接统一转成 av 号链接（如 `/video/BV1Nt4y1D7pW` → `/video/av626524324`），并去掉多余的 `p=1`（默认就是第 1 P，其他分 P 保留）。
- **跳转页解包**：`google.com/url?q=`、`link.zhihu.com?target=`、`l.facebook.com` 等直接取出目标地址。
- **三种用法**：私聊直接发链接 / 群里 `/clean`（可回复消息）/ 任意聊天框 inline `@你的bot 链接`。

## 部署（Docker Compose）

镜像发布在 GHCR：`ghcr.io/shadowsside/anti-tracking-bot`，同时有 amd64 和 arm64 两种架构。

| 标签 | 内容 |
| --- | --- |
| `latest` | 最新的正式版（默认） |
| `vX.Y.Z` | 某个固定版本，比如 `v0.1.0` |
| `dev` | `DEV` 分支的最新代码，合并到 `main` 之前在服务器上试新功能用 |

镜像是公开的，不用登录 GHCR 就能拉取。

在服务器上建一个目录，下载 `compose.yaml`，再把 [.env.example](.env.example) 下载成 `.env`：

```bash
mkdir -p ~/anti-tracking-bot && cd ~/anti-tracking-bot
```

```bash
curl -fsSLO https://raw.githubusercontent.com/ShadowsSide/anti-tracking-bot/main/compose.yaml
```

```bash
curl -fsSL -o .env https://raw.githubusercontent.com/ShadowsSide/anti-tracking-bot/main/.env.example && chmod 600 .env
```

把 `.env` 里的 `BOT_TOKEN` 换成 @BotFather 给的 token，然后启动：

```bash
docker compose pull && docker compose up -d
```

```bash
docker compose logs -f bot
```

- 要固定版本，在 `.env` 里写 `ANTI_TRACKING_BOT_IMAGE=ghcr.io/shadowsside/anti-tracking-bot:v0.1.0`；想试 `DEV` 上的新功能就写 `:dev`。
- 不想用发布的镜像，也可以在仓库目录里用源码构建：`docker compose up -d --build`。
- ClearURLs 规则缓存放在命名卷 `clearurls-cache`，重建容器不会丢。
- 容器以非 root 用户运行，根文件系统只读，去掉了所有 Linux capabilities；bot 只发出站请求，不需要映射端口。
- 镜像带健康检查：bot 每 30 秒更新一次心跳文件，超过 120 秒没更新时 `docker compose ps` 显示 `unhealthy`。Docker 只标记状态，不会自动重启。
- token 被撤销或重置后，bot 会在约 30 秒内以非 0 状态退出并在日志里写明原因，容器随之反复重启，换好 token 就恢复。
- 日志按 10 MB × 3 个文件轮转。

### 升级

```bash
docker compose pull && docker compose up -d
```

固定了版本的，先把 `.env` 里的 `ANTI_TRACKING_BOT_IMAGE` 改成新版本号再执行。要回滚，就改回旧版本号再执行一次。停止用 `docker compose down`（加 `--volumes` 会同时删掉规则缓存）。

### 本地直接运行（不用 Docker）

需要 Python 3.14+。macOS 自带的 `python3` 是 3.9，请用 `brew install python@3.14` 安装后用 `python3.14` 建虚拟环境。

```bash
python3.14 -m venv .venv
```

```bash
.venv/bin/pip install --require-hashes -r requirements.txt
```

```bash
cp .env.example .env   # 然后填入 BOT_TOKEN
```

```bash
.venv/bin/python -m anti_tracking_bot
```

### BotFather 设置

1. `/newbot` 创建 bot，拿到 token。
2. 想用 inline 模式：`/setinline` 开启。
3. 想在群里自动清理：`/setprivacy` → Disable，并在 `.env` 设置 `GROUP_AUTO_CLEAN=true`（只在删掉了追踪参数或展开了短链时才回复；单纯把 BV 号转成 av 号不回复）。

## 配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `BOT_TOKEN` | — | 必填 |
| `RESOLVE_ALL` | `false` | `true` 时对所有链接都跟随重定向，而不只是已知短链域名。会先清理参数再请求；需要登录的页面可能变成登录页的地址 |
| `GROUP_AUTO_CLEAN` | `false` | 群组中自动清理 |
| `CLEARURLS` | `true` | 用 ClearURLs 规则兜底 |
| `CLEARURLS_URL` | GitHub 上的 `data.min.json` | 规则下载地址 |
| `CLEARURLS_CACHE` | `.cache/clearurls.json` | 本地缓存路径；Docker 镜像里是 `/home/bot/.cache/clearurls.json`（命名卷），容器根文件系统只读，不要改 |
| `TELEGRAM_API_URL` | `https://api.telegram.org/bot` | 自建 Bot API 服务器的地址 |
| `ANTI_TRACKING_BOT_IMAGE` | `ghcr.io/shadowsside/anti-tracking-bot:latest` | Docker Compose 使用的镜像（只在 compose 里用） |
| `LOG_LEVEL` | `INFO` | 日志级别：`DEBUG`、`INFO`、`WARNING`、`ERROR` |

## 设计要点

- **只请求短链域名**：默认模式下，一旦跳转目标离开短链域名就停止，不会去请求最终站点（更快，也不会把访问记录送给目标网站）。
- **防 SSRF**：手动逐跳跟随重定向，每一跳都检查目标主机是否解析到内网/回环/保留地址。注意：校验与实际连接之间各自做一次 DNS 解析，理论上存在 DNS rebinding 窗口；默认只请求知名短链域名时风险很低，开启 `RESOLVE_ALL` 时请留意。
- **不改动保留参数的编码**：按原始片段过滤查询串，未删除的参数保持原样。
- **ClearURLs 规则只在运行时下载**：启动时先读本地缓存，再后台下载，之后每 24 小时刷新；下载失败继续用旧规则，10 分钟后再试。规则库是 LGPL-3.0，不提交进本仓库，也不打包进镜像；如果将来分发包含规则文件的镜像，需附上它的许可证。
- **自有规则优先**：只要 `rules.py` 里有规则匹配该站点，就不再套用 ClearURLs，避免两套规则互相打架。
- **日志不记录 token 和用户链接**：每行日志（含异常堆栈）输出前都把 token 替换成 `<BOT_TOKEN>`，`LOG_LEVEL=DEBUG` 时也一样；httpx 的 INFO 日志调到 WARNING，python-telegram-bot 和 httpcore 不输出 DEBUG 日志（里面有整条消息和跳转地址）。
- **不留 Cookie**：所有用户共用一个 HTTP 客户端，但不保存任何 Cookie，短链网站无法用它把不同用户的访问关联起来。
- **慢链接不拖住 bot**：展开短链有总时限（消息 15 秒、inline 8 秒，包括 DNS 解析和所有跳转），并且同时处理多条更新（总共 32 条，每个用户 3 条），一个人连发慢链接只排自己的队。
- **编辑消息不重复回复**：只处理新消息，编辑过的消息不再回复一次。

## 添加新站点

只需编辑 [anti_tracking_bot/rules.py](anti_tracking_bot/rules.py)：

```python
SiteRule(("example.com",), remove=_set("track_id")),                 # 额外删除某些参数
SiteRule(("example.com",), path=re.compile(r"^/item/"), keep=_set("id")),  # 白名单：只保留 id
```

新增短链域名加到 `SHORTENER_HOSTS`。然后在 `tests/test_cleaner.py` 里补一条用例。

## 开发

日常开发在 `DEV` 分支上提交；`main` 只通过 `DEV → main` 的 PR 更新。

```bash
.venv/bin/pip install --require-hashes -r requirements-dev.txt
```

推送前在本机跑和 CI 相同的检查：

```bash
.venv/bin/pytest -q && .venv/bin/ruff check .
```

### 提交前检查（prek）

用 [prek](https://github.com/j178/prek) 在 `git commit` 时自动跑几秒内能完成的检查（配置在 [.pre-commit-config.yaml](.pre-commit-config.yaml)，与 pre-commit 格式相同）：行尾空白和文件末尾换行、YAML/TOML 语法、ruff、compileall、锁文件是否和 `*.in` 同步（只在改了 `requirements*` 时跑，需要联网）、改了 `.github/` 时跑 zizmor 和 actionlint。pytest 不在里面，推送前手动跑。

prek 和 zizmor 已在 `requirements-dev.txt` 里，装好开发依赖后在仓库里安装一次 hook：

```bash
.venv/bin/prek install
```

actionlint 没放进锁文件（PyPI 上的包要在安装时另外下载二进制），本机用 Homebrew 装；没装时这一项会跳过，CI 里照样检查：

```bash
brew install actionlint shellcheck
```

手动对所有文件跑一遍：

```bash
.venv/bin/prek run --all-files
```

### CI 与发布

CI（[.github/workflows/ci.yml](.github/workflows/ci.yml)）在 GitHub 托管的 runner 上运行（x64 用 `ubuntu-latest`，arm64 用 `ubuntu-24.04-arm`）：

- **什么时候跑**：推送 `DEV`、推送 `v*` 标签、提到 `main` 或 `DEV` 的 PR。只改 Markdown 的不跑；`DEV → main` 的 PR 跳过（推送 `DEV` 时已经对同一个提交跑过）；推送 `main` 不跑。
- **测试**：锁文件是否最新、ruff、pytest。
- **workflow 检查**（[.github/workflows/workflow-lint.yml](.github/workflows/workflow-lint.yml)）：只在改了 `.github/`、`.pre-commit-config.yaml` 或开发依赖时运行。[zizmor](https://docs.zizmor.sh/) 查安全问题（配置 [.github/zizmor.yml](.github/zizmor.yml)，接受 `@v7` 这样的版本标签），actionlint 查语法和 `run:` 脚本。
- **权限**：workflow 顶层 `permissions: {}`，每个任务写明自己需要的权限；所有 checkout 都不保留 git 凭据（`persist-credentials: false`），没有任务需要用 git 推送。
- **冒烟测试**：两种架构分别在原生机器上构建镜像，用 [ci/mock_bot_api.py](ci/mock_bot_api.py) 模拟 Telegram，把 bot 真正启动起来，发一条带追踪参数的链接看它回复的清理结果，再检查启动日志里的版本号、架构和 Python 版本、非 root、健康检查、`docker compose stop` 正常退出、token 不出现在日志里。
- **发布**：测试和冒烟测试都通过后才发布到 GHCR。推送 `DEV` → `:dev`；推送 `vX.Y.Z` 标签 → `:vX.Y.Z`，正式版（不带 `-`）同时更新 `:latest`，预发布（如 `v0.2.0-rc1`）不动 `latest`。
- **Docker Hub（可选）**：在仓库 Settings → Secrets and variables → Actions 里添加变量 `DOCKERHUB_USERNAME` 和密钥 `DOCKERHUB_TOKEN` 后，同样的标签也会推送到 `docker.io/<用户名>/anti-tracking-bot`。没设置时不推送。
- **旧镜像不清理**：公开镜像在 GHCR 上的存储和流量免费，旧版本留着不删。不要在网页上手动删没有标签的版本：多架构镜像的各架构子版本也没有标签，会被误删。

**Action 版本**：workflow 里的 Action 一律用 `@v7` 这样的版本标签，由 Dependabot 每月合成一个 PR 更新。

**发版**：`DEV → main` 的 PR 合并后，在 `main` 的合并提交上打签名标签并推送。版本号就是 git 标签，不另设 VERSION 文件：

```bash
git fetch origin && git tag -s v0.1.0 -m v0.1.0 origin/main
```

```bash
git push origin v0.1.0
```

### 依赖与锁文件

| 文件 | 内容 | 是否手改 |
| --- | --- | --- |
| `requirements.in` | 运行依赖的版本范围 | 手改 |
| `requirements-dev.in` | 运行依赖 + 开发工具（pytest、ruff、pip-tools、zizmor、prek），版本受 `requirements.txt` 约束 | 手改 |
| `requirements.txt` / `requirements-dev.txt` | pip-compile 生成的锁文件，固定版本并带哈希 | 不要手改 |

Docker 镜像和 CI 都按锁文件安装（`--require-hashes`），每次构建装到的依赖完全一致。

Dependabot 的 PR 都开到 DEV：pip 依赖和基础镜像每周一检查，Action 每月检查；新版本发布 7 天后才提 PR（`cooldown`），避开发布后很快被撤回的恶意版本。没有开启 Dependabot 安全更新（它只能开到 `main`），安全修复也会晚 7 天进来；看到漏洞告警且情况紧急时手动升级。

改了 `*.in` 之后重新生成锁文件（CI 会检查锁文件是否和 `*.in` 一致）：

```bash
.venv/bin/pip-compile -q --generate-hashes --strip-extras --allow-unsafe -o requirements.txt requirements.in
```

```bash
.venv/bin/pip-compile -q --generate-hashes --strip-extras --allow-unsafe -o requirements-dev.txt requirements-dev.in
```

想主动把所有依赖升到范围内的最新版，在上面两条命令里加 `--upgrade`。

## 致谢

哔哩哔哩相关的 BV→av 算法和部分规则参考自 [tg-antibv-bot](https://github.com/outloudvi/tg-antibv-bot)（MIT），详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 许可证

[MIT](LICENSE)。第三方代码的许可证见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
