# 百度网盘分享同步

把别人分享的百度网盘链接，**定时自动同步到你自己的网盘**。
分享者更新了文件，你的网盘里也会自动跟着更新，不用再手动点“保存到网盘”。

适合的场景：订阅某个会持续更新的资料包、数据集、课程资源。可以跑在群晖 / NAS / 家里的电脑 / 服务器上。

---

## 先看这里：默认密码是什么？

> **没有固定的默认密码。** 登录页**只需要输入密码，没有用户名**。
>
> | 你怎么启动的 | 初始密码是什么 |
> |---|---|
> | 设置了环境变量 `ADMIN_PASSWORD`（推荐） | 就是你设置的那个值 |
> | **没有**设置 `ADMIN_PASSWORD` | 程序启动时**随机生成**一个，打印在日志里，**每次重启都会变** |
>
> **登录后请马上修改密码**：右上角「全局配置」→「修改管理密码」。
> 改过之后，环境变量里的密码就不再生效，以你在界面里设置的为准，重启也不会变。
>
> 在日志里找随机密码：搜索 `本次随机密码`，例如
> `未设置 ADMIN_PASSWORD，本次随机密码: cRORmyrHMhD7`。
>
> 连续输错 5 次密码，会被锁定 10 分钟。忘记密码怎么办，见文末「[常见问题](#常见问题)」。

---

## 它能做什么

**同步规则很简单，只有三条：**

| 情况 | 怎么处理 |
|---|---|
| 你的网盘里**没有**这个文件 | **新增**：转存过来 |
| 分享里的文件**变了**（大小不同，或内容更新） | **覆盖**：用新的替换旧的 |
| 你的网盘里**已有**且没变化的文件 | **不处理**，原样保留 |

它**不会删除**你网盘里的任何文件。就算分享者删掉了某个文件，你网盘里的那份也会保留。

**可靠性：** 每个文件转存完，程序都会重新读一遍你的网盘，确认文件真的在、大小也对，才算成功。
没落盘的会明确标记为「失败」，不会假装成功。覆盖时先转存到临时目录，校验没问题再替换旧文件，
中途失败不会丢你原来的文件。

**功能一览：**

- **扫码登录**：用百度网盘 App 扫一下就行，不用输入账号密码，也不用手动抓 Cookie
- **多个订阅**：每个订阅填「分享链接 + 提取码 + 转存到网盘哪个目录」
- **定时执行**：两种方式
  - 每天固定整点（勾选 0～23 点，可多选，例如 02:00 和 14:00）
  - 每隔 N 分钟（自己输入数字，最小 5 分钟）
  - 也可以只手动点「立即同步」
- **试运行**：先看看「将新增几个、覆盖几个」，不会改动你的网盘，放心试
- **运行历史**：每次同步的结果、每个文件的处理明细、失败原因
- **日志**：页面右上角直接看，令牌和提取码会自动打码
- **消息推送**（PushPlus 推送加）：同步有变化、出错、登录失效时推送到你的微信
- **登录保活**：每 6 小时检查一次百度登录是否有效，失效了会提醒你重新扫码

> **只支持个人版分享链接**（形如 `https://pan.baidu.com/s/1xxxxxx`）。企业版链接暂不支持。

---

## 三种部署方式

| 方式 | 适合谁 | 难度 |
|---|---|---|
| [方式一：让 AI 帮你部署](#方式一让-ai-帮你部署) | 不太懂命令行，手边有 Claude / ChatGPT / Cursor 这类 AI | ★ |
| [方式二：Python 直接运行](#方式二python-直接运行) | 电脑或服务器上有 Python，想最快跑起来 | ★★ |
| [方式三：Docker 部署](#方式三docker-部署) | 群晖 / NAS / 服务器，想长期稳定运行 | ★★ |

**长期运行首选 Docker。** 想先试试看，用方式二最快。

---

## 方式一：让 AI 帮你部署

如果你用的是能执行命令的 AI 工具（Claude Code、Cursor、Codex 等，**能操作你电脑终端的那种**），
把下面整段话复制给它，把方括号里的内容换成你自己的情况，它会一步步帮你装好。

> 如果你用的是只能聊天、不能执行命令的 AI（网页版 ChatGPT 等），也可以用——
> 只是它会把命令列给你，需要你自己复制到终端里执行，并把结果贴回去给它看。

### 复制这段提示词

```text
请帮我部署开源项目「百度网盘分享同步」（baidu-share-sync）。

【项目是什么】
一个 Python + FastAPI 的小程序，把百度网盘分享链接定时同步到我自己的网盘。
项目目录里有 README.md、Dockerfile、docker-compose.yml、requirements.txt、app/ 目录。
先阅读项目根目录的 README.md 了解详情。

【我的情况】
- 我想部署在：[选一个：这台电脑 / 群晖 NAS / 一台 Linux 服务器]
- 部署方式：[选一个：Python 直接运行 / Docker]
- 项目文件在：[填写项目所在路径，比如 ~/baidu-share-sync]
- 我希望用的端口：[默认 8080，没特别要求就写 8080]
- 我对命令行：[选一个：完全不懂 / 会一点 / 熟悉]

【请你按这个顺序做，每一步做完告诉我结果】
1. 检查环境：Python 版本需要 3.11 以上（推荐 3.12）；如果选 Docker，检查 docker 是否可用。缺什么先告诉我，不要擅自装系统级软件。
2. 如果是 Python 方式：在项目目录创建虚拟环境（python3 -m venv .venv），用 requirements.txt 安装依赖。
3. 帮我生成一个强随机密码作为 ADMIN_PASSWORD（至少 12 位，字母数字混合），并把它明确告诉我、让我记下来。
   这个密码是网页登录用的，登录页没有用户名，只需要密码。
4. 启动服务，必须监听 0.0.0.0（这样局域网里的其他设备才能访问）：
   - Python 方式：ADMIN_PASSWORD=密码 .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 端口
   - Docker 方式：按 README 的「方式三」构建镜像并用 docker compose 启动，把 compose 里的 ADMIN_PASSWORD 改成上面的密码。
5. 验证：访问 http://127.0.0.1:端口/healthz 应返回 {"ok":true}；然后告诉我在浏览器里应该打开的完整地址（把本机局域网 IP 查出来）。
6. 帮我设置开机自启 / 崩溃自动重启（Python 方式用 systemd 或 launchd；Docker 方式已有 restart: unless-stopped）。

【注意事项】
- 不要把端口暴露到公网，也不要帮我配置公网访问或端口转发。
- 不要修改项目源码，除非部署确实需要并先征得我同意。
- 遇到报错先把完整报错贴给我，并说明原因和你打算怎么处理，不要反复盲目重试。
- 任何会删除文件、覆盖已有数据、安装系统软件的操作，先问我。
- 部署完成后，把「访问地址、登录密码、数据保存位置、如何停止和重启」整理成一份清单给我。

【部署完成后我自己要做的事（请提醒我）】
1. 浏览器打开访问地址，输入密码登录；
2. 右上角「全局配置」里修改密码、填写 PushPlus token（可选）；
3. 右上角「扫码登录」，用百度网盘 App 扫码；
4. 新建订阅，先点「试运行」确认没问题，再点「立即同步」。
```

### AI 部署完之后，你需要做什么

AI 只能帮你把程序跑起来，**百度登录必须你自己扫码**（它没法替你扫）。按 [第一次使用](#第一次使用) 操作即可。

---

## 方式二：Python 直接运行

### 准备

- 一台能联网的电脑或服务器（Windows / macOS / Linux 都行）
- **Python 3.11 或更高**（推荐 3.12；已在 3.11 和 3.13 上测试通过）。在终端输入 `python3 --version` 查看

### 步骤

**1. 下载项目，进入目录**

```bash
git clone https://github.com/ltt1987/baidu-share-sync.git
cd baidu-share-sync
```

> 没有 git 的话，在项目的 GitHub 页面点 **Code → Download ZIP**，解压后进入目录即可。

**2. 创建虚拟环境并安装依赖**（只需要做一次）

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

> Windows 用户把 `.venv/bin/` 换成 `.venv\Scripts\`，例如 `.venv\Scripts\pip install -r requirements.txt`。

**3. 启动**

```bash
ADMIN_PASSWORD=换成你的密码 .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8080
```

> Windows（PowerShell）：
> ```powershell
> $env:ADMIN_PASSWORD="换成你的密码"
> .venv\Scripts\uvicorn app.main:app --host 0.0.0.0 --port 8080
> ```

看到 `Uvicorn running on http://0.0.0.0:8080` 就成功了。

**4. 打开浏览器**

访问 `http://localhost:8080`（在别的设备上访问，把 `localhost` 换成这台机器的局域网 IP）。
输入你刚才设置的 `ADMIN_PASSWORD` 登录。

> **忘了加 `ADMIN_PASSWORD` 怎么办？** 不用重装。看启动日志里的 `本次随机密码`，用它登录，然后马上在界面里改掉。
> 注意：不设置的话，**每次重启程序密码都会变**，所以要么设置环境变量，要么登录后马上在界面里改密码。

### 数据存在哪

默认在你启动命令所在目录下的 `data/` 文件夹（登录 Cookie、订阅、运行记录、日志都在里面）。
想换位置：加环境变量 `DATA_DIR=/你想要的/路径`。**请备份这个目录。**

> 所以请**固定在同一个目录**下启动，否则下次会"找不到"之前的数据。

### 让它在后台一直跑

直接在终端里运行的话，关掉终端程序就停了。想长期运行：

**Linux（systemd）** —— 新建 `/etc/systemd/system/baidu-share-sync.service`：

```ini
[Unit]
Description=Baidu Share Sync
After=network-online.target

[Service]
WorkingDirectory=/你的路径/baidu-share-sync
Environment=ADMIN_PASSWORD=换成你的密码
Environment=DATA_DIR=/你的路径/baidu-share-sync/data
ExecStart=/你的路径/baidu-share-sync/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8080
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now baidu-share-sync
```

**macOS / Windows**：个人电脑长期开机运行的话，推荐直接用下面的 Docker 方式；
或者先用 `nohup ... &`（macOS）/ 计划任务（Windows）临时顶一下。

### 升级

停止程序 → 用新版本覆盖 `app/` 目录和 `requirements.txt` → 重新执行第 2 步安装依赖 → 重新启动。`data/` 里的数据不受影响。

---

## 方式三：Docker 部署

最省心的方式：不用管 Python 环境，崩溃会自动重启，升级方便。

> **说明：** 本项目没有发布到公共镜像仓库，需要你**自己用项目里的 Dockerfile 构建镜像**。下面分「有 Docker 的电脑上构建」和「直接在服务器/NAS 上构建」两种情况。

### 准备

- 安装 Docker（电脑上装 [Docker Desktop](https://www.docker.com/products/docker-desktop/) 或 OrbStack；Linux 服务器装 docker + docker compose）
- 群晖：在「套件中心」安装 **Container Manager**（旧版 DSM 叫 Docker）

### 3.1 通用方式：Linux 服务器 / 本机

在项目目录下：

**① 修改密码。** 打开 `docker-compose.yml`，把这一行改成你自己的密码：

```yaml
ADMIN_PASSWORD: "请改成你自己的密码"
```

**② 构建并启动：**

```bash
docker compose up -d --build
```

**③ 打开浏览器：** `http://服务器IP:8080`，输入上面设置的密码。

**常用命令：**

```bash
docker compose logs -f          # 看实时日志
docker compose restart          # 重启
docker compose down             # 停止并删除容器（数据不会丢，在 ./data 里）
docker compose up -d --build    # 升级：更新代码后重新构建并启动
```

### 3.2 群晖 NAS（推荐的方式）

群晖本身不适合编译镜像，推荐「**在自己电脑上构建，导出后导入群晖**」。

**① 先确认群晖的 CPU 架构。** 在群晖上开启 SSH（控制面板 → 终端机和 SNMP），登录后输入：

```bash
uname -m
```

- 显示 `x86_64` → 用 `amd64`（大多数 Intel / AMD 芯片的型号）
- 显示 `aarch64` → 用 `arm64`（部分入门级 ARM 芯片型号）

**② 在你的电脑上构建镜像并导出**（电脑需装好 Docker）：

```bash
bash scripts/build-image.sh amd64      # 如果群晖是 ARM，换成 arm64
```

> 用 `bash` 开头调用，是为了避开“下载 ZIP 解压后脚本没有执行权限”的问题（报 `Permission denied`）。
> 用 `git clone` 下来的可以直接 `./scripts/build-image.sh amd64`。

完成后会生成 `dist/baidu-share-sync-amd64.tar.gz`。

> **在 Apple 芯片（M1/M2/M3/M4）的 Mac 上给 x86 群晖构建也没问题**，不需要开启任何模拟。
> 构建过程不会运行目标架构的程序，依赖是直接下载对应架构的预编译包。

**Windows 用户**（没有 bash）：不用脚本，直接在项目目录执行下面两条命令，效果一样：

```powershell
docker buildx build --platform linux/amd64 -t baidu-share-sync:latest --load .
docker save baidu-share-sync:latest -o baidu-share-sync-amd64.tar
```

> 群晖是 ARM 的话，把 `linux/amd64` 换成 `linux/arm64`。导出的 `.tar` 不压缩也能直接导入群晖。

**③ 导入群晖：** Container Manager → 映像 → 新增 → 从文件添加 → 选择刚才的 `.tar.gz`。

**④ 准备目录：** 在群晖「共享文件夹」里新建 `docker/baidu-share-sync/`，
把项目里的 `docker-compose.yml` 放进去，再在同级新建一个空的 `data` 文件夹。

**⑤ 改文件：** 编辑 `docker-compose.yml`：
- 把 `ADMIN_PASSWORD` 改成你自己的密码；
- 删掉 `build: .` 这一行（群晖上不用构建，直接用刚导入的镜像 `baidu-share-sync:latest`）。

**⑥ 创建项目：** Container Manager → 项目 → 新增 → 路径选 `docker/baidu-share-sync` → 按提示下一步直到完成。

**⑦ 打开浏览器：** `http://群晖IP:8080`。

### Docker 里的几个注意点

- **数据都在 `./data`**（登录 Cookie、订阅、运行记录、日志）。**一定要保留这个挂载，并纳入备份**，否则删容器就丢数据。
- **默认密码规则同上**：`docker-compose.yml` 里的 `ADMIN_PASSWORD` 就是初始密码。
  如果你删掉这一行不设置，每次容器重启密码都会变（要去容器日志里找）——所以请务必设置。
- **文件权限：** 容器里程序以普通用户运行，启动时会自动整理 `data/` 的权限，一般不用管。
  如果你想让 `data/` 属于群晖上的某个用户（方便在 File Station 里直接查看），在 compose 里加上 `PUID` 和 `PGID`
  （SSH 里执行 `id 你的用户名` 可以查到这两个数字）。
- **时区：** 默认 `Asia/Shanghai`，定时任务按这个时区的整点执行。在别的时区请改 `TZ`。
- **只在内网使用，不要把 8080 端口映射到公网。** 如果确实需要外网访问，请通过 VPN（如 WireGuard、群晖自带 VPN Server）。

---

## 第一次使用

不管哪种部署方式，启动后都这样操作：

**1. 登录管理页面。** 浏览器打开 `http://IP:8080`，输入密码（见文章开头「默认密码」）。

**2. 修改密码、配置推送**（右上角「全局配置」）
   - 修改管理密码
   - 填 PushPlus token（可选，见下文「消息推送」）

**3. 扫码登录百度。** 点右上角「扫码登录」，用**百度网盘 App** 扫二维码，在手机上点确认。
   右上角显示你的百度昵称，就成功了。

**4. 新建订阅。** 点「新建订阅」，填：

| 字段 | 填什么 |
|---|---|
| 名称 | 随便起，自己能认出来就行 |
| 分享链接 | 如 `https://pan.baidu.com/s/1AbCdEfG`；链接里带 `?pwd=xxxx` 的话，提取码可以不用再填 |
| 提取码 | 链接里没带就在这里填 |
| 转存到网盘路径 | 文件放到你网盘的哪个目录，如 `/我的资源/某某资料`。**不能填根目录 `/`** |
| 执行方式 | 每天固定整点 / 每隔 N 分钟 / 仅手动 |

**5. 先「试运行」。** 它只会告诉你「将要新增几个、覆盖几个、跳过几个」，**不会动你的网盘**。
   在「历史 → 明细」里能看到具体是哪些文件。

**6. 确认没问题，点「立即同步」。** 之后就交给定时任务了。

> 第一次同步一个大分享可能要几分钟（受百度限速影响），耐心等，可以在「日志」里看进度。

---

## 消息推送（可选，推荐）

用 [PushPlus 推送加](https://www.pushplus.plus) 把消息推到你的微信。

**怎么配：**

1. 微信关注「pushplus 推送加」公众号，获取你的 **token**
2. 管理页面：右上角「全局配置」→ 填入 token → 保存 → 点「发送测试消息」，微信收到就说明配置成功

> 注意：PushPlus 要求账号**完成实名认证**才能发送消息，否则会提示「账户未进行实名认证」。

**会通知你什么**（三类都可以单独开关）：

| 场景 | 通知内容示例 |
|---|---|
| 同步后**有文件变化** | `某某资料同步任务，新增：0、更新：1、跳过：23` |
| 执行**出错** | 错误原因 + 运行 ID（拿去日志里搜，就能找到详细过程） |
| 百度**登录失效** | 提醒你重新扫码，否则定时同步会停摆 |

没有文件变化时**不会**推送，不会天天打扰你。

想推送到企业微信 / 钉钉 / 飞书机器人？在「发送渠道」选 `webhook`，并填入你在 PushPlus 网站上建好的渠道编码，
详见 [官方文档](https://www.pushplus.plus/doc/extend/webhook.html)。

---

## 登录会过期吗？

百度扫码登录得到的凭证**没有固定有效期**，通常能用很久，但**不能保证永远有效**。
修改百度密码、在别处退出登录、百度风控，都可能让它提前失效。

程序每 6 小时会检查一次，一旦失效：
- 页面顶部出现黄色提示条
- 如果配置了推送，会推送「请重新登录」（同一次失效只推一次）

你重新扫一次码就恢复，**订阅和历史记录都不受影响**。

> 强烈建议配置推送。否则登录失效后，定时同步会一直失败，而你可能很久都不知道。

---

## 常见问题

**群晖上容器一直重启**
先看日志：`sudo docker logs --tail 40 baidu-share-sync`，按下面对照：

| 日志里看到 | 原因和处理 |
|---|---|
| `Permission denied: '/srv/app/__init__.py'` | 旧版镜像的问题（构建时文件权限被原样带进镜像）。更新到最新代码，重新构建并导入 |
| `用户 xxx:xxx 对 /data 没有写权限` | `data` 目录的属主和容器运行用户不一致。SSH 执行 `ls -ldn data` 看属主的数字 uid/gid，在 compose 里把 `PUID`/`PGID` 设成这两个数 |
| `无法修改 /data 的属主` | 警告而已，不影响启动；如果随后有权限报错，按上一条处理 |
| `exec format error` | 镜像架构和群晖不一致，见下一条 |

**SSH 里执行 `docker-compose` 报 `Permission denied`（堆栈里有 `unixconn.py`）**
这是群晖限制：普通账号不能访问 Docker。命令前加 `sudo`，或者直接用 Container Manager 的“项目”图形界面创建。

**Docker 构建报 `exec format error`**
旧版 Dockerfile 的问题：在 Apple 芯片 Mac 上给 x86 群晖构建时，会试图运行另一种架构的程序而失败。
新版已经修复，更新到最新代码（`git pull`，或重新下载 ZIP）后重新构建即可，不需要装任何模拟器。


**忘记管理密码了怎么办？**
停止程序 / 容器，执行下面的命令清除已保存的密码（在 `data/` 目录所在位置运行），然后用启动时设置的 `ADMIN_PASSWORD` 登录，再到界面里改：

```bash
python3 -c "import sqlite3; c=sqlite3.connect('data/app.db'); c.execute(\"DELETE FROM kv WHERE k IN ('admin_password_hash','sessions')\"); c.commit(); print('已清除')"
```

> 群晖 / 容器环境通常没有 `sqlite3` 命令，所以上面用 Python 自带的。数据库路径按你实际的 `data/` 位置调整。

**提示「提取码错误」**
确认链接里 `pwd=` 后面或「提取码」框里是正确的 4 位码，注意大小写。

**提示「登录已失效」或 `errno=-6`**
右上角点「扫码登录」重新授权一次。

**提示「触发百度风控」（`errno=132`）**
同步太频繁了。把间隔拉长（建议至少 1 小时），并在百度网盘网页/App 里先正常操作一下完成安全验证，再重试。

**提示「网盘空间不足」**
清理网盘空间后重新同步，程序会接着补上没完成的部分。

**「失败」的文件下次会重试吗？**
会。失败的文件不会被记为"已同步"，下次同步会重新处理。

**覆盖是怎么保证不丢文件的？**
先把新文件转存到网盘的临时目录 `/.share-sync-tmp/`，确认大小一致，再用它替换旧文件，最后清理临时目录。
中途失败时，你原来的文件保持原样。如果网盘里偶尔看到 `/.share-sync-tmp` 目录，是上次被中断的残留，可以手动删除。

**分享里的文件变了，但程序判断「跳过」？**
程序用「文件大小」判断是否变化；分享端没有提供内容指纹时，大小完全相同的两个不同版本无法区分。
这种情况极少见（比如只改了几个字节），如果遇到，可以手动删掉网盘里那个文件，再同步一次。

**可以同时订阅多个分享吗？**
可以。多个订阅会**排队依次执行**，不会同时请求百度，避免触发风控。

**换了机器 / 重装后，怎么迁移？**
把旧的 `data/` 目录整个拷到新位置即可，订阅和历史都在里面。
**百度登录状态建议重新扫码**，旧的 Cookie 在新环境上不一定还能用。

**怎么看详细日志？**
页面右上角「日志」按钮。想看更详细的请求过程，把环境变量 `LOG_LEVEL` 设为 `DEBUG` 后重启。
完整日志文件在 `data/logs/app.log`（自动滚动，最多保留约 30MB）。日志里的令牌和提取码会自动打码。

---

## 环境变量参考

都是**可选**的，不设置就用默认值。

| 变量 | 默认值 | 说明 |
|---|---|---|
| `ADMIN_PASSWORD` | 随机生成并打印到日志 | 初始登录密码。在界面里改过之后以界面设置为准 |
| `PORT` | `8080` | 监听端口（Docker 方式） |
| `DATA_DIR` | `./data`（Docker 里是 `/data`） | 数据目录 |
| `TZ` | `Asia/Shanghai` | 时区，定时任务和日志都按它 |
| `LOG_LEVEL` | `INFO` | 日志级别，排查问题时改成 `DEBUG` |
| `LOGIN_CHECK_HOURS` | `6` | 百度登录有效性检测间隔（小时） |
| `MIN_REQUEST_INTERVAL` | `0.7` | 访问百度的最小间隔（秒），调大更稳但更慢 |
| `TRANSFER_BATCH` | `100` | 单次转存的文件数（百度上限 500） |
| `MOVE_BATCH` | `50` | 单次覆盖的文件数 |
| `PUID` / `PGID` | `1000` / `1000` | 仅 Docker：容器内运行用户，用来对齐 NAS 上的用户 |

---

## 安全提醒

- **只在内网使用**，不要把端口直接暴露到公网。需要外网访问请走 VPN。
- `data/` 目录里存着你的**百度登录凭证**和管理密码哈希，等同于账号权限，**不要分享、不要上传到网上**。
- 登录页没有 HTTPS。在家庭内网使用问题不大；如果要跨网络访问，请放在 VPN 或带 HTTPS 的反向代理后面。
- 本项目是个人工具，通过百度网盘网页端的接口工作，**不是官方产品**。百度接口变动可能导致功能失效。
  请遵守百度网盘的使用条款，仅用于同步你有权获取的资源。

---

## 开发

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest                      # 运行测试
ADMIN_PASSWORD=pw .venv/bin/uvicorn app.main:app --reload --port 8080
```

- `scripts/probe.py`：对真实分享做**只读**检查，不改动网盘，用来排查接口问题
- `scripts/build-image.sh`：构建 Docker 镜像并导出为可导入群晖的压缩包（用法：`bash scripts/build-image.sh amd64`）

---

## 许可证

[MIT License](LICENSE)。可以自由使用、修改、分发，保留版权声明即可；软件按“现状”提供，不附带任何担保。
