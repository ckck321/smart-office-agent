"""统一异常：带 HTTP 状态码，文案中文。均为 ValueError 子类以兼容旧调用方。"""


class ValidationError(ValueError):
    status_code = 400


class ConflictError(ValueError):
    """状态冲突 / 并发抢占失败 / 重复 id：HTTP 409。"""
    status_code = 409


class PermissionDeniedError(ValueError):
    status_code = 403


class PayloadTooLargeError(ValueError):
    status_code = 413
