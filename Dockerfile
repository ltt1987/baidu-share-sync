# syntax=docker/dockerfile:1
# 百度网盘分享同步。纯 Python，依赖均有 amd64/arm64 预编译包。
#
# 构建过程不会运行目标架构的任何程序，所以在 Apple 芯片 Mac 上给 x86 群晖构建也不需要 QEMU 模拟：
#   - 依赖在【构建机本机架构】的 builder 里用 pip --platform 下载目标架构的预编译包
#   - 运行镜像里只做 COPY，没有 RUN
#
# 构建：  docker buildx build --platform linux/amd64 -t baidu-share-sync:latest --load .
# 运行：  docker run -d -p 8080:8080 -v $PWD/data:/data -e ADMIN_PASSWORD=改成你的密码 baidu-share-sync:latest

ARG PYTHON_VERSION=3.12

# ---------- 阶段 1：在构建机本机架构上，为目标架构准备依赖 ----------
FROM --platform=$BUILDPLATFORM python:${PYTHON_VERSION}-slim AS builder
ARG TARGETARCH
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY requirements.txt .
# --target 把包直接装进目录；--platform 指定目标架构；--only-binary 保证不会触发编译（也不会运行目标架构程序）。
# 纯 Python 包（platform=any）也能被选中。注意 --target 生成的 bin/ 脚本 shebang 指向构建机路径，容器里不用它，
# 入口统一用 python -m uvicorn。
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) PLATFORM="manylinux2014_x86_64 --platform manylinux_2_17_x86_64 --platform manylinux_2_28_x86_64" ;; \
      arm64) PLATFORM="manylinux2014_aarch64 --platform manylinux_2_17_aarch64 --platform manylinux_2_28_aarch64" ;; \
      *) echo "不支持的架构: ${TARGETARCH}（仅支持 amd64 / arm64）" >&2; exit 1 ;; \
    esac; \
    pip install --only-binary=:all: \
        --platform ${PLATFORM} \
        --python-version 3.12 --implementation cp --abi cp312 \
        --target /install -r requirements.txt

# ---------- 阶段 2：运行镜像（只有 COPY，没有 RUN）----------
FROM python:${PYTHON_VERSION}-slim

LABEL org.opencontainers.image.title="baidu-share-sync" \
      org.opencontainers.image.description="把百度网盘分享链接定时同步到自己的网盘"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/opt/deps \
    DATA_DIR=/data \
    PORT=8080 \
    TZ=Asia/Shanghai \
    LOG_LEVEL=INFO

# 依赖放独立目录，用 PYTHONPATH 引入；用 python -m uvicorn 启动，不依赖 bin/ 里的脚本
# --chmod 显式指定权限：COPY 默认原样保留构建机上的文件权限，
# 在 umask 077 的环境（如 root 下 clone / 解压）里文件是 600，降权后的进程会读不了（Permission denied）。
# 目录 755、文件 644（X 表示只给目录和已有执行位的文件加执行权限）。
COPY --from=builder --chmod=u=rwX,go=rX /install /opt/deps

WORKDIR /srv
COPY --chmod=u=rwX,go=rX app ./app
COPY --chmod=0755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# 数据（登录 Cookie、订阅、运行记录、日志）都在这里，务必挂载出来。
# 目录不预先创建：入口脚本启动时会创建并调整属主，并降权为 PUID:PGID（默认 1000:1000）运行。
VOLUME ["/data"]
EXPOSE 8080

# 健康检查读取 PORT，改端口后不会误报。/healthz 不需要认证。
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os,sys,urllib.request as u; sys.exit(0 if u.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8080'), timeout=3).status == 200 else 1)"]

STOPSIGNAL SIGTERM
ENTRYPOINT ["docker-entrypoint.sh"]
