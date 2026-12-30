#!/usr/bin/env python3
"""发布脚本：打包便携版+源码，生成 SHA256SUMS 与 Release 说明。

用法：
  python3 packaging/release.py              # 打包并生成发布文件
  python3 packaging/release.py --skip-build # 只用现有两包生成校验/说明

产物在 ~/workspace/your_files/release-vX.Y.Z/：
  智能办公室Agent-Windows便携版-vX.Y.Z.zip / 智能办公室Agent-源码-vX.Y.Z.zip
  SHA256SUMS.txt / RELEASE-NOTES.md
把这几个文件上传到 GitHub Release（标签 vX.Y.Z）后，
软件内「检查更新」即可发现并下载（说明里含 SHA256 供校验）。
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.version import APP_NAME, VERSION_LABEL  # noqa: E402

YOUR_FILES = Path.home() / "workspace" / "your_files"
PACKAGES = (f"智能办公室Agent-Windows便携版-{VERSION_LABEL}.zip",
            f"智能办公室Agent-源码-{VERSION_LABEL}.zip")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-build", action="store_true")
    args = ap.parse_args()
    if not args.skip_build:
        subprocess.run([sys.executable,
                        str(ROOT / "packaging" / "build_portable.py")],
                       check=True)
    out = YOUR_FILES / f"release-{VERSION_LABEL}"
    out.mkdir(parents=True, exist_ok=True)
    lines, notes_assets = [], []
    for name in PACKAGES:
        src = YOUR_FILES / name
        if not src.is_file():
            raise SystemExit(f"缺少发布包：{src}，先运行 build_portable.py")
        dst = out / name
        shutil.copy2(src, dst)
        digest = sha256(dst)
        lines.append(f"{digest}  {name}")
        notes_assets.append(f"- {name}（{dst.stat().st_size} 字节）\n"
                            f"  SHA256: {digest}")
    (out / "SHA256SUMS.txt").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")
    notes = f"""# {APP_NAME} {VERSION_LABEL}

## 更新方法
已装旧版：软件里点右上角「检查更新」→ 下载并准备更新 →
关闭重开自动完成，data 与 knowledge 原样保留，不用重新吸收。
首次安装：下载 Windows 便携版完整解压，双击「智能办公室Agent.exe」。

## 本版内容
（发布前在这里写清本版改了什么）

## 附件校验
{chr(10).join(notes_assets)}
"""
    (out / "RELEASE-NOTES.md").write_text(notes, encoding="utf-8")
    print(f"发布文件已生成：{out}")
    for line in lines:
        print(line)
    print(f"下一步：GitHub 新建 Release，标签 {VERSION_LABEL}，"
          "上传本目录全部文件，说明粘贴 RELEASE-NOTES.md 内容。")


if __name__ == "__main__":
    main()
