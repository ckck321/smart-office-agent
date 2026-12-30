"""产出质量门禁测试：档位、类型锁定、抗刷分规则评分（AI 味/本体
验证/封顶）、模板库、回执落库、审查复评哈希绑定、旧任务兼容、
自学习联动、专家对抗样本回归。
运行：python3 -m unittest tests.test_quality_gate -v
"""
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import capabilities, charter, learning, quality  # noqa: E402
from app import tasks as tasks_mod  # noqa: E402
from app.errors import ValidationError  # noqa: E402
from app.store import Store  # noqa: E402


def _box(box_type, payload):
    return struct.pack(">I", len(payload) + 8) + box_type + payload


def fake_mp4(path, width=1920, height=1080, pad_mb=6):
    """假 MP4：只有 tkhd 盒子+零填充（专家对抗样本，应被拦截）。"""
    box_size = 40
    box = struct.pack(">I", box_size) + b"tkhd" + b"\x00" * 24 + \
        struct.pack(">II", width << 16, height << 16)
    assert len(box) == box_size
    path.write_bytes(box + b"\x00" * (pad_mb * 1024 * 1024))
    return str(path)


def real_mp4(path, width=1920, height=1080, duration=30):
    """结构真实的 MP4：ftyp/moov(mvhd+视频轨+音轨)/mdat 非零数据，
    可被纯 Python box 解析出时长/音轨/分辨率/编码。"""
    def mvhd(timescale, dur):
        return _box(b"mvhd", b"\x00" * 4 + struct.pack(
            ">IIII", 0, 0, timescale, dur) + b"\x00" * 80)

    def tkhd(w, h):
        return _box(b"tkhd", b"\x00" * 84 +
                    struct.pack(">II", w << 16, h << 16))

    def hdlr(handler):
        return _box(b"hdlr", b"\x00" * 8 + handler + b"\x00" * 12 +
                    b"handler\x00")

    def stsd(codec):
        entry = struct.pack(">I", 16) + codec + b"\x00" * 8
        return _box(b"stsd", b"\x00" * 4 + struct.pack(">I", 1) + entry)

    def trak(handler, codec, w=0, h=0):
        mdia = _box(b"mdia", hdlr(handler) +
                    _box(b"mdhd", b"\x00" * 4 + struct.pack(
                        ">IIII", 0, 0, 1000, duration * 1000) +
                        b"\x00" * 4) +
                    _box(b"minf", _box(b"stbl", stsd(codec))))
        return _box(b"trak", tkhd(w, h) + mdia)

    moov = _box(b"moov", mvhd(1000, duration * 1000) +
                trak(b"vide", b"avc1", width, height) +
                trak(b"soun", b"mp4a"))
    ftyp = _box(b"ftyp", b"isom" + struct.pack(">I", 512) +
                b"isomiso2avc1mp41")
    pattern = bytes((i * 37 + 11) % 251 + 1 for i in range(65536))
    mdat = _box(b"mdat", pattern * 32)  # 约 2MB 非零媒体数据
    path.write_bytes(ftyp + moov + mdat)
    return str(path)


def real_png(path, width=1080, height=1920):
    """结构真实的 PNG（IHDR+IDAT+IEND，CRC 正确）。"""
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data +
                struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    base = bytes((i * 7 + 13) % 256 for i in range(width * 3))
    raw = b"".join(b"\x00" + base[y % len(base):] + base[:y % len(base)]
                   for y in range(height))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
                     chunk(b"IDAT", zlib.compress(raw)) +
                     chunk(b"IEND", b""))
    return str(path)


class TierAndTypeTest(unittest.TestCase):
    def test_tiers_thresholds_labels_cost(self):
        tiers = {t["key"]: t for t in quality.quality_tiers()}
        self.assertEqual(tiers["standard"]["label"], "标准")
        self.assertEqual(tiers["standard"]["threshold"], 70)
        self.assertEqual(tiers["premium"]["label"], "高级")
        self.assertEqual(tiers["premium"]["threshold"], 85)
        self.assertEqual(tiers["flagship"]["label"], "旗舰")
        self.assertEqual(tiers["flagship"]["threshold"], 92)
        for t in tiers.values():
            self.assertTrue(t["cost_hint"])
            self.assertTrue(t["description"])
        self.assertEqual(quality.DEFAULT_TIER, "premium")

    def test_normalize_tier(self):
        self.assertEqual(quality.normalize_tier("flagship"), "flagship")
        self.assertEqual(quality.normalize_tier("旗舰"), "flagship")
        self.assertEqual(quality.normalize_tier("标准"), "standard")
        self.assertEqual(quality.normalize_tier(""), "premium")
        self.assertEqual(quality.normalize_tier(None), "premium")
        self.assertEqual(quality.normalize_tier("不存在"), "premium")

    def test_detect_types(self):
        cases = [
            ({"title": "写方案"}, ["a.docx"], "document"),
            ({"title": "开发软件"}, ["main.py", "README.md"], "software"),
            ({"title": "画电气图纸"}, ["图.dxf"], "drawing"),
            ({"title": "做短视频"}, ["成片.mp4", "成片.srt"], "video"),
            ({"title": "发票台账"}, ["台账.xlsx", "异常.csv"], "data"),
            ({"title": "杂项"}, ["file.bin"], "other"),
            ({"title": "招投标文件编制"}, [], "document"),
        ]
        for task, artifacts, want in cases:
            self.assertEqual(
                quality.detect_deliverable_type(task, artifacts), want,
                (task, artifacts))

    def test_deliverable_locks_type(self):
        # deliverable 锁定类型：产物扩展名不能改判
        self.assertEqual(quality.locked_deliverable_type(
            {"deliverable": "短视频成片"}), "video")
        self.assertEqual(quality.locked_deliverable_type(
            {"deliverable": "电气图纸"}), "drawing")
        self.assertEqual(quality.locked_deliverable_type(
            {"deliverable": "发票台账数据表"}), "data")
        self.assertEqual(quality.locked_deliverable_type(
            {"deliverable": "软件程序"}), "software")
        self.assertEqual(quality.locked_deliverable_type(
            {"deliverable": "软件使用说明书"}), "document")
        self.assertEqual(quality.locked_deliverable_type(
            {"deliverable": "会议纪要"}), "document")
        self.assertIsNone(quality.locked_deliverable_type(
            {"deliverable": "交付物文件"}))
        self.assertEqual(quality.detect_deliverable_type(
            {"title": "做视频", "deliverable": "短视频成片"},
            ["方案.html"]), "video")

    def test_type_standards_complete(self):
        for key in ("document", "software", "drawing", "video", "data",
                    "other"):
            std = quality.TYPE_STANDARDS[key]
            self.assertTrue(std["standard"])
            self.assertTrue(std["checklist"])


class DocumentQualityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_sample_document_passes_all_tiers(self):
        path = quality.generate_sample_document(self.dir / "样品方案.html")
        self.assertTrue(Path(path).is_file())
        for tier in ("standard", "premium", "flagship"):
            r = quality.evaluate_task_output(
                {"title": "建设方案文档", "summary": "样品"}, [path], tier)
            self.assertEqual(r["type"], "document")
            self.assertTrue(r["passed"], (tier, r["score"], r["issues"]))
            self.assertGreaterEqual(r["score"], r["threshold"])
            self.assertIn("规则评分", r["source"])
            self.assertIn("非 AI", r["source"])

    def test_bad_document_low_score(self):
        bad = self.dir / "报告.txt"
        bad.write_text("做完了。帐号登陆，TODO 待补充。", encoding="utf-8")
        r = quality.evaluate_task_output({"title": "报告文档"},
                                         [str(bad)], "premium")
        self.assertEqual(r["type"], "document")
        self.assertFalse(r["passed"])
        self.assertLess(r["score"], 40)
        self.assertTrue(any("错别字" in x for x in r["issues"]))
        self.assertTrue(any("标题层级" in x for x in r["issues"]))

    def test_no_artifact_low_score(self):
        r = quality.evaluate_task_output(
            {"title": "报告", "summary": "已经做完了请放心"}, [], "standard")
        self.assertFalse(r["passed"])
        self.assertLessEqual(r["score"], 10)
        self.assertTrue(any("无产物" in x for x in r["issues"]))

    def test_missing_artifact_capped(self):
        r = quality.evaluate_task_output(
            {"title": "方案文档"}, [str(self.dir / "不存在.html")],
            "standard")
        self.assertFalse(r["passed"])
        self.assertLessEqual(r["score"], 20)

    def test_five_templates_render(self):
        templates = quality.document_templates()
        self.assertEqual([t["key"] for t in templates],
                         ["proposal", "tender", "report", "quotation",
                          "contract"])
        for tpl in templates:
            self.assertTrue(tpl["sections"])
            self.assertTrue(tpl["required"])
            html_text = quality.render_document_html(
                tpl["key"], "测试标题", "测试副标题",
                sections=[{"title": "第一章",
                           "body": "正文内容。\n\n第二段内容。",
                           "bullets": ["要点一"]},
                          {"title": "第二章", "body": "更多正文。"}],
                tables=[{"title": "明细", "headers": ["项目", "数量"],
                         "rows": [["甲", "10"], ["乙", "25"]]}])
            for mark in ("cover", "目录", "counter(page)", "counter(pages)",
                         "<table", "表 1"):
                self.assertIn(mark, html_text, (tpl["key"], mark))
            # 封面不写内部元信息，文末不加通用结论套话
            self.assertNotIn("完整性要求", html_text)
            self.assertNotIn("文档类型：", html_text)
            self.assertNotIn("综合以上分析，本文档的核心结论", html_text)
            self.assertNotIn("页眉页脚与页码在打印时自动生成", html_text)
        # 中文名与转义
        html_text = quality.render_document_html("招投标", "<标题>")
        self.assertIn("&lt;标题&gt;", html_text)
        self.assertIn("投标文件", html_text)

    def test_template_kind_real_structures(self):
        # 招投标：响应矩阵/偏离表/资质清单/签章页骨架
        html_text = quality.render_document_html("tender", "投标")
        for mark in ("响应矩阵", "偏离表", "资质清单", "签章页",
                     "招标要求条款"):
            self.assertIn(mark, html_text)
        # 报价：明细自动合计+大小写勾稽
        html_text = quality.render_document_html(
            "quotation", "报价单",
            sections=[{"title": "报价明细", "body": "明细如下，含税13%。"}],
            tables=[{"title": "报价明细表", "section": "报价明细",
                     "headers": ["项目", "数量", "金额（元）"],
                     "rows": [["配电柜", "4台", "274000"],
                              ["PLC系统", "1套", "142000"]]}])
        self.assertIn("¥416,000.00", html_text)
        self.assertIn("肆拾壹万陆仟元整", html_text)
        self.assertIn("签章页", html_text)
        # 合同：条款编号+签章页；无金额大写时占位拦截
        html_text = quality.render_document_html(
            "contract", "合同",
            sections=[{"title": "合同主体", "body": "甲方与乙方。"},
                      {"title": "违约责任", "body": "逾期按日计违约金。"}])
        self.assertIn("第一条 合同主体", html_text)
        self.assertIn("第二条 违约责任", html_text)
        self.assertIn("甲方（盖章）", html_text)
        self.assertIn("【待填入：合同金额（大写）", html_text)
        # 金额大写转换
        self.assertEqual(quality.amount_in_words_cn(494600),
                         "肆拾玖万肆仟陆佰元整")
        self.assertEqual(quality.amount_in_words_cn(1234.56),
                         "壹仟贰佰叁拾肆元伍角陆分")

    def test_tables_assigned_to_sections(self):
        html_text = quality.render_document_html(
            "proposal", "方案",
            sections=[{"title": "项目背景与目标", "body": "背景正文。"},
                      {"title": "预算与资源", "body": "预算正文。"},
                      {"title": "风险与应对", "body": "风险正文。"}],
            tables=[{"title": "预算表", "headers": ["费用项", "金额"],
                     "rows": [["人力", "1000"], ["模型", "500"]]}])
        budget_at = html_text.index('id="sec-2"')
        table_at = html_text.index("预算表</caption>")
        risk_at = html_text.index('id="sec-3"')
        self.assertLess(budget_at, table_at)
        self.assertLess(table_at, risk_at)

    def test_all_sample_kinds_pass_flagship(self):
        deliverables = {"proposal": "方案文档", "tender": "招投标投标文件",
                        "report": "研究报告文档", "quotation": "报价单文档",
                        "contract": "合同文档"}
        for kind, deliverable in deliverables.items():
            path = quality.generate_sample_document(
                self.dir / f"样品-{kind}.html", kind)
            r = quality.evaluate_task_output(
                {"title": deliverable, "deliverable": deliverable},
                [path], "flagship")
            self.assertTrue(r["passed"], (kind, r["score"], r["issues"]))
            self.assertEqual(r["caps"], [])


class OtherTypesQualityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def _write(self, name, text):
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return str(p)

    def test_software_good_and_bad(self):
        readme = self._write(
            "README.md",
            "# 发票台账工具\n\n## 安装\n需要 Python 3.11 以上，执行 "
            "pip install -r requirements.txt 安装依赖，无需管理员权限。\n\n"
            "## 运行\n执行 python main.py --input 发票目录 --output 台账.csv，"
            "运行后在输出目录生成台账与异常清单两个文件。\n\n"
            "## 配置\n配置文件 config.json 含税率、输出编码与异常阈值三项，"
            "密钥通过环境变量 INVOICE_API_KEY 注入，不要写进代码。\n\n"
            "## 使用说明\n参数 --input 为票据目录，--output 为台账路径，"
            "--strict 开启严格校验。常见问题：编码错误时把输出编码改为 "
            "utf-8-sig；金额对不上时先看异常清单的勾稽列。")
        funcs = []
        ops = ["value * rate", "value + tax", "value - discount",
               "round(value, 2)", "value / count", "max(value, floor)",
               "min(value, ceiling)", "value ** 2", "abs(value - base)",
               "value * 100 / total"]
        for i, op in enumerate(ops):
            funcs.append(
                f"def calc_{i}(value, rate=0.13, tax=0, discount=0, "
                f"count=1, floor=0, ceiling=999999, base=0, total=1):\n"
                f"    \"\"\"计算规则 {i}：{op}，参数非法时抛 ValueError。\"\"\"\n"
                f"    try:\n"
                f"        result = {op}\n"
                f"    except (TypeError, ZeroDivisionError) as e:\n"
                f"        raise ValueError('参数错误 {i}') from e\n"
                f"    if result is None:\n"
                f"        raise ValueError('结果为空 {i}')\n"
                f"    return result\n")
        code = "import os\n\nAPI_KEY = os.environ.get('INVOICE_API_KEY')\n\n" \
            + "\n".join(funcs)
        main = self._write("main.py", code)
        cases = "\n".join(
            f"    def test_calc_{i}(self):\n"
            f"        self.assertIsNotNone(calc_{i}(100))\n"
            f"        with self.assertRaises(ValueError):\n"
            f"            calc_{i}('x')\n" for i in range(6))
        test = self._write(
            "test_main.py",
            "import unittest\nfrom main import " +
            ", ".join(f"calc_{i}" for i in range(6)) + "\n"
            "# 运行结果：Ran 6 tests in 0.42s OK\n"
            "class T(unittest.TestCase):\n" + cases)
        r = quality.evaluate_task_output(
            {"title": "软件开发", "deliverable": "软件程序"},
            [readme, main, test], "premium")
        self.assertEqual(r["type"], "software")
        self.assertTrue(r["passed"], (r["score"], r["issues"]))

        bad = self._write("bad.py",
                          'api_key = "' + "sk-" + "test-fake-1234567890" + '"\n'
                          "eval(user_input)\n")
        r = quality.evaluate_task_output({"title": "软件开发"}, [bad],
                                         "premium")
        self.assertFalse(r["passed"])
        self.assertTrue(any("安全" in x for x in r["issues"]))
        self.assertTrue(any("README" in x for x in r["issues"]))
        self.assertTrue(any("测试" in x for x in r["issues"]))

    def test_drawing_good_and_bad(self):
        elems = []
        for i in range(12):
            x, y = 60 + i * 85, 120 + (i % 3) * 140
            elems.append(f'<rect x="{x}" y="{y}" width="64" height="40"/>')
            elems.append(f'<line x1="{x + 64}" y1="{y + 20}" '
                         f'x2="{x + 85}" y2="{y + 20}"/>')
            elems.append(f'<circle cx="{x + 32}" cy="{y + 70}" r="9"/>')
            elems.append(f'<text x="{x}" y="{y + 95}">QF{i + 1}</text>')
        good = self._write(
            "电气原理图.svg",
            '<svg width="1200" height="800" viewBox="0 0 1200 800">'
            '<g id="电气层">' + "".join(elems[:24]) + "</g>"
            '<g id="标注层">' + "".join(elems[24:]) + "</g>"
            '<g id="标题栏层">'
            "<text x=\"760\" y=\"740\">标题栏 图名：配电原理图 "
            "图号：E-001 设计：张三 审核：李四 制图：王强 "
            "比例 1:50 单位：mm 日期：2026-12-29</text></g></svg>")
        r = quality.evaluate_task_output(
            {"title": "电气图纸", "deliverable": "电气图纸"}, [good],
            "flagship")
        self.assertEqual(r["type"], "drawing")
        self.assertTrue(r["passed"], (r["score"], r["issues"]))

        bad = self._write("图.svg", '<svg><rect width="10"/></svg>')
        r = quality.evaluate_task_output({"title": "电气图纸"}, [bad],
                                         "premium")
        self.assertFalse(r["passed"])
        self.assertTrue(any("标题栏" in x for x in r["issues"]))
        self.assertTrue(any("比例" in x for x in r["issues"]))

    def test_video_good_and_bad(self):
        video = real_mp4(self.dir / "成片.mp4", duration=30)
        cues = []
        for i in range(14):
            start, end = i * 2, i * 2 + 2
            cues.append(f"{i + 1}\n00:00:{start:02d},000 --> "
                        f"00:00:{end:02d},000\n第{i + 1}句口播字幕\n")
        srt = self._write("成片.srt", "\n".join(cues))
        cover = real_png(self.dir / "成片_cover.png", 1080, 1920)
        r = quality.evaluate_task_output(
            {"title": "短视频成片", "deliverable": "短视频成片"},
            [video, srt, cover], "flagship")
        self.assertEqual(r["type"], "video")
        self.assertTrue(r["passed"], (r["score"], r["issues"]))
        self.assertTrue(any("1920x1080" in c["detail"]
                            for c in r["checks"]))
        self.assertEqual(r["metrics"]["video"]["audio_tracks"], 1)
        self.assertEqual(r["metrics"]["video"]["subtitle_cues"], 14)

        bad_dir = self.dir / "bad"
        bad_dir.mkdir()
        bad = bad_dir / "小视频.mp4"
        bad.write_bytes(b"\x00" * 1024)
        r = quality.evaluate_task_output({"title": "短视频"},
                                         [str(bad)], "premium")
        self.assertFalse(r["passed"])
        self.assertTrue(any("字幕" in x for x in r["issues"]))

    def test_data_csv(self):
        rows = ["发票编号,开票日期,金额,税额,校验结果"]
        rows += [f"FP{i:04d},2026-12-01,{100 + i}.00,6.00,勾稽一致"
                 for i in range(25)]
        rows.append("合计,,2800.00,150.00,异常 0 条，已核对可追溯")
        path = self._write("发票台账.csv", "\n".join(rows))
        r = quality.evaluate_task_output(
            {"title": "发票台账", "deliverable": "发票台账数据表"}, [path],
            "premium")
        self.assertEqual(r["type"], "data")
        self.assertTrue(r["passed"], (r["score"], r["issues"]))

    def test_data_xlsx_sparse_total_reconciles(self):
        # xlsx 稀疏合计行（只写 A/C 列）按单元格引用落列后勾稽
        shared = ["编号", "日期", "金额", "校验"] + \
            [f"FP{i:04d}" for i in range(25)] + \
            ["2026-12-01", "勾稽一致", "合计"]
        si = "".join(f"<si><t>{s}</t></si>" for s in shared)

        def cell(ref, val, is_str=False):
            if is_str:
                return f'<c r="{ref}" t="s"><v>{shared.index(val)}</v></c>'
            return f'<c r="{ref}"><v>{val}</v></c>'

        rows = ["<row>" + "".join(
            cell(f"{c}1", h, True) for c, h in zip("ABCD", shared[:4]))
            + "</row>"]
        total = 0
        for i in range(25):
            total += 100 + i
            rows.append("<row>" + cell(f"A{i + 2}", f"FP{i:04d}", True) +
                        cell(f"B{i + 2}", "2026-12-01", True) +
                        cell(f"C{i + 2}", 100 + i) +
                        cell(f"D{i + 2}", "勾稽一致", True) + "</row>")
        rows.append("<row>" + cell("A27", "合计", True) +
                    cell("C27", total) + "</row>")
        xlsx = self.dir / "台账.xlsx"
        with zipfile.ZipFile(xlsx, "w") as zf:
            zf.writestr("xl/sharedStrings.xml",
                        '<?xml version="1.0"?><sst>' + si + "</sst>")
            zf.writestr("xl/worksheets/sheet1.xml",
                        '<?xml version="1.0"?><worksheet><sheetData>' +
                        "".join(rows) + "</sheetData></worksheet>")
            zf.writestr("[Content_Types].xml", "<Types/>")
        r = quality.evaluate_task_output(
            {"title": "台账", "deliverable": "发票台账数据表"},
            [str(xlsx)], "premium")
        self.assertTrue(r["passed"], (r["score"], r["issues"]))
        rec = next(c for c in r["checks"]
                   if c["key"] == "reconciliation")
        self.assertEqual(rec["score"], rec["max"])


class AdversarialRegressionTest(unittest.TestCase):
    """专家对抗样本固化：垃圾不得过标准档（70），空模板不得过任何档，
    真短纪要可过标准档。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def _write(self, name, text):
        p = self.dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return str(p)

    def _assert_below_standard(self, task, artifacts):
        r = quality.evaluate_task_output(task, artifacts, "standard")
        self.assertFalse(r["passed"], (r["score"], r["issues"]))
        self.assertLess(r["score"], 70, (r["score"], r["issues"]))
        return r

    def test_cliche_repeated_40_times(self):
        para = ("随着科技的不断发展，数字化转型已成为企业高质量发展的"
                "重要抓手。我们要深入推进协同创新，全面提升核心竞争力，"
                "构建闭环生态，为客户提供有力支撑，助力业务腾飞，"
                "具有重要意义。")
        html_text = (
            '<html><head><style>@page{} '
            'counter(page)</style></head><body>'
            '<header class="cover"><h1>方案</h1>封面 目录</header>'
            '<nav class="toc"><ol><li>第一章</li><li>第二章</li>'
            '<li>第三章</li></ol></nav>'
            '<h2>第一章 背景</h2><h3>要点</h3><p>' +
            "</p><p>".join([para] * 40) + "</p>"
            "<table><tr><th>项目</th><th>值</th></tr>"
            "<tr><td>甲</td><td>10</td></tr>"
            "<tr><td>乙</td><td>20</td></tr></table>"
            '<svg><rect width="10" height="10"/></svg>'
            "<footer>页脚 结论</footer></body></html>")
        path = self._write("套话方案.html", html_text)
        r = self._assert_below_standard(
            {"title": "方案文档", "deliverable": "方案文档"}, [path])
        ai = r["metrics"]["ai_style"]
        self.assertGreater(ai["repeat_ratio"], 0.5)
        self.assertGreater(ai["cliche_density_per_1000"], 7)
        self.assertTrue(any("封顶" in x for x in r["issues"]))
        self.assertIn("规则检测", r["source"])

    def test_hidden_comment_keywords_do_not_count(self):
        hidden = "<!-- 封面 目录 结论 表格 图1 页码 页眉 页脚 " + \
            "关键词 " * 500 + "-->"
        html_text = (
            "<html><head><style>/*" + "目录 封面 结论 " * 200 +
            "*/ @page{} counter(page)</style>"
            '<script>var x="' + "第一章 第二章 第三章 " * 100 +
            '";</script></head><body>'
            "<h1>报告</h1><h2>一</h2><h3>二</h3>" + hidden +
            "<p>" + "内容充实。" * 400 + "</p>"
            "<table><tr><th>a</th></tr><tr><td>1</td></tr></table>"
            "<svg></svg></body></html>")
        path = self._write("藏词报告.html", html_text)
        self._assert_below_standard(
            {"title": "报告文档", "deliverable": "报告文档"}, [path])

    def test_empty_templates_pass_no_tier(self):
        deliverables = {"proposal": "方案文档", "tender": "招投标投标文件",
                        "report": "研究报告文档", "quotation": "报价单文档",
                        "contract": "合同文档"}
        for kind, deliverable in deliverables.items():
            path = self._write(
                f"空模板-{kind}.html",
                quality.render_document_html(kind, "测试标题"))
            for tier in ("standard", "premium", "flagship"):
                r = quality.evaluate_task_output(
                    {"title": deliverable, "deliverable": deliverable},
                    [path], tier)
                self.assertFalse(r["passed"], (kind, tier, r["score"]))
                self.assertLess(r["score"], 70, (kind, tier, r["score"]))
            self.assertTrue(any("占位" in x for x in r["issues"]))

    def test_placeholder_caps_real_document(self):
        sample = quality.generate_sample_document(self.dir / "样品.html")
        text = Path(sample).read_text(encoding="utf-8")
        path = self._write("带占位.html",
                           text.replace("</main>",
                                        "<p>本节围绕预算展开，待填入。</p>"
                                        "</main>"))
        r = self._assert_below_standard(
            {"title": "方案文档", "deliverable": "方案文档"}, [path])
        self.assertTrue(any("占位" in x for x in r["issues"]))

    def test_fake_video_empty_svg_repeated_csv(self):
        video = fake_mp4(self.dir / "成片.mp4")
        srt = self._write("成片.srt",
                          "1\n00:00:01,000 --> 00:00:03,000\n你好\n")
        cover = self.dir / "成片_cover.png"
        cover.write_bytes(b"\x89PNG" + b"\x00" * 2048)
        self._assert_below_standard(
            {"title": "短视频", "deliverable": "短视频成片"},
            [video, srt, str(cover)])

        svg = self._write(
            "图.svg",
            '<svg width="1200" height="800" viewBox="0 0 1200 800">'
            "<!-- 图层：电气层 -->"
            "<text>标题栏 图名 图号 设计 审核 比例 1:50 单位 mm</text>"
            "</svg>")
        self._assert_below_standard(
            {"title": "图纸", "deliverable": "电气图纸"}, [svg])

        rows = ["编号,日期,金额,校验"] + \
            ["FP0001,2026-12-01,100.00,勾稽一致"] * 25 + \
            ["合计,,2500.00,异常0条核对追溯来源"]
        csv_path = self._write("台账.csv", "\n".join(rows))
        self._assert_below_standard(
            {"title": "台账", "deliverable": "发票台账数据表"}, [csv_path])

    def test_secret_example_comment_no_exemption(self):
        code = self._write(
            "main.py",
            'api_key = "' + "sk-" + 'live1234567890abcdef"  # example\n' +
            "\n".join(f"def f{i}(x):\n    try:\n        return x + {i}\n"
                      f"    except Exception:\n        raise\n"
                      for i in range(30)))
        readme = self._write("README.md", "# 工具\n## 使用说明\n运行")
        test = self._write(
            "test_main.py",
            "# 测试通过 Ran 12 tests OK\ndef test_a(): assert True\n")
        r = self._assert_below_standard(
            {"title": "软件", "deliverable": "软件程序"},
            [readme, code, test])
        self.assertTrue(any("硬编码" in x for x in r["issues"]))
        # 占位值本身不算密钥
        ok = self._write("ok.py", 'api_key = "your_api_key_here"\n')
        r = quality.evaluate_task_output(
            {"title": "软件", "deliverable": "软件程序"}, [ok], "standard")
        self.assertFalse(any("硬编码" in x for x in r["issues"]))

    def test_type_rename_escape(self):
        sample = quality.generate_sample_document(self.dir / "样品.html")
        r = self._assert_below_standard(
            {"title": "短视频", "deliverable": "短视频成片"}, [sample])
        self.assertEqual(r["type"], "video")
        self.assertFalse(r["type_match"])
        # 文本改名 .mp4 魔数拦截
        renamed = self._write("成片.mp4", "这不是视频，只是文本。" * 100)
        r = self._assert_below_standard(
            {"title": "短视频", "deliverable": "短视频成片"}, [renamed])
        self.assertTrue(any("ftyp" in x or "本体" in x
                            for x in r["issues"]))

    def test_real_short_memo_passes_standard(self):
        memo = (
            "# 2026年12月29日项目周会纪要\n"
            "时间：2026-12-29 09:30-10:15，地点：3楼会议室。"
            "参会：张伟、李娜、王强、刘洋。\n"
            "## 决议\n"
            "1. 配电柜采购选定正泰电器，合同金额48600元（含税13%），"
            "李娜负责，2027-01-05前签约。\n"
            "2. PLC程序V2.3联锁测试发现2处缺陷（急停延时320ms超标），"
            "王强2026-12-31前修复并复测。\n"
            "3. 客户验收改到2027-01-12，验收清单共47项，"
            "刘洋2027-01-08前逐项自检。\n"
            "## 待办\n"
            "- 张伟：2026-12-30提交报价单终版，抄送财务部。\n"
            "- 李娜：跟进发票（票号FP20261229017）入账。\n"
            "下次会议：2027-01-05 09:30，议题为验收准备。")
        path = self._write("会议纪要.md", memo)
        r = quality.evaluate_task_output(
            {"title": "会议纪要", "deliverable": "会议纪要"}, [path],
            "standard")
        self.assertEqual(r["subclass"], "memo")
        self.assertTrue(r["passed"], (r["score"], r["issues"]))
        self.assertGreaterEqual(r["score"], 70)

    def test_data_reconciliation_mismatch_and_empty(self):
        rows = ["编号,日期,金额"] + \
            [f"FP{i:04d},2026-12-01,{100 + i}.00" for i in range(10)] + \
            ["合计,,9999.00"]
        path = self._write("台账.csv", "\n".join(rows))
        r = self._assert_below_standard(
            {"title": "台账", "deliverable": "发票台账数据表"}, [path])
        self.assertTrue(any("勾稽" in x for x in r["issues"]))

    def test_dxf_entities_and_binary_cad(self):
        # DXF 实体计数：只有关键词无实体不过关；真实实体可过
        def dxf(entities):
            lines = ["0", "SECTION", "2", "ENTITIES"]
            for i in range(entities):
                lines += ["0", "LINE", "8", "电气层",
                          "10", str(i * 10), "20", "0",
                          "11", str(i * 10 + 5), "21", "50"]
            lines += ["0", "TEXT", "8", "标注层", "10", "0", "20", "0",
                      "1", "标题栏 图名：配电图 图号：E-002 设计：张三 "
                           "审核：李四 比例 1:50 单位：mm",
                      "0", "ENDSEC", "0", "EOF"]
            return "\n".join(lines)
        bad = self._write("空图.dxf", dxf(1))
        self._assert_below_standard(
            {"title": "图纸", "deliverable": "电气图纸"}, [bad])
        good = self._write("配电图.dxf", dxf(60))
        r = quality.evaluate_task_output(
            {"title": "图纸", "deliverable": "电气图纸"}, [good],
            "premium")
        self.assertTrue(r["passed"], (r["score"], r["issues"]))
        # 二进制 CAD：假 DWG 拦截；真 DWG 头+伴随说明可过标准档
        fake = self.dir / "假图.dwg"
        fake.write_bytes(b"not a dwg" + b"\x00" * 8192)
        self._assert_below_standard(
            {"title": "图纸", "deliverable": "电气图纸"}, [str(fake)])
        real = self.dir / "配电柜.dwg"
        real.write_bytes(b"AC1032" + bytes(
            (i * 31 + 7) % 251 + 1 for i in range(200 * 1024)))
        note = self._write(
            "图纸说明.md",
            "# 图纸说明\n标题栏 图名：配电柜布置图 图号：E-003 "
            "设计：张三 审核：李四 比例 1:50 单位：mm 图层：电气层、标注层")
        r = quality.evaluate_task_output(
            {"title": "图纸", "deliverable": "电气图纸"},
            [str(real), note], "standard")
        self.assertTrue(r["passed"], (r["score"], r["issues"]))

    def test_fake_table_and_equal_chart(self):
        html_text = (
            '<html><head><style>@page{} counter(page)</style></head>'
            '<body><header class="cover"><h1>方案</h1></header>'
            '<nav class="toc"><ol><li>一</li><li>二</li><li>三</li>'
            "</ol></nav><h2>第一章</h2><h3>要点</h3>"
            "<p>2026年12月29日张伟提交方案，预算48600元，"
            "李娜2027年1月5日前复核，依据GB/T 8567-2006。</p>"
            "<table><tr><th>项目</th><th>金额</th></tr>"
            "<tr><td>甲</td><td>100</td></tr>"
            "<tr><td>甲</td><td>100</td></tr>"
            "<tr><td>甲</td><td>100</td></tr></table>"
            '<svg><rect width="100" height="20"/>'
            '<rect width="100" height="20"/>'
            '<rect width="100" height="20"/>'
            '<rect width="100" height="20"/></svg>'
            "<footer>页脚</footer></body></html>")
        path = self._write("假表方案.html", html_text)
        r = quality.evaluate_task_output(
            {"title": "方案文档", "deliverable": "方案文档"}, [path],
            "premium")
        self.assertFalse(r["passed"])
        table_check = next(c for c in r["checks"] if c["key"] == "tables")
        self.assertLessEqual(table_check["score"], 2)
        fig_check = next(c for c in r["checks"] if c["key"] == "figures")
        self.assertLessEqual(fig_check["score"], 2)


class CharterTierTest(unittest.TestCase):
    def test_parse_build_injection(self):
        c = charter.parse_charter({"name": "x", "quality_tier": "flagship"})
        self.assertEqual(c["quality_tier"], "flagship")
        built = charter.build_charter(c)
        self.assertEqual(built["quality_tier"], "flagship")
        self.assertEqual(built["quality_gate"]["threshold"], 92)
        self.assertIn("质量门禁", built["injection_text"])
        self.assertIn("旗舰", built["injection_text"])
        self.assertIn("92", built["injection_text"])

    def test_default_premium(self):
        c = charter.parse_charter({"name": "x"})
        self.assertEqual(c["quality_tier"], "premium")
        built = charter.build_charter(c)
        self.assertEqual(built["quality_gate"]["threshold"], 85)
        self.assertIn("高级", built["injection_text"])


class ReceiptGateFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "data")

    def _line(self, tier="premium"):
        c = charter.parse_charter({
            "name": "质量线", "goal": "交付高级方案文档给客户",
            "deliverable": "方案文档", "quality_tier": tier})
        return self.store.create_line(
            "质量线", charter=charter.build_charter(c))

    def test_receipt_quality_persisted_and_approve(self):
        line = self._line("flagship")
        task = tasks_mod.create_task(self.store, line["id"], "写建设方案",
                                     deliverable="方案文档")
        self.assertIsNone(task["quality"])  # 未回执未评估
        tasks_mod.manual_start(self.store, line["id"], task["id"])
        out = tasks_mod.task_artifacts_dir(
            self.store, line["id"], task["id"]) / "建设方案.html"
        quality.generate_sample_document(out)
        done = tasks_mod.submit_receipt(
            self.store, line["id"], task["id"], summary="方案完成",
            artifacts=[str(out)], manual=True)
        self.assertEqual(done["status"], "review")
        self.assertIsNotNone(done["quality"])
        self.assertEqual(done["quality"]["tier"], "flagship")
        self.assertEqual(done["quality"]["threshold"], 92)
        self.assertTrue(done["quality"]["passed"])
        # 落库可查（重新读取）
        again = tasks_mod.get_task(self.store, line["id"], task["id"])
        self.assertEqual(again["quality"]["score"],
                         done["quality"]["score"])
        approved = tasks_mod.review_task(self.store, line["id"], task["id"],
                                         True, "通过")
        self.assertEqual(approved["status"], "done")

    def test_below_threshold_cannot_approve_reject_keeps_quality(self):
        line = self._line("premium")
        task = tasks_mod.create_task(self.store, line["id"], "写报告",
                                     deliverable="报告文档")
        tasks_mod.manual_start(self.store, line["id"], task["id"])
        bad = tasks_mod.write_artifact(self.store, line["id"], task["id"],
                                       "报告.txt", "做完了。")
        receipt = tasks_mod.submit_receipt(
            self.store, line["id"], task["id"], summary="完成",
            artifacts=[bad], manual=True)
        self.assertFalse(receipt["quality"]["passed"])
        self.assertLess(receipt["quality"]["score"], 85)
        # 审查通过被门禁拦截，状态仍为 review
        with self.assertRaises(ValidationError) as ctx:
            tasks_mod.review_task(self.store, line["id"], task["id"],
                                  True, "通过")
        self.assertIn("质量门禁未达标", str(ctx.exception))
        self.assertEqual(
            tasks_mod.get_task(self.store, line["id"],
                               task["id"])["status"], "review")
        # 自学习已自动记录质量问题
        samples = learning.list_samples(self.store, line["id"])
        self.assertTrue(any(s["event"] == "quality_gate_failed"
                            for s in samples))
        # 打回不受门禁影响，评分保留
        rejected = tasks_mod.review_task(self.store, line["id"], task["id"],
                                         False, "质量不达标，整改")
        self.assertEqual(rejected["status"], "rejected")
        self.assertIsNotNone(rejected["quality"])
        self.assertFalse(rejected["quality"]["passed"])
        # 整改后重交：评分刷新达标，可审查通过，打回历史保留
        out = tasks_mod.task_artifacts_dir(
            self.store, line["id"], task["id"]) / "报告.html"
        quality.generate_sample_document(out, kind="report")
        again = tasks_mod.resubmit_receipt(
            self.store, line["id"], task["id"], summary="已整改",
            artifacts=[str(out)], manual=True)
        self.assertTrue(again["quality"]["passed"])
        self.assertEqual(again["review_history"][-1]["comment"],
                         "质量不达标，整改")
        approved = tasks_mod.review_task(self.store, line["id"], task["id"],
                                         True, "通过")
        self.assertEqual(approved["status"], "done")

    def test_no_charter_defaults_premium(self):
        line = self.store.create_line("无宪章线")
        self.assertEqual(
            tasks_mod.quality_tier_for_line(self.store, line["id"]),
            "premium")
        task = tasks_mod.create_task(self.store, line["id"], "写方案")
        tasks_mod.manual_start(self.store, line["id"], task["id"])
        receipt = tasks_mod.submit_receipt(
            self.store, line["id"], task["id"], summary="口头完成",
            artifacts=[], manual=True)
        self.assertEqual(receipt["quality"]["tier"], "premium")
        self.assertFalse(receipt["quality"]["passed"])
        with self.assertRaises(ValidationError):
            tasks_mod.review_task(self.store, line["id"], task["id"], True)

    def test_old_task_without_quality_compatible(self):
        line = self._line()
        task = tasks_mod.create_task(self.store, line["id"], "旧任务")
        # 模拟旧任务：直接进 review，无 quality 记录
        tasks_mod.set_task_status(self.store, line["id"], task["id"],
                                  "review")
        self.assertIsNone(
            tasks_mod.get_task(self.store, line["id"],
                               task["id"])["quality"])
        approved = tasks_mod.review_task(self.store, line["id"], task["id"],
                                         True, "旧任务放行")
        self.assertEqual(approved["status"], "done")

    def test_review_rechecks_hash_artifact_replaced(self):
        line = self._line("premium")
        task = tasks_mod.create_task(self.store, line["id"], "写建设方案",
                                     deliverable="方案文档")
        tasks_mod.manual_start(self.store, line["id"], task["id"])
        out = tasks_mod.task_artifacts_dir(
            self.store, line["id"], task["id"]) / "建设方案.html"
        quality.generate_sample_document(out)
        receipt = tasks_mod.submit_receipt(
            self.store, line["id"], task["id"], summary="方案完成",
            artifacts=[str(out)], manual=True)
        self.assertTrue(receipt["quality"]["passed"])
        self.assertTrue(receipt["quality"]["artifact_digest"])
        self.assertTrue(receipt["quality"]["artifacts"][0]["sha256"])
        # 回执后替换产物（哪怕换成另一份好文档）也不能按旧评分放行
        quality.generate_sample_document(out, kind="report")
        with self.assertRaises(ValidationError) as ctx:
            tasks_mod.review_task(self.store, line["id"], task["id"],
                                  True, "通过")
        self.assertIn("产物已变更", str(ctx.exception))
        self.assertEqual(
            tasks_mod.get_task(self.store, line["id"],
                               task["id"])["status"], "review")
        # 打回后重新提交回执（新产物重新评分绑定）才可通过
        tasks_mod.review_task(self.store, line["id"], task["id"],
                              False, "产物已变更，重新提交")
        again = tasks_mod.resubmit_receipt(
            self.store, line["id"], task["id"], summary="已重新提交",
            artifacts=[str(out)], manual=True)
        self.assertTrue(again["quality"]["passed"])
        approved = tasks_mod.review_task(self.store, line["id"], task["id"],
                                         True, "通过")
        self.assertEqual(approved["status"], "done")
        self.assertEqual(approved["review_history"][-1]["artifact_digest"],
                         again["quality"]["artifact_digest"])

    def test_review_recheck_catches_tampered_to_garbage(self):
        line = self._line("premium")
        task = tasks_mod.create_task(self.store, line["id"], "写方案",
                                     deliverable="方案文档")
        tasks_mod.manual_start(self.store, line["id"], task["id"])
        out = tasks_mod.task_artifacts_dir(
            self.store, line["id"], task["id"]) / "方案.html"
        quality.generate_sample_document(out)
        tasks_mod.submit_receipt(
            self.store, line["id"], task["id"], summary="完成",
            artifacts=[str(out)], manual=True)
        out.write_text("<html><body>做完了</body></html>",
                       encoding="utf-8")
        with self.assertRaises(ValidationError):
            tasks_mod.review_task(self.store, line["id"], task["id"],
                                  True, "通过")

    def test_quality_column_migration(self):
        line = self._line()
        with self.store.connect_line(line["id"]) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(tasks)")}
        self.assertIn("quality", cols)
        from app import store as store_mod
        self.assertIn("quality", store_mod._LINE_MIGRATIONS["tasks"])


class LearningAndCapabilitiesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "data")
        self.line = self.store.create_line("学习线")
        self.lid = self.line["id"]

    def test_record_quality_issues(self):
        bad = quality.evaluate_task_output({"title": "报告"}, [], "premium")
        sample = learning.record_quality_issues(
            self.store, self.lid, bad, role="production",
            task_id="t1", title="报告")
        self.assertIsNotNone(sample)
        self.assertEqual(sample["event"], "quality_gate_failed")
        self.assertEqual(sample["category"], "质量门禁未达标")
        rules = learning.list_rules(self.store, self.lid)
        self.assertTrue(any("质量门禁" in r["rule"] for r in rules))
        # 已达标不记录
        sample_path = Path(self.tmp.name) / "样品.html"
        quality.generate_sample_document(sample_path)
        good = quality.evaluate_task_output(
            {"title": "方案文档"}, [str(sample_path)], "premium")
        self.assertTrue(good["passed"])
        self.assertIsNone(learning.record_quality_issues(
            self.store, self.lid, good))

    def test_capabilities_quality_checklist(self):
        by_cat = {}
        for pack in capabilities.CATALOG:
            by_cat.setdefault(pack["category"], []).append(pack)
        for cat in ("docs", "software", "electrical", "mechanical",
                    "video"):
            for pack in by_cat[cat]:
                self.assertTrue(
                    any("质量门禁" in x for x in pack["checklist"]),
                    (cat, pack["id"]))
                self.assertTrue(
                    any("质量门禁" in x for x in
                        pack["skill_five"]["quality_checklist"]),
                    (cat, pack["id"]))

    def test_capabilities_five_parts_anti_gaming(self):
        # 五部分都注入抗刷分口径（不只是质量清单）
        markers = {
            "docs": "AI 味", "software": "无同行豁免",
            "electrical": "图元", "mechanical": "图元",
            "video": "cue", "procurement": "勾稽",
        }
        by_cat = {}
        for pack in capabilities.CATALOG:
            by_cat.setdefault(pack["category"], []).append(pack)
        for cat, marker in markers.items():
            for pack in by_cat[cat]:
                five = pack["skill_five"]
                joined = {k: " ".join(v) for k, v in five.items()}
                self.assertIn(marker, joined["professional_knowledge"],
                              (cat, pack["id"]))
                self.assertTrue(any(
                    marker in joined[k] or "质量门禁" in joined[k]
                    for k in ("tool_skills", "deliverable_template",
                              "quality_checklist", "pitfalls")),
                    (cat, pack["id"]))


if __name__ == "__main__":
    unittest.main()
