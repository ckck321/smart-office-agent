"""派活资料上传：文件存入该线 materials/ 目录，与任务 input.materials 关联。

安全口径：
- 单文件上限 20MB；类型白名单（文档/表格/图片/音视频/压缩包等资料类），
  可执行文件（exe/bat/sh/ps1 等）一律拒绝并中文说明。
- 文件名只取 basename 并清洗危险字符，加时间戳+随机后缀防覆盖/穿越；
  落盘路径必须位于该线 materials/ 内，删除同样校验。
- 资料路径以相对路径 materials/<file> 记入任务，执行上下文引用该路径；
  沙箱 mounts 本就只读挂载 materials/，智能体可读不可改。
"""
from __future__ import annotations

import os
import re
import secrets
import time
from pathlib import Path

from . import security as security_mod
from .errors import PayloadTooLargeError, ValidationError

MAX_MATERIAL_BYTES = 20 * 1024 * 1024
ALLOWED_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".txt", ".md", ".csv", ".json", ".xml", ".html", ".htm",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg",
    ".mp4", ".mov", ".webm", ".mp3", ".wav", ".m4a", ".ogg",
    ".zip", ".rar", ".7z",
}


def _safe_name(filename):
    name = Path(str(filename or "")).name.strip()
    if not name:
        raise ValidationError("上传资料缺少文件名")
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValidationError(
            f"不支持的资料类型「{ext or '无扩展名'}」：只接受文档/表格/演示/"
            "文本/图片/音视频/压缩包等资料文件，可执行文件不能上传")
    stem = re.sub(r"[^\w\-.\u4e00-\u9fff ]+", "_", Path(name).stem).strip(" .")
    if not stem:
        stem = "资料"
    stamp = time.strftime("%Y%m%d%H%M%S")
    return f"{stamp}-{secrets.token_hex(3)}-{stem[:60]}{ext}", name


def save_material(store, line_id, filename, data: bytes):
    """保存一份资料到该线 materials/，返回可记入任务的相对路径信息。"""
    store.require_line(line_id)
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValidationError("上传资料内容为空")
    if len(data) > MAX_MATERIAL_BYTES:
        raise PayloadTooLargeError(
            f"资料文件过大（{len(data) / 1024 / 1024:.1f}MB），"
            f"单文件上限 {MAX_MATERIAL_BYTES // 1024 // 1024}MB，"
            "请压缩或拆分后重试")
    safe, original = _safe_name(filename)
    line_dir = store.line_dir(line_id)
    materials_dir = line_dir / "materials"
    if security_mod.reject_symlink_components(line_dir, materials_dir):
        raise ValidationError(
            "资料目录含符号链接，已拒绝上传（防写到线目录外）")
    materials_dir.mkdir(parents=True, exist_ok=True)
    if security_mod.reject_symlink_components(line_dir, materials_dir):
        raise ValidationError(
            "资料目录含符号链接，已拒绝上传（防写到线目录外）")
    try:
        os.chmod(str(materials_dir), 0o700)
    except OSError:
        pass
    target = materials_dir / safe
    if target.is_symlink():
        raise ValidationError("资料目标是符号链接，已拒绝写入")
    if materials_dir.resolve() not in target.resolve().parents:
        raise ValidationError("资料路径不合法，已拒绝")
    fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL
                 | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        os.write(fd, bytes(data))
    finally:
        os.close(fd)
    try:
        os.chmod(str(target), 0o600)
    except OSError:
        pass
    return {"name": original, "stored_name": safe,
            "path": f"materials/{safe}", "size": len(data)}


def delete_material(store, line_id, rel_path):
    """删除该线 materials/ 下一份资料（派活对话框里移除已上传文件用）。"""
    store.require_line(line_id)
    raw = str(rel_path or "").strip()
    line_dir = store.line_dir(line_id)
    materials_dir = (line_dir / "materials").resolve()
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = line_dir / candidate
    if security_mod.reject_symlink_components(line_dir, candidate):
        raise ValidationError("资料路径含符号链接，已拒绝删除")
    resolved = candidate.resolve()
    if materials_dir not in resolved.parents:
        raise ValidationError("只能删除该线 materials 目录内的资料")
    if resolved.is_file():
        resolved.unlink()
    return {"deleted": raw}


def validate_task_materials(store, line_id, materials):
    """派活时校验任务关联资料真实存在于该线 materials/，返回相对路径列表。"""
    if materials is None:
        return []
    if not isinstance(materials, list):
        raise ValidationError("materials 必须是资料路径列表")
    if len(materials) > 20:
        raise ValidationError("单次派活最多关联 20 份资料")
    line_dir = store.line_dir(line_id)
    materials_dir = (line_dir / "materials").resolve()
    cleaned = []
    for entry in materials:
        raw = entry.get("path") if isinstance(entry, dict) else entry
        if not isinstance(raw, str) or not raw.strip():
            raise ValidationError("资料路径必须是非空文本")
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = line_dir / candidate
        if security_mod.reject_symlink_components(line_dir, candidate):
            raise ValidationError(f"资料路径含符号链接，已拒绝：{raw}")
        resolved = candidate.resolve()
        if materials_dir not in resolved.parents:
            raise ValidationError(f"资料不在该线 materials 目录内：{raw}")
        if not resolved.is_file():
            raise ValidationError(f"资料文件不存在（可能已被删除）：{raw}")
        cleaned.append(f"materials/{resolved.name}")
    return cleaned
