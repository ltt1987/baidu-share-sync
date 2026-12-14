#!/bin/sh
# 容器入口：
#   - 以 root 启动时：修正 /data 属主（群晖绑定挂载的目录常是 root/管理员所有），再降权为 PUID:PGID（默认 1000:1000）运行
#   - 已用 --user 指定非 root 时：直接运行，不做属主修正
set -eu

DATA_DIR="${DATA_DIR:-/data}"
PORT="${PORT:-8080}"

if [ "$(id -u)" = "0" ]; then
    # setpriv 缺失时明确报错，而不是悄悄以 root 运行
    command -v setpriv >/dev/null || { echo "错误: 镜像里没有 setpriv，无法降权运行" >&2; exit 1; }
    mkdir -p "$DATA_DIR"
    # 可用 PUID/PGID 对齐群晖上的用户，方便在 File Station 里直接查看或备份 data 目录
    PUID="${PUID:-1000}"
    PGID="${PGID:-1000}"
    case "$PUID$PGID" in *[!0-9]*) echo "PUID/PGID 必须是数字" >&2; exit 1 ;; esac
    if chown -R "$PUID:$PGID" "$DATA_DIR" 2>/dev/null; then
        # 数据目录里有登录 Cookie 和密码哈希，不对其他用户开放。
        # 只在属主已改成运行用户时才收紧权限，否则降权后的进程会进不去自己的数据目录。
        chmod 700 "$DATA_DIR" 2>/dev/null || true
    else
        echo "警告: 无法修改 $DATA_DIR 的属主，保持原有权限。若后续报权限错误，请在宿主机执行 chown -R $PUID:$PGID <data 目录>" >&2
    fi
    # 降权前确认运行用户确实能写数据目录，否则立刻给出明确提示，而不是让容器反复重启
    if ! setpriv --reuid="$PUID" --regid="$PGID" --clear-groups sh -c 'test -w "$1"' _ "$DATA_DIR" 2>/dev/null; then
        echo "错误: 用户 $PUID:$PGID 对 $DATA_DIR 没有写权限。" >&2
        echo "      请在 compose 里把 PUID/PGID 设为 data 目录属主的 uid/gid（SSH 执行 ls -ldn data 查看），或在宿主机 chown。" >&2
        exit 1
    fi
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups \
        python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --no-access-log
fi

exec python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --no-access-log
