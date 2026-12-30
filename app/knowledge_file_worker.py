"""知识库单文件准备子进程：读取/哈希/解析与主进程隔离。

大文件、Office、PDF 解析可能卡死；主进程看门狗超时后直接结束
本进程并跳过该文件，不让一个文件拖住整个吸收。结果以一行 JSON
输出到 stdout，原文件副本写入主进程指定的临时路径。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import knowledge as kb  # noqa: E402


def main(argv):
    path, temp_path, category, tags, source_path = argv[1:6]
    p = Path(path)
    try:
        data = p.read_bytes()
        if not data:
            raise ValueError("文件为空")
        if len(data) > kb.MAX_FILE_BYTES:
            raise ValueError("超过 50MB 上限，已跳过")
        sha = hashlib.sha256(data).hexdigest()
        temp = Path(temp_path)
        temp.parent.mkdir(parents=True, exist_ok=True)
        temp.write_bytes(data)
        ext = p.suffix.lower()
        if ext in kb.IMAGE_EXTS:
            text = " ".join(x for x in (
                p.stem, category or "", tags or "", source_path) if x)
            result = {"sha256": sha, "size": len(data), "text": text,
                      "note": "图片已快速入库，OCR 与缩略图延后补处理",
                      "status": "pending_ocr", "thumb_name": "",
                      "temp_path": str(temp)}
        else:
            text, note = kb.extract_text(p.name, data, temp)
            result = {"sha256": sha, "size": len(data), "text": text,
                      "note": note,
                      "status": "indexed" if text.strip() else "no_text",
                      "thumb_name": "", "temp_path": str(temp)}
        # 结果可能含近百万字文本：写文件而非 stdout，避免管道塞满
        # 时子进程写阻塞、主进程等待的死锁。
        Path(temp_path + ".json").write_text(
            json.dumps(result, ensure_ascii=False), encoding="utf-8")
        print("ok")
        return 0
    except Exception as e:  # noqa: BLE001 主进程记录为单文件失败
        Path(temp_path).unlink(missing_ok=True)
        Path(temp_path + ".json").write_text(
            json.dumps({"error": str(e)[:300]}, ensure_ascii=False),
            encoding="utf-8")
        print("error")
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
