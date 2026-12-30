"""服务商预设回归测试。

背景：DeepSeek 官方已下线旧模型名 deepseek-chat / deepseek-reasoner
（2026-07-24 退役），当前 API 只认 deepseek-flash 与 deepseek-v4-pro，
OpenAI 格式 base_url 为 https://api.deepseek.com。预设若填旧名，
用户填 Key 做连通性检测时模型列表里查不到该模型，必然失败。
本测试锁住预设与说明文字不再出现已下线模型名作为填写值。
运行：python3 -m unittest tests.test_provider_presets -v
"""
import re
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent


def read(rel):
    return (PROJECT / rel).read_text(encoding="utf-8")


class TestDeepSeekPreset(unittest.TestCase):
    def test_preset_uses_current_model_and_base_url(self):
        js = read("static/app.js")
        m = re.search(r'deepseek:\s*\{\s*base_url:\s*"([^"]+)",\s*model:\s*"([^"]+)"', js)
        self.assertIsNotNone(m, "未找到 DeepSeek 预设")
        self.assertEqual(m.group(1), "https://api.deepseek.com")
        self.assertIn(m.group(2), ("deepseek-flash", "deepseek-v4-pro"))

    def test_no_retired_model_name_as_fill_value(self):
        for rel in ("static/app.js", "static/index.html"):
            text = read(rel)
            # 允许在“已下线，不要填”的提醒语境中出现旧名
            for line in text.splitlines():
                if "deepseek-chat" in line or "deepseek-reasoner" in line:
                    self.assertIn("已下线", line, f"{rel} 仍把已下线模型名当填写值: {line.strip()}")


if __name__ == "__main__":
    unittest.main()
