"""运行配置，全部来自环境变量。"""
import os
import secrets
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "./data")).resolve()
DB_PATH = DATA_DIR / "app.db"
TZ = os.environ.get("TZ", "Asia/Shanghai")
PORT = int(os.environ.get("PORT", "8080"))

# 管理界面的 HTTP Basic 密码（用户名固定 admin）。未设置时生成随机密码并打印到日志。
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD") or ""
GENERATED_PASSWORD = False
if not ADMIN_PASSWORD:
    ADMIN_PASSWORD = secrets.token_urlsafe(9)
    GENERATED_PASSWORD = True

# 请求百度接口的最小间隔（秒），降低风控概率
MIN_REQUEST_INTERVAL = float(os.environ.get("MIN_REQUEST_INTERVAL", "0.7"))
# 单次转存提交的文件数上限（百度单次上限 500）
TRANSFER_BATCH = int(os.environ.get("TRANSFER_BATCH", "100"))
# 单次移动覆盖的文件数上限
MOVE_BATCH = int(os.environ.get("MOVE_BATCH", "50"))
# 覆盖流程使用的网盘暂存目录
STAGING_ROOT = "/.share-sync-tmp"

# 登录保活检测间隔（小时）
LOGIN_CHECK_HOURS = int(os.environ.get("LOGIN_CHECK_HOURS", "6"))
