# syntax=docker/dockerfile:1
# 百度网盘分享同步。纯 Python，依赖均有 amd64/arm64 预编译包，无需编译器。
#
# 构建：  docker buildx build --platform linux/amd64 -t baidu-share-sync:latest --load .
# 运行：  docker run -d -p 8080:8080 -v $PWD/data:/data -e ADMIN_PASSWORD=改成你的密码 baidu-share-sync:latest

ARG PYTHON_VERSION=3.12

# ---------- 阶段 1：安装依赖 ----------
FROM python:${PYTHON_VERSION}-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY requirements.txt .
# 装到独立前缀，最终镜像只拷贝这一个目录，不带 pip 缓存和构建残留
RUN pip install --only-binary=:all: --prefix=/install -r requirements.txt

# ---------- 阶段 2：运行镜像 ----------
FROM python:${PYTHON_VERSION}-slim

LABEL org.opencontainers.image.title="baidu-share-sync" \
      org.opencontainers.image.description="把百度网盘分享链接定时同步到自己的网盘"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DATA_DIR=/data \
    PORT=8080 \
    TZ=Asia/Shanghai \
    LOG_LEVEL=INFO

# setpriv（util-linux）用于入口脚本降权，slim 镜像已自带，构建时校验。
# 时区不写 /etc/localtime：应用与日志都通过 TZ 环境变量 + Python tzdata 包解析时区。
RUN command -v setpriv >/dev/null \
    && groupadd --system --gid 1000 app \
    && useradd --system --uid 1000 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data && chown app:app /data

COPY --from=builder /install /usr/local

WORKDIR /srv
COPY app ./app
COPY --chmod=0755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# 数据（登录 Cookie、订阅、运行记录、日志）都在这里，务必挂载出来
VOLUME ["/data"]
EXPOSE 8080

# 健康检查读取 PORT，改端口后不会误报。/healthz 不需要认证。
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os,sys,urllib.request as u; sys.exit(0 if u.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8080'), timeout=3).status == 200 else 1)"]

# exec 形式启动：uvicorn 作为 PID 1 直接接收 SIGTERM，docker stop 时能正常收尾
STOPSIGNAL SIGTERM
ENTRYPOINT ["docker-entrypoint.sh"]
