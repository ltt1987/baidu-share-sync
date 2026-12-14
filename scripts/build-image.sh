#!/usr/bin/env bash
# 构建镜像并导出为 tar.gz，供群晖 Container Manager 导入。
#   用法: bash scripts/build-image.sh [amd64|arm64] [标签]
#         （用 bash 开头调用，下载 ZIP 解压后没有执行权限也能跑）
#   群晖型号对应架构：Intel/AMD 芯片（如 DS220+、DS918+）→ amd64；Realtek/Marvell ARM 芯片（如 DS220j）→ arm64
#   不确定时在群晖上 SSH 执行 uname -m：x86_64 → amd64，aarch64 → arm64
set -euo pipefail

ARCH="${1:-amd64}"
TAG="${2:-baidu-share-sync:latest}"
case "$ARCH" in amd64|arm64) ;; *) echo "架构只支持 amd64 或 arm64" >&2; exit 1 ;; esac

cd "$(dirname "$0")/.."
command -v docker >/dev/null || { echo "未找到 docker，请先安装 Docker Desktop 或 OrbStack" >&2; exit 1; }

OUT="dist/baidu-share-sync-${ARCH}.tar.gz"
mkdir -p dist
echo ">> 构建 linux/${ARCH} → ${TAG}"
docker buildx build --platform "linux/${ARCH}" -t "$TAG" --load .
echo ">> 导出 ${OUT}"
docker save "$TAG" | gzip > "$OUT"
ls -lh "$OUT"
echo ">> 完成。群晖: Container Manager → 映像 → 新增 → 从文件添加 → 选择该文件"
