#!/bin/sh
# 容器入口：
#   - 以 root 启动时：修正 /data 属主（群晖绑定挂载的目录常是 root/管理员所有），再降权为 app 用户运行
#   - 已用 --user 指定非 root 时：直接运行，不做属主修正
set -eu

DATA_DIR="${DATA_DIR:-/data}"
PORT="${PORT:-8080}"

if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR"
    # 可用 PUID/PGID 对齐群晖上的用户，方便在 File Station 里直接查看或备份 data 目录
    PUID="${PUID:-1000}"
    PGID="${PGID:-1000}"
    case "$PUID$PGID" in *[!0-9]*) echo "PUID/PGID 必须是数字" >&2; exit 1 ;; esac
    if ! chown -R "$PUID:$PGID" "$DATA_DIR" 2>/dev/null; then
        echo "警告: 无法修改 $DATA_DIR 的属主，若后续报权限错误请手动 chown $PUID:$PGID" >&2
    fi
    # 数据目录里有登录 Cookie 和密码哈希，不对其他用户开放
    chmod 700 "$DATA_DIR" 2>/dev/null || true
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups \
        uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --no-access-log
fi

exec uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --no-access-log
