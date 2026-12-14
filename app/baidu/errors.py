class BaiduError(Exception):
    """百度接口返回错误或请求失败。"""


class AuthExpired(BaiduError):
    """登录失效（BDUSS 过期），需要重新扫码。"""


class RiskControl(BaiduError):
    """触发风控（errno=132 等），应停止本次运行。"""


class QuotaFull(BaiduError):
    """网盘空间不足。"""


class DuplicateName(BaiduError):
    """目标位置已存在同名项。"""
