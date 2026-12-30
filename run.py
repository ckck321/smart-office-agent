#!/usr/bin/env python3
"""启动入口：只监听 127.0.0.1，默认端口 8765。

用法：python3 run.py [--port 8765] [--data-dir <目录>]
数据目录默认在用户数据目录（Windows %APPDATA%/MultiLineAgent、
macOS ~/Library/Application Support/MultiLineAgent、
Linux ~/.local/share/multi-line-agent），可用 --data-dir 或
环境变量 MLA_DATA_DIR 覆盖。未就绪（缺 Docker/模型 Key 等）时
服务照常启动并停留在设置向导，任务执行接口返回 409，绝不模拟跑通。
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.server import DEFAULT_PORT, serve  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="智能办公室 Agent 桌面软件后端")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help=f"监听端口（默认 {DEFAULT_PORT}，只绑定 127.0.0.1）")
    parser.add_argument("--data-dir", default=None,
                        help="数据目录（默认用户数据目录，见模块说明；"
                             "或环境变量 MLA_DATA_DIR）")
    args = parser.parse_args()
    if not (0 < args.port < 65536):
        parser.error("--port 必须在 1-65535 之间")
    serve(host="127.0.0.1", port=args.port, data_dir=args.data_dir)


if __name__ == "__main__":
    main()
