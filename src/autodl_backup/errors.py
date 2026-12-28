import re


class BackupError(Exception):
    """A diagnostic safe to display without the client's original output."""

    def __init__(self, category: str, message: str):
        self.category = category
        self.message = message
        super().__init__(message)


MESSAGES = {
    "auth": "网盘登录无效或已过期。请重新登录并运行 auth-status。",
    "login_api": "账号密码登录接口失败（50052）。请选择其他已支持的登录方式。",
    "cookie": "登录凭证格式或有效性检查失败。请检查凭证来源及粘贴格式。",
    "missing": "网盘路径不可用（如 -9）。请检查目标目录、客户端版本和服务状态。",
    "network": "网盘请求超时或网络中断。请检查连接后重新尝试。",
    "limited": "网盘服务限制了请求。请稍后再试或降低并发。",
    "quota": "网盘剩余容量不足或账号上传配额受限。",
    "conflict": "网盘存在同名条目。请选择新目录，或人工核对网盘内容。",
    "unconfirmed": "客户端未确认所有预期文件的上传结果。请检查任务日志和网盘目录。",
    "client": "BaiduPCS-Go 命令失败或返回了无法识别的结果。",
}


def diagnosis(category: str) -> BackupError:
    return BackupError(category, MESSAGES[category])


def classify(output: str) -> str:
    """Inspect diagnostics in memory. Never persist or echo the diagnostic itself."""
    error_text = output.lower()
    codes = {
        int(code) for code in re.findall(r"(?:代码|code|errno)\s*[:：=]?\s*(-?\d+)\b", error_text)
    }
    if 50052 in codes:
        return "login_api"
    if codes & {-6, 31045} or "重新登录" in error_text:
        return "auth"
    if 1 in codes or any(word in error_text for word in ("invalid byte", "有效性检测失败")):
        return "cookie"
    if 429 in codes or any(word in error_text for word in ("限流", "too many requests")):
        return "limited"
    if codes & {31064, 31112} or ("剩余空间" in error_text and "超过" in error_text):
        return "quota"
    if any(word in error_text for word in ("timeout", "超时", "connection reset", "网络中断")):
        return "network"
    if codes & {-9, 31066}:
        return "missing"
    return "client"
