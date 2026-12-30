"""产出质量门禁：质量档位、交付物类型锁定、抗刷分规则评分、模板库。

用户要求（2026-12-29）：产出要高级、精美，不能是粗糙样品；审查通过
前必须过质量门禁，未达本线档位阈值不能放行。

专家对抗实测后（同日）修复刷分面，评分原则：
- 只查真实产物本体：HTML 注释/style/script/隐藏元素在评分前剥离，
  关键词藏进注释不计数；篇幅按去重段落计，重复与占位套话封顶。
- AI 味为规则检测（套话词表密度、句式/段落重复率、具体性指标：
  数字/日期/专名/来源密度），如实标注「规则检测，非 AI 判断」，
  扣分并给整改提示；不假装语义判断。
- 本体验证：视频解析 MP4 box（时长/音轨/分辨率/mdat）、字幕 cue
  数、封面图尺寸；图纸数 SVG 图元/DXF 实体，二进制 CAD 走专门
  路径（魔数/实体/伴随说明）；软件密钥扫描无同行豁免、测试证据
  结构化；数据查重复行/空值/合计勾稽。
- 交付物类型由任务 deliverable 锁定，改名/换类型交付低分封顶；
  评分绑定产物 SHA-256，审查时复评并核对哈希，产物被替换须重交。
- 短交付物（纪要/通知/清单等）用适配检查集，不逼灌水凑篇幅。
- 空模板只给显式占位骨架，占位检测拦截，不得过任何档。

文档模板库生成打印级 HTML（封面、目录、页眉页脚、页码 CSS、真实
结构表格、条形图），零新依赖，浏览器打印即可出 PDF。
"""
from __future__ import annotations

import csv
import hashlib
import html as _html
import io
import re
import struct
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path

QUALITY_SOURCE = ("规则评分（软件内置检查项，检查真实产物文件本体，"
                  "确定性计算；AI 味为规则检测，非 AI 判断）")
DEFAULT_TIER = "premium"

# ---------- 质量档位 ----------

QUALITY_TIERS = {
    "standard": {
        "key": "standard", "label": "标准", "threshold": 70,
        "description": "内部使用、草稿级交付：结构完整、无明显缺项即可",
        "cost_hint": "成本最低：一次成稿 + 规则自检，通常不返工",
    },
    "premium": {
        "key": "premium", "label": "高级", "threshold": 85,
        "description": "对客户交付的默认档：排版/结构/伴随文件齐全，"
                       "可直接发送",
        "cost_hint": "成本中等：可能多一轮整改返工，模型与时间约为"
                     "标准档的 1.5 倍",
    },
    "flagship": {
        "key": "flagship", "label": "旗舰", "threshold": 92,
        "description": "招投标、对外发布、收费产品级：细节全满，"
                       "经得起逐项挑刺",
        "cost_hint": "成本最高：多轮打磨与复核，模型与时间约为"
                     "标准档的 2-3 倍，派活前先确认预算",
    },
}
_TIER_ALIASES = {"标准": "standard", "高级": "premium", "旗舰": "flagship",
                 "std": "standard", "high": "premium", "top": "flagship"}


def normalize_tier(value, default=DEFAULT_TIER):
    """档位归一化：接受 standard/premium/flagship 与中文名；
    缺失或不合法时回落到 default（缺省高级档 premium）。"""
    if isinstance(value, dict):
        value = value.get("tier") or value.get("key") or ""
    key = str(value or "").strip().lower()
    if key in QUALITY_TIERS:
        return key
    if key in _TIER_ALIASES:
        return _TIER_ALIASES[key]
    return default if default in QUALITY_TIERS else DEFAULT_TIER


def tier_info(value):
    return dict(QUALITY_TIERS[normalize_tier(value)])


def quality_tiers():
    """档位清单（界面下拉/设置页用，含阈值与成本提示）。"""
    return [dict(QUALITY_TIERS[k])
            for k in ("standard", "premium", "flagship")]


# ---------- 交付物类型与质量标准 ----------

TYPE_STANDARDS = {
    "document": {
        "key": "document", "label": "文档",
        "standard": "标题层级分明、有目录或章节结构、表格有真实数据行、"
                    "页眉页脚与页码齐全、图表数值真实、无占位套话、"
                    "无 AI 套话堆砌、数字/日期/来源具体可核对；"
                    "纪要/通知等短交付物按短检查集评，不逼灌水",
        "checklist": ["封面与标题层级（H1/H2/H3）", "目录或章节编号",
                      "表格有表头与真实数据行", "页眉页脚与页码",
                      "图片/图表数值非全等、有图题",
                      "占位文字清零（待填入/此处插入等）",
                      "AI 味规则检测：套话密度/重复率/具体性达标",
                      "结论先行、篇幅（去重计）与任务匹配"],
    },
    "software": {
        "key": "software", "label": "软件",
        "standard": "有 README 使用说明、有结构化测试证据（用例+断言+"
                    "带数量的运行结果）、错误处理完整、无硬编码密钥"
                    "（注释写 example 不豁免）等安全敏感问题、代码结构清晰",
        "checklist": ["README：安装/运行/配置说明", "测试用例与结构化测试结果",
                      "异常与错误处理", "无硬编码密钥/危险函数",
                      "模块划分与命名规范", "版本与变更记录"],
    },
    "drawing": {
        "key": "drawing", "label": "图纸",
        "standard": "图元/实体数量真实（空 SVG/DXF 不过关）、标题栏完整"
                    "（图名/图号/设计/审核，须在图面可见文字中）、比例、"
                    "单位、图层规范；二进制 CAD 验魔数/实体并需伴随说明",
        "checklist": ["图元/实体计数达标（本体验证）",
                      "标题栏：图名/图号/设计/审核/日期", "比例标注（如 1:50）",
                      "单位标注（mm 等）", "图层命名规范",
                      "尺寸标注完整、位号唯一"],
    },
    "video": {
        "key": "video", "label": "视频",
        "standard": "成片容器真实（MP4 box 解析时长/音轨/分辨率，"
                    "零填充假视频不过关）、字幕 cue 数与覆盖达标、"
                    "封面图尺寸达标、码率与时长匹配",
        "checklist": ["成片 MP4/MOV，box 解析时长与音轨", "字幕 cue 数/时间轴校对",
                      "封面图尺寸达标（手机小图可读）", "分辨率/帧率符合平台",
                      "音画同步、首尾无黑帧", "手机压缩版另行导出"],
    },
    "data": {
        "key": "data", "label": "数据",
        "standard": "表头字段清晰、数据行去重后完整、空值率低、"
                    "合计勾稽一致、异常有清单、格式规范可追溯",
        "checklist": ["表头字段齐全且不重复", "数据行去重后与来源一致",
                      "空值率达标", "合计/勾稽校验通过",
                      "异常单独列清单", "每行可追溯到原始来源"],
    },
    "other": {
        "key": "other", "label": "其他",
        "standard": "产物真实存在且非空、格式魔数与扩展名一致、"
                    "回执说明清楚、命名规范",
        "checklist": ["产物落盘且非空", "扩展名与文件魔数一致",
                      "回执写明产物用途与自检结果", "文件命名可识别"],
    },
}
DELIVERABLE_TYPES = TYPE_STANDARDS

_DOC_EXT = {".docx", ".doc", ".pdf", ".md", ".markdown", ".html", ".htm",
            ".txt", ".rtf", ".odt", ".pptx", ".ppt", ".epub"}
_CODE_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs",
             ".c", ".h", ".cpp", ".hpp", ".cs", ".php", ".rb", ".swift",
             ".kt", ".sh", ".bat", ".ps1", ".vue", ".sql"}
_SOFTWARE_EXT = _CODE_EXT | {".exe", ".msi", ".apk", ".ipa", ".dmg",
                             ".jar", ".whl"}
_DRAWING_EXT = {".dxf", ".dwg", ".svg", ".step", ".stp", ".stl", ".iges",
                ".igs", ".skp", ".fcstd"}
_VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
_DATA_EXT = {".xlsx", ".xls", ".csv", ".tsv", ".parquet"}
_SUBTITLE_EXT = {".srt", ".vtt", ".ass", ".ssa"}
_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}


def deliverable_type_standards():
    return [dict(v) for v in TYPE_STANDARDS.values()]


def _task_text(task, keys=("title", "goal", "deliverable", "acceptance",
                           "summary")):
    if isinstance(task, dict):
        return " ".join(str(task.get(k) or "") for k in keys)
    return str(task or "")


def _artifact_paths(artifacts):
    """产物条目（路径字符串 / {"path": ...} / 目录）→ Path 列表。
    目录展开为其中的文件（软件包整包登记时用），上限防爆。"""
    paths = []
    for entry in artifacts or []:
        raw = entry.get("path") if isinstance(entry, dict) else entry
        if not raw:
            continue
        p = Path(str(raw))
        if p.is_dir():
            paths.extend(sorted(x for x in p.rglob("*")
                                if x.is_file())[:200])
        else:
            paths.append(p)
    return paths


# 类型锁定：任务 deliverable 写什么类型就按什么类型评，改名逃逸无效。
# 顺序即优先级：先排除易误判的复合词，再按强类型词匹配。
_LOCK_RULES = (
    ("document", ("使用说明书", "操作手册", "视频脚本", "口播稿", "字幕稿",
                  "会议纪要", "纪要", "通知", "公告")),
    ("video", ("短视频", "视频", "成片", "剪辑", "配音文件", "视频文件")),
    ("drawing", ("图纸", "原理图", "接线图", "机械图", "电气图", "工程图",
                 "平面图", "cad", "dxf", "dwg", "svg图", "三维模型",
                 "3d模型")),
    ("data", ("台账", "数据表", "数据文件", "报表数据", "清单表", "csv",
              "xlsx", "excel表", "数据库表")),
    ("software", ("软件", "程序", "代码", "app", "小程序", "系统开发",
                  "应用开发", "脚本开发", "固件", "plc程序", "网站开发",
                  "桌面应用", "手机应用")),
    ("document", ("报告", "方案", "文档", "标书", "招投标", "投标文件",
                  "合同", "报价", "文案", "文章", "说明书", "手册",
                  "清单", "函", "邮件", "备忘录", "研究笔记", "汇总")),
)


def locked_deliverable_type(task):
    """由任务 deliverable（或显式 deliverable_type）锁定交付物类型。
    deliverable 未写明类型时返回 None（回落到产物/任务文本识别）。"""
    if not isinstance(task, dict):
        return None
    explicit = str(task.get("deliverable_type") or
                   task.get("type") or "").strip().lower()
    if explicit in TYPE_STANDARDS:
        return explicit
    text = str(task.get("deliverable") or "").lower()
    if not text.strip():
        return None
    for key, words in _LOCK_RULES:
        if any(w in text for w in words):
            return key
    return None


def artifact_deliverable_types(artifacts):
    """仅按产物扩展名判断实际类型集合（伴随文件单独标注）。"""
    types = set()
    for p in _artifact_paths(artifacts):
        ext = p.suffix.lower()
        name = p.name.lower()
        if ext in _VIDEO_EXT:
            types.add("video")
        elif ext in _DRAWING_EXT:
            types.add("drawing")
        elif ext in _SOFTWARE_EXT:
            types.add("software")
        elif ext in _DATA_EXT:
            types.add("data")
        elif ext in _DOC_EXT:
            if "readme" not in name and "说明" not in p.name:
                types.add("document")
            else:
                types.add("document_companion")
        elif ext in _SUBTITLE_EXT:
            types.add("subtitle_companion")
        elif ext in _IMAGE_EXT:
            types.add("image_companion")
        else:
            types.add("other")
    return types


_TYPE_HINTS = (
    ("video", ("视频", "短视频", "成片", "剪辑", "配音", "字幕", "封面")),
    ("drawing", ("图纸", "cad", "原理图", "接线图", "机械图", "电气图",
                 "工程图", "平面图", "dxf", "dwg")),
    ("software", ("软件", "程序", "代码", "app", "应用开发", "脚本开发",
                  "系统开发", "小程序", "网站开发")),
    ("data", ("台账", "数据表", "excel", "表格数据", "清单表", "报表数据",
              "csv", "xlsx")),
    ("document", ("报告", "方案", "文档", "标书", "招投标", "合同", "报价",
                  "文案", "文章", "说明书", "手册", "纪要")),
)


def detect_deliverable_type(task=None, artifacts=None):
    """交付物类型：任务 deliverable 锁定优先；未锁定时产物扩展名投票
    + 任务文本提示（README 等伴随文档不会把软件包误判成文档）。"""
    locked = locked_deliverable_type(task)
    if locked:
        return locked
    votes = {k: 0.0 for k in TYPE_STANDARDS}
    for p in _artifact_paths(artifacts):
        ext = p.suffix.lower()
        name = p.name.lower()
        if ext in _VIDEO_EXT:
            votes["video"] += 5
        elif ext in _DRAWING_EXT:
            votes["drawing"] += 5
        elif ext in _SOFTWARE_EXT:
            votes["software"] += 4
        elif ext in _DATA_EXT:
            votes["data"] += 4
        elif ext in _DOC_EXT:
            votes["document"] += 1 if ("readme" in name or
                                       "说明" in p.name) else 3
        elif ext in _SUBTITLE_EXT:
            votes["video"] += 2
        elif ext in _IMAGE_EXT:
            votes["other"] += 1
    text = _task_text(task).lower()
    for key, words in _TYPE_HINTS:
        if any(w in text for w in words):
            votes[key] += 2
    best = max(votes, key=lambda k: votes[k])
    return best if votes[best] > 0 else "other"


# ---------- 文件读取 / 剥离隐藏内容 / 哈希 / 魔数 ----------

_TEXT_EXT = _DOC_EXT | _CODE_EXT | _DATA_EXT | _SUBTITLE_EXT | {
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".log", ".svg",
    ".dxf", ".xml", ".css", ".env"}
_MAX_READ = 2 * 1024 * 1024


def _decode(raw):
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def _zip_parts(path):
    """zip 类文档（docx/xlsx/pptx/odt）部件名清单，失败返回 []。"""
    try:
        with zipfile.ZipFile(path) as zf:
            return zf.namelist()[:300]
    except (zipfile.BadZipFile, OSError):
        return []


def _zip_xml_text(path, part_pred):
    """提取 zip 内指定 XML 部件的可见文字节点（w:t/a:t/t 等），
    不含 docProps 元数据——关键词藏元数据不计数。"""
    chunks = []
    try:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist()[:300]:
                if not part_pred(name):
                    continue
                try:
                    raw = zf.read(name)[:_MAX_READ]
                except (KeyError, RuntimeError, OSError):
                    continue
                xml = raw.decode("utf-8", "ignore")
                nodes = re.findall(
                    r"<(?:w:t|a:t|t|text:p|text:h)[^>]*>(.*?)</"
                    r"(?:w:t|a:t|t|text:p|text:h)>", xml, re.S)
                if nodes:
                    chunks.extend(_html.unescape(re.sub(r"<[^>]+>", "",
                                                        n))
                                  for n in nodes)
                else:
                    chunks.append(re.sub(r"<[^>]+>", " ", xml))
    except (zipfile.BadZipFile, OSError):
        return ""
    return "\n".join(chunks)


def _docx_pseudo_html(path):
    """docx → 伪 HTML（标题样式/表格结构保留），供文档检查复用。
    只取 word/document.xml 正文，页眉页脚部件仅作结构标记。"""
    parts = _zip_parts(path)
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml")[:_MAX_READ].decode(
                "utf-8", "ignore")
    except (KeyError, zipfile.BadZipFile, OSError, RuntimeError):
        return "", parts
    out = []
    # 表格先抽出，避免段落重复计入
    tables = re.findall(r"<w:tbl>.*?</w:tbl>", xml, re.S)
    body = re.sub(r"<w:tbl>.*?</w:tbl>", "\n", xml, flags=re.S)
    for para in re.findall(r"<w:p[ >].*?</w:p>", body, re.S):
        style = re.search(r'w:pStyle w:val="([^"]+)"', para)
        text = "".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", para, re.S))
        text = _html.unescape(text).strip()
        if not text:
            continue
        level = 0
        if style:
            m = re.search(r"[Hh]eading\s*([1-3])|标题\s*([1-3])",
                          style.group(1))
            if m:
                level = int(m.group(1) or m.group(2))
        if level:
            out.append(f"<h{level}>{_html.escape(text)}</h{level}>")
        else:
            out.append(f"<p>{_html.escape(text)}</p>")
    for tbl in tables:
        rows = []
        for tr in re.findall(r"<w:tr[ >].*?</w:tr>", tbl, re.S):
            cells = []
            for tc in re.findall(r"<w:tc>.*?</w:tc>", tr, re.S):
                cell = "".join(re.findall(r"<w:t[^>]*>(.*?)</w:t>", tc,
                                          re.S))
                cells.append(_html.escape(_html.unescape(cell).strip()))
            if cells:
                rows.append(cells)
        if rows:
            head = "".join(f"<th>{c}</th>" for c in rows[0])
            body_rows = "".join(
                "<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>"
                for r in rows[1:])
            out.append(f"<table><thead><tr>{head}</tr></thead>"
                       f"<tbody>{body_rows}</tbody></table>")
    if any(re.search(r"word/(header|footer)\d*\.xml", p) for p in parts):
        out.append("<footer>页脚</footer>")
    if any(p.startswith("word/media/") for p in parts):
        out.append('<img src="word/media">')
    return "\n".join(out), parts


def _pdf_text(path):
    """PDF 可见文字粗提取：只取 Tj/TJ 显示字符串，元数据不计数。"""
    try:
        raw = path.read_bytes()[:_MAX_READ]
    except OSError:
        return ""
    chunks = []
    for m in re.finditer(rb"\((?:\\.|[^()\\]){1,500}\)\s*Tj", raw):
        s = m.group(0)
        inner = s[1:s.rfind(b")")]
        chunks.append(_decode(inner.replace(b"\\(", b"(")
                              .replace(b"\\)", b")")))
    for m in re.finditer(rb"\[(.*?)\]\s*TJ", raw, re.S):
        parts = re.findall(rb"\((?:\\.|[^()\\])*\)", m.group(1))
        chunks.append("".join(_decode(p[1:-1]) for p in parts))
    return "\n".join(chunks)


def _read_text(path):
    ext = path.suffix.lower()
    if ext == ".docx":
        return _docx_pseudo_html(path)[0]
    if ext in (".xlsx", ".pptx", ".odt"):
        return _zip_xml_text(
            path, lambda n: n.endswith(".xml") and
            not n.startswith("docProps"))
    if ext == ".pdf":
        return _pdf_text(path)
    if ext not in _TEXT_EXT:
        return ""
    try:
        raw = path.read_bytes()[:_MAX_READ]
    except OSError:
        return ""
    return _decode(raw)


_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_SCRIPT_RE = re.compile(r"<script\b[^>]*>.*?</script\s*>", re.I | re.S)
_STYLE_RE = re.compile(r"<style\b[^>]*>(.*?)</style\s*>", re.I | re.S)
_HIDDEN_RE = re.compile(
    r"<(\w+)\b[^>]*(?:display\s*:\s*none|visibility\s*:\s*hidden|"
    r"font-size\s*:\s*0(?:px|pt)?\b|opacity\s*:\s*0\b|"
    r"color\s*:\s*transparent|hidden\b)[^>]*>.*?</\1\s*>", re.I | re.S)


def strip_hidden(raw):
    """剥离 HTML 注释/script/style/隐藏元素，返回 (可见标记, style 文本)。
    style 仅保留给页码 CSS 结构检查，style 里的词不计入内容。"""
    text = _COMMENT_RE.sub(" ", raw or "")
    text = _SCRIPT_RE.sub(" ", text)
    styles = "\n".join(_STYLE_RE.findall(text))
    text = _STYLE_RE.sub(" ", text)
    for _ in range(3):  # 嵌套隐藏元素多剥几轮
        stripped = _HIDDEN_RE.sub(" ", text)
        if stripped == text:
            break
        text = stripped
    text = re.sub(r"(?m)^\[//\]:\s*#.*$", " ", text)  # markdown 注释
    return text, styles


def _visible_plain(markup, exclude_blocks=True):
    """可见纯文本：去标签；可选排除目录/封面/表格（正文口径）。"""
    text = markup or ""
    if exclude_blocks:
        text = re.sub(r"<nav\b[^>]*class=[\"'][^\"']*toc[^\"']*[\"']"
                      r"[^>]*>.*?</nav\s*>", " ", text, flags=re.I | re.S)
        text = re.sub(r"<header\b[^>]*class=[\"'][^\"']*cover[^\"']*[\"']"
                      r"[^>]*>.*?</header\s*>", " ", text, flags=re.I | re.S)
        text = re.sub(r"<table\b[^>]*>.*?</table\s*>", " ", text,
                      flags=re.I | re.S)
    text = re.sub(r"<br\s*/?>|</p>|</li>|</h[1-6]>|</tr>|</div>|</section>",
                  "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = _html.unescape(text)
    text = re.sub(r"(?m)^\s*#{1,6}\s+", "", text)
    return re.sub(r"[ \t　]+", " ", text)


def _sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 256), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def artifact_hashes(paths):
    """产物哈希清单（审查复评绑定用）：相对名+大小+sha256。"""
    out = []
    for p in paths:
        if p.is_file():
            out.append({"name": p.name, "path": str(p),
                        "size": p.stat().st_size, "sha256": _sha256(p)})
        else:
            out.append({"name": p.name, "path": str(p), "size": None,
                        "sha256": None})
    return out


def _combined_digest(hashes):
    h = hashlib.sha256()
    for item in sorted(hashes, key=lambda x: x["path"]):
        h.update(f"{item['name']}\0{item['size']}\0{item['sha256']}\n"
                 .encode("utf-8"))
    return h.hexdigest()


def artifact_digest_for(artifacts):
    """产物清单 → 组合哈希（审查复评绑定用公开接口）。"""
    return _combined_digest(artifact_hashes(_artifact_paths(artifacts)))


def _sniff_mismatch(path):
    """扩展名 vs 文件魔数/本体结构核对，返回不一致说明或 None。
    改名逃逸（文本改 .mp4/.png/.docx 等）在此拦截。"""
    ext = path.suffix.lower()
    try:
        head = path.read_bytes()[:8192]
    except OSError:
        return "文件不可读"
    if not head:
        return "空文件"
    if ext == ".pdf" and not head.startswith(b"%PDF"):
        return "扩展名 .pdf 但无 %PDF 魔数"
    if ext == ".png" and not head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "扩展名 .png 但无 PNG 签名"
    if ext in (".jpg", ".jpeg") and not head.startswith(b"\xff\xd8"):
        return "扩展名 .jpg 但无 JPEG 魔数"
    if ext == ".gif" and not head.startswith((b"GIF87a", b"GIF89a")):
        return "扩展名 .gif 但无 GIF 魔数"
    if ext == ".webp" and not (head.startswith(b"RIFF") and
                               head[8:12] == b"WEBP"):
        return "扩展名 .webp 但无 RIFF/WEBP 魔数"
    if ext in (".mp4", ".mov", ".m4v") and head[4:8] != b"ftyp":
        return f"扩展名 {ext} 但无 ftyp box（非真实 MP4/MOV 容器）"
    if ext in (".webm", ".mkv") and \
            not head.startswith(b"\x1a\x45\xdf\xa3"):
        return f"扩展名 {ext} 但无 EBML 魔数"
    if ext == ".avi" and not (head.startswith(b"RIFF") and
                              head[8:12] == b"AVI "):
        return "扩展名 .avi 但无 RIFF/AVI 魔数"
    if ext in (".docx", ".xlsx", ".pptx", ".odt", ".jar", ".whl",
               ".apk", ".fcstd") and not head.startswith(b"PK\x03\x04"):
        return f"扩展名 {ext} 但不是 zip 容器"
    if ext == ".docx":
        parts = _zip_parts(path)
        if "word/document.xml" not in parts:
            return ".docx 缺 word/document.xml"
    if ext == ".xlsx":
        parts = _zip_parts(path)
        if not any(p.startswith("xl/worksheets/") for p in parts):
            return ".xlsx 缺 xl/worksheets 工作表"
    if ext == ".exe" and not head.startswith(b"MZ"):
        return "扩展名 .exe 但无 MZ 魔数"
    if ext == ".dwg" and not re.match(rb"AC1[0-9]{3}", head):
        return "扩展名 .dwg 但无 AC10xx 版本头"
    if ext in (".step", ".stp") and b"ISO-10303" not in head:
        return "扩展名 .step 但无 ISO-10303 头"
    if ext == ".svg":
        text = _decode(head).lower()
        if "<svg" not in text:
            return "扩展名 .svg 但无 <svg 根元素"
    if ext == ".dxf":
        text = _decode(head)
        if "SECTION" not in text and \
                not head.startswith(b"AutoCAD Binary DXF"):
            return "扩展名 .dxf 但无 SECTION 结构"
    if ext in _TEXT_EXT - {".docx", ".xlsx", ".pptx", ".odt", ".pdf"}:
        if b"\x00" in head:
            return f"扩展名 {ext} 但内容含二进制零字节"
    return None


class _Checks:
    def __init__(self):
        self.items = []
        self.caps = []      # [(上限, 原因)]
        self.metrics = {}

    def add(self, key, label, score, max_score, detail, suggestion=""):
        score = max(0, min(max_score, round(score)))
        self.items.append({
            "key": key, "label": label, "score": score, "max": max_score,
            "passed": score >= max_score, "detail": detail,
            "suggestion": suggestion})

    def cap(self, limit, reason):
        self.caps.append((limit, reason))

    @property
    def raw_score(self):
        return sum(c["score"] for c in self.items)

    @property
    def cap_limit(self):
        return min((c[0] for c in self.caps), default=100)

    @property
    def score(self):
        return min(self.raw_score, self.cap_limit)

    @property
    def issues(self):
        out = [f"{c['label']}：{c['detail']}"
               + (f"；建议：{c['suggestion']}" if c["suggestion"]
                  and not c["passed"] else "")
               for c in self.items if not c["passed"]]
        out.extend(f"抗刷分封顶 {limit} 分：{reason}"
                   for limit, reason in self.caps
                   if limit < self.raw_score)
        return out


def _existing(paths):
    return [p for p in paths if p.is_file()]


def _check_exists(checks, paths, max_score=10):
    exist = _existing(paths)
    nonempty = [p for p in exist if p.stat().st_size > 0]
    if nonempty:
        total = sum(p.stat().st_size for p in nonempty)
        checks.add("artifact_exists", "产物文件真实存在且非空", max_score,
                   max_score, f"{len(nonempty)} 个文件，共 {total} 字节")
    elif exist:
        checks.add("artifact_exists", "产物文件真实存在且非空",
                   max_score // 3, max_score, "产物文件为空文件",
                   "重新生成产物并确认内容落盘")
    else:
        checks.add("artifact_exists", "产物文件真实存在且非空", 0,
                   max_score, "登记的产物路径不存在",
                   "把产物写入本线 artifacts 目录并在回执登记真实路径")
    return exist


# ---------- AI 味规则检测（套话密度 / 重复率 / 具体性） ----------

# 套话词表：密度计分，单个出现不扣死，堆砌才扣分封顶。
_CLICHE_WORDS = (
    "综上所述", "总而言之", "值得注意的是", "不难发现", "显而易见",
    "至关重要", "不可或缺", "举足轻重", "意义重大", "具有重要意义",
    "深远影响", "广阔前景", "任重道远", "砥砺前行", "不忘初心",
    "牢记使命", "与时俱进", "保驾护航", "赋能", "闭环", "抓手",
    "底层逻辑", "生态体系", "协同创新", "全面提升", "显著提升",
    "大幅提升", "深入推进", "扎实推进", "稳步推进", "高质量发展",
    "有力支撑", "强有力", "助力", "腾飞", "方方面面", "层层落实",
    "压实责任", "形成合力", "最后一公里", "痛点", "颗粒度", "拉通",
    "对齐颗粒度", "打通壁垒", "多措并举", "齐抓共管", "真抓实干",
    "开拓创新", "锐意进取", "凝心聚力", "攻坚克难", "提质增效",
    "降本增效", "智能化转型", "数字化转型浪潮", "时代浪潮",
    "应运而生", "蓬勃发展", "日新月异", "突飞猛进", "前所未有",
    "毋庸置疑", "毫无疑问", "众所周知", "在当今社会", "随着科技的",
    "随着社会的", "随着时代的", "不断发展", "日益增长", "越来越重要",
    "扮演着重要角色", "发挥着重要作用", "提供了有力保障",
    "奠定了坚实基础", "迈出了坚实步伐", "开启了新篇章",
    "谱写新篇章", "再上新台阶", "取得显著成效", "成效显著",
    "全方位", "多维度", "深层次", "系统性推进", "统筹推进",
    "整体推进", "全面落实", "切实加强", "进一步加强", "进一步提升",
    "不断提升", "持续提升", "有效提升", "切实提升", "着力打造",
    "值得一提的是", "不可否认", "注入新动能", "注入强劲动力",
    "驶入快车道", "按下加速键", "绘就蓝图", "交出答卷", "彰显",
    "破局", "出圈", "领跑", "焕发新活力", "谱写华章",
    "精心打造", "倾力打造", "致力于", "旨在打造", "旨在为",
)
_CLICHE_PATTERNS = (
    r"随着[^，。；]{2,20}的(?:不断)?(?:发展|进步|推进)",
    r"不仅[^，。；]{2,30}，?而且",
    r"通过[^，。；]{2,30}，?实现(?:了)?[^，。；]{2,20}",
    r"为[^，。；]{2,20}提供(?:了)?(?:有力|坚实|重要)",
    r"在[^，。；]{2,16}的背景下",
    r"从[^，。；]{2,12}到[^，。；]{2,12}，?再到",
)

# 强占位：出现即封顶（空模板/未完成稿不得过任何档）
_PLACEHOLDER_PATTERNS = (
    r"待填入", r"待填写", r"待补充", r"待完善", r"此处插入", r"在此插入",
    r"此处填写", r"请在此", r"本节围绕", r"本章围绕", r"本节将围绕",
    r"占位符", r"lorem\s+ipsum", r"\bTODO\b", r"\bTBD\b", r"\bXXX+\b",
    r"【待[^】]{0,12}】", r"\{\{[^}]{1,40}\}\}", r"图表区\s*[:：]",
    r"待填真实数据", r"插入图表", r"插入图片", r"请输入", r"请填写",
    r"示例文本", r"样例文本", r"此处为[^，。]{0,8}内容",
    r"占位图", r"占位文字", r"占位内容", r"\blorem\b",
)
_PLACEHOLDER_RE = re.compile("|".join(_PLACEHOLDER_PATTERNS), re.I)

_TYPOS = ("帐号", "既使", "即然", "防碍", "松驰", "宣染", "再接再励",
          "一愁莫展", "迫不急待", "金壁辉煌", "谈笑风声", "自抱自弃",
          "走头无路", "穿流不息", "水笼头", "渡假", "重覆", "烦燥",
          "震憾", "精典", "决对", "做为", "以经", "因该", "在次")


def _norm_key(text):
    """段落/句子去重键：去空白标点、数字归一（换数字重复也算重复）。"""
    t = re.sub(r"\d+(?:\.\d+)?", "#", text or "")
    t = re.sub(r"[^\w#]+", "", t, flags=re.UNICODE)
    return t.lower()


def _exact_key(text):
    """数据行去重键：只归一空白/大小写，数字不同即不同行
    （发票号/金额不同是真实数据，不能按骨架误杀）。"""
    return re.sub(r"\s+", "", str(text or "")).lower()


def _paragraphs(plain):
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", plain or "")
             if len(re.sub(r"\s+", "", p)) >= 8]
    return paras


def _sentences(plain):
    parts = re.split(r"[。！？!?；;\n]+", plain or "")
    return [p.strip() for p in parts
            if len(re.sub(r"\s+", "", p)) >= 10]


def _shingles(text, n=6):
    t = _norm_key(text)
    return {t[i:i + n] for i in range(max(0, len(t) - n + 1))}


def analyze_ai_style(plain, extra_text=""):
    """AI 味规则检测（非 AI 判断）：套话密度、段落/句式重复率、
    具体性（数字/日期/专名/来源的唯一值密度）。
    plain 为正文（不含目录/封面/表格），extra_text 为表格文字
    （只计具体性，不计套话/重复）。返回指标 dict。"""
    body = plain or ""
    body_len = len(re.sub(r"\s+", "", body))
    paras = _paragraphs(body)
    # 段落去重（精确骨架 + 近似 shingle Jaccard）
    seen_keys = {}
    seen_shingles = []
    dedup_chars = 0
    dup_para_chars = 0
    for para in paras:
        key = _norm_key(para)
        plen = len(re.sub(r"\s+", "", para))
        is_dup = key in seen_keys and len(key) >= 12
        if not is_dup and len(key) >= 40 and len(seen_shingles) < 160:
            sh = _shingles(para)
            for prev in seen_shingles:
                if sh and prev and \
                        len(sh & prev) / max(1, len(sh | prev)) >= 0.72:
                    is_dup = True
                    break
            if not is_dup:
                seen_shingles.append(sh)
        if is_dup:
            dup_para_chars += plen
        else:
            seen_keys[key] = True
            dedup_chars += plen
    # 句子骨架重复
    sents = _sentences(body)
    sent_keys = Counter(_norm_key(s) for s in sents)
    sent_total = sum(len(re.sub(r"\s+", "", s)) for s in sents)
    sent_dup = sum(len(re.sub(r"\s+", "", s)) for s in sents
                   if sent_keys[_norm_key(s)] > 1)
    # 只计「超出首现」的重复量：同骨架 n 句，重复量按 (n-1)/n 折算
    sent_dup_excess = 0
    counted = Counter()
    for s in sents:
        k = _norm_key(s)
        counted[k] += 1
        if counted[k] > 1:
            sent_dup_excess += len(re.sub(r"\s+", "", s))
    repeat_ratio = 0.0
    if body_len:
        repeat_ratio = max(dup_para_chars, sent_dup_excess) / body_len
    repeat_ratio = min(1.0, repeat_ratio)
    # 套话密度（按去重篇幅计，重复套话不稀释）
    cliche_hits = []
    for word in _CLICHE_WORDS:
        n = body.count(word)
        if n:
            cliche_hits.extend([word] * n)
    for pattern in _CLICHE_PATTERNS:
        cliche_hits.extend(["句式套话"] * len(re.findall(pattern, body)))
    density_base = max(dedup_chars, 1)
    cliche_density = len(cliche_hits) * 1000 / density_base
    # 具体性：唯一具体值计数（同值重复不加分，防数字灌水）
    hay = body + "\n" + (extra_text or "")
    concrete = {}
    concrete["数字"] = set(re.findall(
        r"\d+(?:\.\d+)?\s*(?:%|元|万元|亿元|天|日|月|年|人|项|个|台|套|"
        r"件|次|分|小时|分钟|秒|mm|cm|m|km|kg|t|kW|V|A|页|条|处|倍)",
        hay))
    concrete["日期"] = set(re.findall(
        r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?|\d{4}年\d{1,2}月|"
        r"\d{1,2}月\d{1,2}日", hay))
    concrete["金额比例"] = set(re.findall(
        r"[¥￥]\s*\d[\d,]*(?:\.\d+)?|\d+(?:\.\d+)?\s*%|"
        r"\d[\d,]*(?:\.\d+)?\s*(?:元|万元|亿元)", hay))
    concrete["专名"] = set(re.findall(r"《[^》]{2,40}》", hay)) | set(
        re.findall(r"[\u4e00-\u9fff]{2,12}(?:有限公司|集团|委员会|"
                   r"管理局|研究所|研究院|大学|学院|医院|银行|"
                   r"财务部|采购部|工程部|技术部|市场部)", hay))
    concrete["来源标准"] = set(re.findall(
        r"(?:GB/T|GB|ISO|IEC|JGJ|DL/T|NB/T)\s*[\d./-]+|"
        r"https?://[^\s）)]+|来源\s*[:：][^\s，。；]{2,30}|"
        r"[A-Z]{2,}[-/]?\d{3,}", hay))
    concrete["编号"] = set(re.findall(
        r"(?:编号|图号|票号|单号|合同号|版本|V)\s*[:：]?\s*"
        r"[A-Za-z0-9][A-Za-z0-9.\-]{2,}", hay))
    # 每类封顶，防单一类灌水
    concrete_count = sum(min(len(v), 25) for v in concrete.values())
    concrete_categories = sum(1 for v in concrete.values() if v)
    concrete_density = concrete_count * 1000 / density_base
    return {
        "body_chars": body_len,
        "dedup_chars": dedup_chars,
        "paragraphs": len(paras),
        "repeat_ratio": round(repeat_ratio, 3),
        "cliche_hits": len(cliche_hits),
        "cliche_top": [w for w, _ in Counter(cliche_hits).most_common(5)],
        "cliche_density_per_1000": round(cliche_density, 2),
        "concrete_count": concrete_count,
        "concrete_categories": concrete_categories,
        "concrete_density_per_1000": round(concrete_density, 2),
        "concrete_by_kind": {k: len(v) for k, v in concrete.items()},
        "method": "规则检测（套话词表密度/段落句式重复率/具体性密度），"
                  "非 AI 判断",
    }


def _ai_style_checks(checks, plain, extra_text, weights, caps=True):
    """把 AI 味三指标落为检查项（weights=(套话,重复,具体性)）并封顶。"""
    m = analyze_ai_style(plain, extra_text)
    checks.metrics["ai_style"] = m
    w_cliche, w_repeat, w_concrete = weights
    d = m["cliche_density_per_1000"]
    if m["dedup_chars"] < 200:
        s_cliche = w_cliche // 2
    elif d <= 1.5:
        s_cliche = w_cliche
    elif d <= 3:
        s_cliche = round(w_cliche * 0.75)
    elif d <= 5:
        s_cliche = round(w_cliche * 0.5)
    elif d <= 8:
        s_cliche = round(w_cliche * 0.25)
    else:
        s_cliche = 0
    checks.add(
        "ai_cliche", "AI 味·套话密度（规则检测）", s_cliche, w_cliche,
        f"套话 {m['cliche_hits']} 处、密度 {d}/千字"
        + (f"，高频：{'、'.join(m['cliche_top'])}" if m["cliche_top"]
           else ""),
        "删套话换具体事实：谁、何时、多少、依据什么，逐句可核对")
    r = m["repeat_ratio"]
    if r <= 0.05:
        s_rep = w_repeat
    elif r <= 0.12:
        s_rep = round(w_repeat * 0.75)
    elif r <= 0.25:
        s_rep = round(w_repeat * 0.5)
    elif r <= 0.4:
        s_rep = round(w_repeat * 0.25)
    else:
        s_rep = 0
    checks.add(
        "ai_repetition", "AI 味·段落/句式重复率（规则检测）", s_rep,
        w_repeat, f"重复占比 {r:.0%}（篇幅按去重段落 {m['dedup_chars']} 字计）",
        "删重复段落/句式，每节写本节独有的事实、数据与结论")
    cd = m["concrete_density_per_1000"]
    cats = m["concrete_categories"]
    if cd >= 6 and cats >= 3:
        s_con = w_concrete
    elif cd >= 4 and cats >= 2:
        s_con = round(w_concrete * 0.8)
    elif cd >= 2.5:
        s_con = round(w_concrete * 0.6)
    elif cd >= 1.2:
        s_con = round(w_concrete * 0.4)
    elif m["concrete_count"] >= 2:
        s_con = round(w_concrete * 0.2)
    else:
        s_con = 0
    checks.add(
        "specificity", "具体性·数字/日期/专名/来源（规则检测）", s_con,
        w_concrete,
        f"唯一具体值 {m['concrete_count']} 个（{cats} 类）、"
        f"密度 {cd}/千字",
        "补可核对的具体值：金额/数量/日期/责任人/标准编号/来源出处")
    if caps:
        if r > 0.5:
            checks.cap(49, f"段落/句式重复占比 {r:.0%}，疑似复制灌水")
        elif r > 0.3:
            checks.cap(69, f"段落/句式重复占比 {r:.0%} 过高")
        elif r > 0.18:
            checks.cap(84, f"段落/句式重复占比 {r:.0%} 偏高")
        if d > 12 and m["dedup_chars"] >= 300:
            checks.cap(69, f"AI 套话密度 {d}/千字过高")
        elif d > 7 and m["dedup_chars"] >= 300:
            checks.cap(84, f"AI 套话密度 {d}/千字偏高")
        if m["dedup_chars"] >= 1200 and m["concrete_count"] < 3:
            checks.cap(69, "长文几乎无数字/日期/专名/来源，空话堆砌")
    return m


def _placeholder_hits(text):
    return _PLACEHOLDER_RE.findall(text or "")


def _placeholder_cap(checks, text):
    hits = _placeholder_hits(text)
    if len(hits) >= 4:
        checks.cap(49, f"占位套话 {len(hits)} 处"
                       f"（{'、'.join(dict.fromkeys(hits))[:60]}），"
                       "空模板/未完成稿不得过任何档")
    elif hits:
        checks.cap(69, f"占位套话 {len(hits)} 处"
                       f"（{'、'.join(dict.fromkeys(hits))[:60]}），"
                       "填实或删除后再交付")
    return hits


# ---------- 表格 / 图表真实性 ----------

def _parse_html_tables(markup):
    tables = []
    for tbl in re.findall(r"<table\b[^>]*>(.*?)</table\s*>", markup or "",
                          re.I | re.S):
        rows = []
        for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr\s*>", tbl, re.I | re.S):
            cells = re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]\s*>", tr,
                               re.I | re.S)
            cells = [_visible_plain(c, exclude_blocks=False).strip()
                     for c in cells]
            if cells:
                rows.append(cells)
        if rows:
            tables.append(rows)
    return tables


def _parse_md_tables(text):
    tables, current = [], []
    for line in (text or "").splitlines():
        if re.match(r"^\s*\|.*\|\s*$", line):
            if re.match(r"^\s*\|[\s:|-]+\|\s*$", line):
                continue
            current.append([c.strip() for c in
                            line.strip().strip("|").split("|")])
        else:
            if len(current) >= 2:
                tables.append(current)
            current = []
    if len(current) >= 2:
        tables.append(current)
    return tables


def _table_realness(tables):
    """真实数据表判定：表头 + ≥2 行不重复数据、空值率低、数值/内容
    有变化。全等数值/复制行/只有表头的假表不算。"""
    real = 0
    details = []
    for rows in tables:
        if len(rows) < 3:  # 表头 + 至少 2 数据行
            details.append("行数不足")
            continue
        header, data = rows[0], rows[1:]
        if len(header) < 2 or sum(1 for c in header if c) < 2:
            details.append("表头不完整")
            continue
        norm_rows = [tuple(_exact_key(c) for c in r) for r in data]
        unique = len(set(norm_rows))
        cells = [c for r in data for c in r]
        empty_ratio = (sum(1 for c in cells if not c.strip()) /
                       max(1, len(cells)))
        values = [c.strip() for c in cells if c.strip()]
        varied = len(set(values)) >= max(3, len(values) // 3)
        if unique < 2 or unique < len(data) * 0.6:
            details.append("数据行重复")
        elif empty_ratio > 0.4:
            details.append("空值过多")
        elif not varied:
            details.append("数值全等/内容无变化")
        else:
            real += 1
    return real, details


def _figure_realness(markup):
    """图表真实性：img 须有 src；SVG 须有图元且数值/尺寸有变化；
    空 svg/canvas/只提图名不算。"""
    real = 0
    fake = 0
    for img in re.findall(r"<img\b[^>]*>", markup or "", re.I):
        src = re.search(r"src\s*=\s*[\"']([^\"']+)[\"']", img, re.I)
        if src and len(src.group(1).strip()) >= 4:
            real += 1
        else:
            fake += 1
    real += len(re.findall(r"!\[[^\]]*\]\([^)]{4,}\)", markup or ""))
    for svg in re.findall(r"<svg\b[^>]*>(.*?)</svg\s*>", markup or "",
                          re.I | re.S):
        elems = re.findall(
            r"<(?:rect|circle|ellipse|line|polyline|polygon|path|text|"
            r"use)\b", svg, re.I)
        widths = [float(x) for x in re.findall(
            r"<rect\b[^>]*\bwidth\s*=\s*[\"']([\d.]+)", svg, re.I)]
        heights = [float(x) for x in re.findall(
            r"<rect\b[^>]*\bheight\s*=\s*[\"']([\d.]+)", svg, re.I)]
        nums = set(re.findall(r">\s*(\d+(?:\.\d+)?)\s*<", svg))
        varied = len(set(widths)) >= 2 or len(set(heights)) >= 2 or \
            len(nums) >= 3
        if len(elems) >= 4 and varied:
            real += 1
        elif elems:
            fake += 1
    return real, fake


# ---------- 文档评分（长文 / 短交付物 / 五类结构适配） ----------

_SHORT_KINDS = (
    ("memo", ("会议纪要", "纪要", "备忘录")),
    ("notice", ("通知", "公告", "邀请函", "邀请")),
    ("email", ("邮件", "信函", "函件")),
    ("list", ("清单", "列表")),
    ("short", ("文案", "短文", "便条", "证明", "收据", "申请书")),
)
_DOC_KINDS = (
    ("tender", ("招投标", "投标", "招标", "标书")),
    ("quotation", ("报价",)),
    ("contract", ("合同", "协议")),
    ("report", ("报告", "调研", "研究")),
    ("proposal", ("方案", "建议书", "计划书")),
)


def document_subclass(task, text=""):
    """文档子类：先看任务 deliverable/title，再看正文标题词。
    返回 memo/notice/email/list/short/tender/quotation/contract/
    report/proposal/general。"""
    task_text = _task_text(task, ("deliverable", "title"))
    for key, words in _SHORT_KINDS:
        if any(w in task_text for w in words):
            return key
    for key, words in _DOC_KINDS:
        if any(w in task_text for w in words):
            return key
    head = (text or "")[:600]
    for key, words in _SHORT_KINDS:
        if any(w in head for w in words):
            return key
    return "general"


def _doc_source(paths):
    """文档产物 → (可见标记, style 文本, 全文可见纯文本)。
    注释/script/style/隐藏元素已剥离。"""
    docs = [p for p in _existing(paths)
            if p.suffix.lower() in _DOC_EXT] or _existing(paths)
    markups, styles = [], []
    for p in docs:
        raw = _read_text(p)
        visible, style = strip_hidden(raw)
        markups.append(visible)
        styles.append(style)
    markup = "\n".join(markups)
    plain_all = _visible_plain(markup, exclude_blocks=False)
    return markup, "\n".join(styles), plain_all


def _eval_document_short(paths, checks, subclass, markup, plain_all):
    """短交付物检查集：纪要/通知/清单/邮件按要素评，不要求目录/页码/
    图表/长篇幅；具体性与行动项权重高。"""
    _check_exists(checks, paths, 10)
    body = _visible_plain(markup)
    tables = _parse_html_tables(markup) + _parse_md_tables(markup)
    table_text = " ".join(c for t in tables for r in t for c in r)
    if tables and subclass == "list":
        body = body + "\n" + table_text
    headings = len(re.findall(r"<h[1-3][\s>]", markup, re.I)) + \
        len(re.findall(r"(?m)^#{1,3}\s+\S", markup))
    labels = [w for w in ("时间", "地点", "参会", "出席", "决议", "决定",
                          "待办", "行动项", "负责人", "期限", "主题",
                          "收件人", "事项", "联系人", "落款", "议题",
                          "结论", "清单") if w in plain_all]
    if headings >= 1 and len(labels) >= 3:
        s, d = 15, f"标题+要素标签 {len(labels)} 类（{'、'.join(labels[:6])}）"
    elif headings >= 1 or len(labels) >= 2:
        s, d = 10, f"标题 {headings} 个、要素标签 {len(labels)} 类，偏少"
    elif labels:
        s, d = 5, "仅有少量要素标签，无标题"
    else:
        s, d = 0, "无标题、无要素结构"
    checks.add("structure", "标题与要素结构（短交付物）", s, 15, d,
               "标题 + 时间/参会/决议/待办等要素分段，一眼可查")

    element_rules = {
        "memo": [("时间/日期", r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}|\d{1,2}月\d{1,2}日"),
                 ("参会人", r"参会|出席|参加人员"),
                 ("决议/结论", r"决议|决定|结论|议定"),
                 ("待办/行动项", r"待办|行动项|下一步|跟进")],
        "notice": [("通知对象/事项", r"通知|公告|事项|事由"),
                   ("时间", r"\d{4}[-/年]\d{1,2}|\d{1,2}月\d{1,2}日|\d{1,2}:\d{2}"),
                   ("地点/方式", r"地点|会议室|线上|地址|方式"),
                   ("联系人/落款", r"联系人|电话|落款|特此通知|发布")],
        "email": [("主题/称呼", r"主题|您好|你好|尊敬的"),
                  ("事项正文", r"关于|事宜|请|确认"),
                  ("时间/期限", r"\d{4}[-/年]\d{1,2}|\d{1,2}月\d{1,2}日|前"),
                  ("落款", r"此致|敬礼|落款|顺祝")],
        "list": [("清单条目", r"(?m)^\s*(?:[-*•]|\d+[.、)])\s+\S"),
                 ("数量/规格", r"\d+\s*(?:个|件|台|套|项|元|kg|mm)"),
                 ("状态/责任", r"状态|负责人|完成|待办|备注"),
                 ("日期", r"\d{4}[-/年]\d{1,2}|\d{1,2}月\d{1,2}日")],
        "short": [("主题明确", r"关于|主题|标题"),
                  ("时间", r"\d{4}[-/年]\d{1,2}|\d{1,2}月\d{1,2}日"),
                  ("具体事项", r"\d+\s*(?:元|个|件|项|天|%)"),
                  ("落款/联系", r"落款|联系人|电话|此致|申请人")],
    }
    rules = element_rules.get(subclass, element_rules["short"])
    hit = [name for name, pat in rules if re.search(pat, plain_all)]
    s = round(20 * len(hit) / len(rules))
    checks.add("key_elements", "关键要素齐全度（短交付物）", s, 20,
               f"命中要素：{'、'.join(hit) if hit else '无'}"
               f"（{len(hit)}/{len(rules)}）",
               "补齐该类交付物要素（时间/人物/决议/期限等），不靠灌水凑字数")

    owners = len(re.findall(r"负责人\s*[:：]?\s*[\u4e00-\u9fff]{2,4}|"
                            r"[\u4e00-\u9fff]{2,3}(?:负责|跟进|提交|完成)",
                            plain_all))
    deadlines = len(re.findall(
        r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?\s*前|"
        r"\d{1,2}月\d{1,2}日\s*前|截止|期限", plain_all))
    if owners >= 2 and deadlines >= 2:
        s = 15
    elif owners >= 1 and deadlines >= 1:
        s = 11
    elif owners or deadlines:
        s = 6
    else:
        s = 0
    checks.add("actionability", "责任人与期限", s, 15,
               f"责任人痕迹 {owners} 处、期限 {deadlines} 处",
               "每条待办写清谁负责、何时完成，可直接跟踪")

    m = _ai_style_checks(checks, body, table_text, (5, 5, 15))
    dedup = m["dedup_chars"]
    if 250 <= dedup <= 1800:
        s = 10
    elif 150 <= dedup < 250 or 1800 < dedup <= 3000:
        s = 7
    elif 80 <= dedup < 150:
        s = 4
    elif dedup > 0:
        s = 2
    else:
        s = 0
    checks.add("length_fit", "篇幅适配（去重计，不逼灌水）", s, 10,
               f"去重正文约 {dedup} 字",
               "短交付物 250-1800 字为宜，要素齐全比篇幅长更重要")
    hits = _placeholder_hits(plain_all)
    typos = [w for w in _TYPOS if w in plain_all]
    s = max(0, 5 - 2 * len(typos) - (5 if hits else 0))
    checks.add("typos", "错别字/占位文字", s, 5,
               ("占位：" + "、".join(dict.fromkeys(hits))) if hits else
               ("疑似错别字：" + "、".join(typos[:5])) if typos else
               "未检出常见错别字与占位文字",
               "修正错别字，删占位文字再交付")
    _placeholder_cap(checks, plain_all)
    checks.metrics["subclass"] = subclass


def _eval_document(paths, checks, task=None):
    markup, styles, plain_all = _doc_source(paths)
    subclass = document_subclass(task, plain_all)
    # 名为文案/清单但实际交了长文档：按长文检查集评，不用短集误杀
    if subclass in ("memo", "notice", "email", "list", "short") and \
            len(re.sub(r"\s+", "", plain_all)) > 2200:
        subclass = "general"
        for key, words in _DOC_KINDS:
            if any(w in plain_all[:800] for w in words):
                subclass = key
                break
    checks.metrics["subclass"] = subclass
    if subclass in ("memo", "notice", "email", "list", "short"):
        _eval_document_short(paths, checks, subclass, markup, plain_all)
        return
    _check_exists(checks, paths, 8)
    body = _visible_plain(markup)  # 正文口径：不含目录/封面/表格
    tables = _parse_html_tables(markup) + _parse_md_tables(markup)
    table_text = " ".join(c for t in tables for r in t for c in r)

    levels = set()
    for tag in ("h1", "h2", "h3"):
        if re.search(rf"<{tag}[\s>]", markup, re.I):
            levels.add(tag)
    levels |= {f"h{len(m.group(1))}" for m in
               re.finditer(r"(?m)^(#{1,3})\s+\S", markup)}
    headings = len(re.findall(r"<h[1-3][\s>]", markup, re.I)) + \
        len(re.findall(r"(?m)^#{1,3}\s+\S", markup))
    chapter_lines = len(re.findall(
        r"(?m)^\s*(?:第[一二三四五六七八九十\d]+[章节篇条]|"
        r"[一二三四五六七八九十]+、)", plain_all))
    if len(levels) >= 3 and headings >= 4:
        s, d = 10, f"标题层级 {len(levels)} 级、标题 {headings} 个"
    elif len(levels) >= 2 or headings >= 4 or chapter_lines >= 3:
        s, d = 7, f"标题层级 {len(levels)} 级、标题 {headings} 个，层级偏少"
    elif headings >= 1 or chapter_lines >= 1:
        s, d = 4, "只有一个标题层级，无结构"
    else:
        s, d = 0, "未检出标题层级（H1/H2/H3 或章节标题）"
    checks.add("headings", "标题层级", s, 10, d,
               "用 H1 标题 + H2 章 + H3 节三级结构，或内置高级排版模板")

    toc_items = 0
    toc_match = re.search(r"<nav\b[^>]*class=[\"'][^\"']*toc[^\"']*[\"']"
                          r"[^>]*>(.*?)</nav\s*>", markup, re.I | re.S)
    if toc_match:
        toc_items = len(re.findall(r"<li\b", toc_match.group(1), re.I))
    has_toc_word = bool(re.search(r"(?m)^\s*目录\s*$|<h[1-3][^>]*>\s*目录",
                                  markup))
    if toc_items >= 3 or (has_toc_word and headings >= 4):
        s, d = 8, f"有目录（{max(toc_items, headings)} 项）且章节对应"
    elif chapter_lines >= 3 or headings >= 5:
        s, d = 6, "有章节结构但无目录"
    elif headings >= 2 or chapter_lines >= 1:
        s, d = 3, "仅有少量章节，无目录"
    else:
        s, d = 0, "无目录、无章节结构，像一整块文字"
    checks.add("toc_structure", "目录/章节结构", s, 8, d,
               "加目录页并按章编号，读者能快速定位")

    real_tables, table_issues = _table_realness(tables)
    if real_tables >= 2:
        s, d = 10, f"真实数据表 {real_tables} 个（表头+不重复数据行）"
    elif real_tables == 1:
        s, d = 8, "真实数据表 1 个"
    elif tables:
        s, d = 2, f"有表格外壳但非真实数据表（{'、'.join(table_issues)}）"
    elif re.search(r"表\s*\d|表格", plain_all):
        s, d = 1, "提到表格但未检出真实表格结构"
    else:
        s, d = 0, "无表格，关键数据全靠文字叙述"
    checks.add("tables", "表格（真实数据行）", s, 10, d,
               "表格须有表头+至少2行不重复真实数据，数值有变化")

    page_marks = []
    if re.search(r"@page", styles) and re.search(r"counter\(\s*page",
                                                 styles):
        page_marks.append("页码 CSS（@page+counter）")
    if re.search(r"<header\b|<footer\b", markup, re.I):
        page_marks.append("页眉/页脚元素")
    s = 6 if len(page_marks) >= 2 else 3 if page_marks else 0
    checks.add("page_marks", "页码/页眉页脚", s, 6,
               "、".join(page_marks) if page_marks
               else "无页码 CSS、无页眉页脚元素（正文写「页码」不计数）",
               "加页眉（文档名）+ 页脚页码，打印成册不乱序")

    real_figs, fake_figs = _figure_realness(markup)
    if subclass in ("contract", "quotation") and real_tables >= 1:
        s, d = 8, f"{subclass} 以真实明细/条款表替代图表（表 {real_tables} 个）"
    elif subclass == "tender" and real_tables >= 2:
        s, d = 8, f"招投标以响应矩阵等真实结构表替代图表（表 {real_tables} 个）"
    elif real_figs >= 1:
        s, d = 8, f"真实图片/图表 {real_figs} 处（数值有变化）"
    elif fake_figs:
        s, d = 2, "有图片/图表外壳但无真实数据（空 SVG/无 src/数值全等）"
    elif re.search(r"图\s*\d|图表|示意图", plain_all):
        s, d = 1, "提到图但未检出真实图片/图表元素"
    else:
        s, d = 0, "无图片/图表，纯文字"
    checks.add("figures", "图片/图表（数值真实）", s, 8, d,
               "关键数据配条形图/示意图，数值须真实且有变化并加图题")

    m = _ai_style_checks(checks, body, table_text, (8, 8, 12))
    dedup = m["dedup_chars"]
    length_full = {"quotation": 600, "contract": 1200, "tender": 1800,
                   "report": 2200, "proposal": 2200}.get(subclass, 2200)
    if dedup >= length_full:
        s = 12
    elif dedup >= length_full * 0.65:
        s = 10
    elif dedup >= length_full * 0.4:
        s = 8
    elif dedup >= 300:
        s = 5
    elif dedup > 0:
        s = 2
    else:
        s = 0
    checks.add("length", "篇幅充实度（去重段落计）", s, 12,
               f"去重正文约 {dedup} 字（{subclass} 满分线 {length_full} 字）",
               "补齐背景、方案细节、风险与结论；复制段落不计篇幅")

    hits = _placeholder_hits(plain_all)
    typos = [w for w in _TYPOS if w in plain_all]
    s = max(0, 6 - 2 * len(typos) - (6 if hits else 0))
    checks.add("typos", "错别字/占位文字", s, 6,
               ("占位：" + "、".join(dict.fromkeys(hits))[:80]) if hits
               else ("疑似错别字：" + "、".join(typos[:5])) if typos
               else "未检出常见错别字与占位文字",
               "逐个修正疑似错别字，删掉占位文字再交付")
    _placeholder_cap(checks, plain_all)

    # 排版与子类真实结构
    has_cover = bool(re.search(r"class=[\"'][^\"']*cover", markup, re.I))
    has_conclusion = bool(re.search(
        r"<h[1-3][^>]*>[^<]*(?:结论|总结|执行摘要|下一步)", markup))
    kind_marks = {
        "tender": [("响应矩阵", "响应矩阵"), ("偏离表", "偏离"),
                   ("资质清单", "资质"), ("签章", "签章|盖章")],
        "quotation": [("报价明细", "明细"), ("合计", "合计|总计"),
                      ("大写金额", "大写"), ("付款条件", "付款"),
                      ("有效期", "有效期")],
        "contract": [("条款编号", r"第[一二三四五六七八九十\d]+条"),
                     ("甲乙双方", "甲方"), ("违约责任", "违约"),
                     ("签章", "签章|盖章|签字"), ("金额大写", "大写")],
        "report": [("执行摘要/结论", "执行摘要|结论"), ("来源", "来源|参考"),
                   ("方法", "方法|样本|口径")],
        "proposal": [("实施计划", "实施计划|里程碑"), ("预算", "预算"),
                     ("风险", "风险")],
        "general": [("结论", "结论|总结"), ("附录/来源", "附录|来源|参考")],
    }
    marks = kind_marks.get(subclass, kind_marks["general"])
    hit_marks = [name for name, pat in marks if re.search(pat, plain_all)]
    ratio = len(hit_marks) / max(1, len(marks))
    s = round(4 * ratio) if (has_cover or ratio >= 0.5) else \
        round(2 * ratio)
    checks.add("layout_kind", f"排版与{subclass}真实结构", s, 4,
               f"封面={'有' if has_cover else '无'}；结构命中 "
               f"{'、'.join(hit_marks) if hit_marks else '无'}"
               f"（{len(hit_marks)}/{len(marks)}）",
               "按子类补真实结构：招投标响应矩阵/报价大小写/合同签章等")
    # 子类关键结构缺失封顶（不得过高级档）
    if subclass == "tender" and "响应矩阵" not in plain_all:
        checks.cap(84, "招投标文件缺响应矩阵")
    if subclass == "quotation" and "大写" not in plain_all:
        checks.cap(84, "报价文件缺金额大写")
    if subclass == "contract" and not re.search(r"签章|盖章|签字",
                                                plain_all):
        checks.cap(84, "合同缺签章页")
    if subclass == "report" and not re.search(r"来源|参考", plain_all):
        checks.cap(84, "报告缺来源/参考清单")


# ---------- 软件评分（密钥无豁免 / 测试证据结构化） ----------

_SECRET_VALUE_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|api[_-]?key|secret(?:[_-]?key)?|"
    r"access[_-]?token|auth[_-]?token|private[_-]?key)\b"
    r"\s*[:=]\s*['\"]([^'\"]{6,})['\"]")
_TOKEN_PATTERNS = (
    (r"\bsk-[A-Za-z0-9_\-]{16,}", "疑似 OpenAI 风格密钥 sk-…"),
    (r"\bAKIA[0-9A-Z]{16}\b", "疑似 AWS Access Key"),
    (r"\bgh[pousr]_[A-Za-z0-9]{20,}", "疑似 GitHub Token"),
    (r"\bxox[baprs]-[A-Za-z0-9\-]{10,}", "疑似 Slack Token"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "私钥写进了产物"),
    (r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\."
     r"[A-Za-z0-9_\-]{6,}", "疑似 JWT 令牌"),
)
_DANGER_PATTERNS = (
    (r"\beval\s*\(", "使用 eval()"),
    (r"\bexec\s*\(", "使用 exec()"),
    (r"shell\s*=\s*True", "subprocess shell=True"),
    (r"os\.system\s*\(", "使用 os.system()"),
    (r"rm\s+-rf\s+/", "危险删除命令 rm -rf /"),
    (r"(?i)\bdrop\s+table\b", "DROP TABLE 语句"),
    (r"pickle\.loads?\s*\(", "pickle 反序列化不可信数据"),
)
# 只有「值本身」是占位符才不算密钥；同行注释写 example/placeholder
# 不豁免真实值（专家实测刷分面）。
_PLACEHOLDER_VALUE_RE = re.compile(
    r"(?i)^(your[-_].*|example.*|placeholder.*|changeme.*|x{4,}.*|"
    r"\*{4,}.*|<[^>]+>|\$\{[^}]+\}|test[-_]?key.*|dummy.*|fake.*|"
    r"sample[-_]?key.*)$")


def _scan_secrets(text):
    hits = []
    for m in _SECRET_VALUE_RE.finditer(text or ""):
        value = m.group(2).strip()
        if _PLACEHOLDER_VALUE_RE.match(value):
            continue
        hits.append(f"硬编码{m.group(1)}（值已脱敏不回显）")
        break
    for pattern, label in _TOKEN_PATTERNS:
        if re.search(pattern, text or ""):
            hits.append(label)
    return hits


def _test_evidence(text, test_text):
    """结构化测试证据：用例数/断言数 + 带数量的运行结果。
    只写「测试通过/pytest」字样几乎不给分。"""
    cases = len(re.findall(
        r"^\s*(?:async\s+)?def\s+test_\w+|"
        r"\b(?:it|test|describe)\s*\(\s*['\"]|@Test\b|"
        r"^func\s+Test\w+", test_text or "", re.M))
    asserts = len(re.findall(
        r"\bassert\b|assertEqual|assertTrue|assertFalse|assertRaises|"
        r"expect\s*\(|\.should\b|require\.", test_text or ""))
    result = None
    patterns = (
        r"(\d+)\s+passed", r"Ran\s+(\d+)\s+tests?\b[^.]*\bOK\b",
        r"Tests?:\s*(\d+)\s+passed", r"(\d+)\s+passing",
        r"通过\s*(\d+)\s*(?:个)?(?:测试|用例)",
        r"测试结果\s*[:：][^\n]{0,40}?(\d+)\s*/\s*(\d+)",
        r"tests=\"(\d+)\"[^>]*failures=\"0\"",
    )
    for pat in patterns:
        m = re.search(pat, text or "", re.I)
        if m:
            result = int(m.group(1))
            break
    return cases, asserts, result


def _eval_software(paths, checks, task=None):
    exist = _check_exists(checks, paths, 10)
    text_by_path = {p: strip_hidden(_read_text(p))[0] for p in exist}
    text = "\n".join(text_by_path.values())
    code_files = [p for p in exist if p.suffix.lower() in _CODE_EXT]
    code_text = "\n".join(text_by_path[p] for p in code_files)

    readme_files = [p for p in exist
                    if "readme" in p.name.lower()
                    or "使用说明" in p.name or "安装说明" in p.name]
    readme_text = "\n".join(text_by_path[p] for p in readme_files)
    if not readme_text:
        m = re.search(r"(?ims)^#.*(?:使用说明|安装|运行|快速开始).*",
                      text)
        readme_text = m.group(0) if m else ""
    readme_sections = [w for w in ("安装", "运行", "配置", "使用", "参数",
                                   "常见问题", "依赖", "环境")
                       if w in readme_text]
    readme_len = len(re.sub(r"\s+", "", readme_text))
    if readme_files and len(readme_sections) >= 3 and readme_len >= 300:
        s, d = 15, f"README 含{'、'.join(readme_sections[:5])}，约 {readme_len} 字"
    elif readme_files and readme_sections:
        s, d = 10, f"有 README 但章节偏少（{'、'.join(readme_sections)}）"
    elif readme_files or readme_text:
        s, d = 5, "有说明文件外壳，内容过薄"
    else:
        s, d = 0, "无 README/使用说明"
    checks.add("readme", "README/使用说明", s, 15, d,
               "补 README：用途、安装、运行、配置、常见问题，写实不写空话")

    test_files = [p for p in exist
                  if re.search(r"(?i)(^test_|_test\.|\.test\.|tests?/)",
                               p.name + "/")
                  or "test" in p.name.lower()]
    test_text = "\n".join(text_by_path[p] for p in test_files)
    cases, asserts, result_count = _test_evidence(text, test_text)
    checks.metrics["test_evidence"] = {
        "test_files": len(test_files), "cases": cases,
        "assertions": asserts, "result_count": result_count}
    s_cases = 12 if cases >= 5 and asserts >= 5 else \
        9 if cases >= 3 and asserts >= 3 else \
        6 if cases >= 1 and asserts >= 1 else \
        3 if test_files else 0
    if result_count is not None and result_count >= max(1, cases):
        s_result = 8
    elif result_count is not None:
        s_result = 5
    elif re.search(r"测试通过|全部通过|passed|pytest|unittest", text,
                   re.I):
        s_result = 1
    else:
        s_result = 0
    checks.add(
        "tests", "测试证据（结构化）", s_cases + s_result, 20,
        f"测试文件 {len(test_files)} 个、用例 {cases} 个、断言 {asserts} 处；"
        + (f"结构化结果：{result_count} 个通过" if result_count is not None
           else "无带数量的运行结果（只写「测试通过」不算证据）"),
        "补自动化测试（用例+断言）并登记带数量的结果，如 Ran 12 tests OK / 12 passed")

    err_marks = len(re.findall(
        r"\btry\s*[:{]|\bexcept\b|\bcatch\b|\braise\b|throw new|"
        r"异常处理|错误处理|error handling", code_text))
    s = 10 if err_marks >= 4 else 7 if err_marks >= 2 else \
        4 if err_marks >= 1 else 0
    checks.add("error_handling", "错误处理", s, 10,
               f"检出错误处理痕迹 {err_marks} 处" if err_marks
               else "未检出 try/except 等错误处理",
               "关键路径加异常处理与友好报错，不让程序裸奔崩溃")

    secret_hits = _scan_secrets(text)
    danger_hits = [label for pattern, label in _DANGER_PATTERNS
                   if re.search(pattern, code_text)]
    s = max(0, 20 - 12 * len(secret_hits) - 4 * len(danger_hits))
    checks.add("security", "安全敏感检查（无同行豁免）", s, 20,
               "、".join(secret_hits + danger_hits)
               if (secret_hits or danger_hits)
               else "未检出硬编码密钥/危险函数",
               "密钥走环境变量/安全存储；注释写 example 不豁免真实密钥，"
               "占位值请用 your_api_key 形式")
    if secret_hits:
        checks.cap(49, "产物含硬编码密钥/令牌/私钥，不得交付")
    elif len(danger_hits) >= 2:
        checks.cap(69, "多处危险函数（eval/exec/shell 等）")

    defs = len(re.findall(r"(?m)^\s*(?:async\s+)?(?:def |class |"
                          r"function |func |public |private )", code_text))
    unique_lines = len({ln.strip() for ln in code_text.splitlines()
                        if len(ln.strip()) >= 8})
    if len(code_files) >= 2 and defs >= 5:
        s, d = 15, f"代码文件 {len(code_files)} 个、函数/类 {defs} 个"
    elif defs >= 3 or len(code_files) >= 2:
        s, d = 11, f"代码文件 {len(code_files)} 个、函数/类 {defs} 个"
    elif code_files and defs >= 1:
        s, d = 7, "单个代码文件，函数划分偏少"
    elif code_files:
        s, d = 4, "单个代码文件且无函数/类划分"
    else:
        s, d = 0, "未检出代码文件"
    checks.add("structure", "代码结构", s, 15, d,
               "按模块拆分文件，函数/类职责单一、命名可读")

    code_len = sum(len(re.sub(r"\s+", "", ln))
                   for ln in {ln.strip() for ln in code_text.splitlines()
                              if ln.strip()})
    s = 10 if code_len >= 2500 and unique_lines >= 60 else \
        8 if code_len >= 1200 else 5 if code_len >= 400 else \
        2 if code_len else 0
    checks.add("completeness", "实现完整度（去重行计）", s, 10,
               f"去重代码约 {code_len} 字符、唯一行 {unique_lines} 行",
               "补齐核心功能实现，复制粘贴的重复行不计完整度")
    _placeholder_cap(checks, readme_text)


# ---------- 图纸评分（图元/实体本体验证） ----------

_SVG_ELEM_RE = re.compile(
    r"<(path|rect|circle|ellipse|line|polyline|polygon|text|use|"
    r"dimension)\b", re.I)
_DXF_ENTITY_TYPES = {
    "LINE", "CIRCLE", "ARC", "TEXT", "MTEXT", "DIMENSION", "LWPOLYLINE",
    "POLYLINE", "INSERT", "HATCH", "ELLIPSE", "SPLINE", "POINT",
    "SOLID", "LEADER", "MLEADER", "ATTRIB", "VIEWPORT"}


def _svg_info(path):
    raw = _read_text(path)
    visible, _ = strip_hidden(raw)  # 注释里的图层/标题栏不计数
    elems = _SVG_ELEM_RE.findall(visible)
    graphic = [e for e in elems if e.lower() != "text"]
    texts = [_visible_plain(t, exclude_blocks=False).strip()
             for t in re.findall(r"<text\b[^>]*>(.*?)</text\s*>",
                                 visible, re.I | re.S)]
    coords = set(re.findall(r"\b(?:x|y|cx|cy|x1|y1|x2|y2)\s*=\s*"
                            r"[\"']([\d.\-]+)", visible))
    layers = set(re.findall(
        r"<g\b[^>]*(?:id|class|data-layer)\s*=\s*[\"']([^\"']+)[\"']",
        visible, re.I))
    size = bool(re.search(r"<svg[^>]*(?:width|height|viewBox)\s*=",
                          visible, re.I))
    return {"elements": len(graphic), "texts": [t for t in texts if t],
            "coords": len(coords), "layers": layers, "size": size,
            "visible": visible}


def _dxf_info(path):
    """DXF group-code 解析：ENTITIES 段实体计数、图层表、文字内容。"""
    text = _read_text(path)
    lines = [ln.strip() for ln in text.splitlines()]
    pairs = list(zip(lines[0::2], lines[1::2]))
    entities = Counter()
    layers = set()
    texts = []
    coords = set()
    section = None
    current_entity = None
    for code, value in pairs:
        if code == "2" and section == "HEADER":
            pass
        if code == "0" and value == "SECTION":
            current_entity = "SECTION"
            continue
        if code == "2" and current_entity == "SECTION":
            section = value
            current_entity = None
            continue
        if code == "0" and value == "ENDSEC":
            section = None
            current_entity = None
            continue
        if code == "0":
            current_entity = value
            if section == "ENTITIES" and value in _DXF_ENTITY_TYPES:
                entities[value] += 1
            continue
        if section == "TABLES" and current_entity == "LAYER" and \
                code == "2":
            layers.add(value)
        if code == "8" and value:
            layers.add(value)
        if code in ("1", "3") and current_entity in (
                "TEXT", "MTEXT", "ATTRIB") and value:
            texts.append(value)
        if code in ("10", "20", "11", "21", "40") and value:
            coords.add(value)
    return {"entities": sum(entities.values()),
            "entity_types": dict(entities), "layers": layers,
            "texts": texts, "coords": len(coords)}


def _binary_cad_info(path):
    """二进制/三维 CAD 专门路径：魔数+版本+实体/三角面计数。
    无法规则解析标题栏时如实标注，靠伴随说明补齐，不拿关键词凑分。"""
    ext = path.suffix.lower()
    size = path.stat().st_size if path.is_file() else 0
    info = {"kind": ext, "size": size, "entities": 0, "valid": False,
            "detail": "", "units": "", "name": ""}
    try:
        head = path.read_bytes()[:65536]
    except OSError:
        return info
    if ext == ".dwg":
        m = re.match(rb"(AC1[0-9]{3})", head)
        info["valid"] = bool(m) and size >= 4096
        info["detail"] = (f"DWG 版本头 {m.group(1).decode()}、{size} 字节"
                          if m else "无 DWG 版本头")
        info["entities"] = size // 1024  # 体量代理，标注为估算
    elif ext in (".step", ".stp"):
        text = _decode(head)
        try:
            full = _decode(path.read_bytes()[:_MAX_READ])
        except OSError:
            full = text
        info["entities"] = len(re.findall(r"(?m)^#\d+\s*=", full))
        info["valid"] = "ISO-10303" in text and info["entities"] >= 5
        unit = re.search(r"SI_UNIT\([^)]*\.(\w+)\.\)", full)
        info["units"] = unit.group(1) if unit else ""
        name = re.search(r"FILE_NAME\(\s*'([^']+)'", full)
        info["name"] = name.group(1) if name else ""
        info["detail"] = f"STEP 实体 {info['entities']} 个"
    elif ext == ".stl":
        if head.startswith(b"solid"):
            text = _decode(head)
            try:
                full = _decode(path.read_bytes()[:_MAX_READ])
            except OSError:
                full = text
            info["entities"] = full.count("facet normal")
            info["valid"] = info["entities"] >= 4
            info["detail"] = f"ASCII STL 三角面 {info['entities']} 个"
        elif size >= 84:
            try:
                count = struct.unpack(
                    "<I", path.read_bytes()[80:84])[0]
            except OSError:
                count = 0
            info["entities"] = count
            info["valid"] = count >= 4 and size >= 84 + count * 50
            info["detail"] = f"二进制 STL 三角面 {count} 个、体积校验" \
                f"{'通过' if info['valid'] else '不符'}"
    elif ext == ".fcstd":
        parts = _zip_parts(path)
        info["valid"] = any("Document.xml" in p for p in parts)
        info["entities"] = len(parts)
        info["detail"] = f"FCStd 部件 {len(parts)} 个"
    elif ext in (".iges", ".igs"):
        text = _decode(head)
        info["valid"] = bool(re.search(r"(?m)^.{72}S\s*\d+\s*$", text)) \
            or "IGES" in text.upper()
        info["entities"] = len(re.findall(r"(?m)^\s*\d{3},", text))
        info["detail"] = f"IGES 实体约 {info['entities']} 个"
    elif ext == ".skp":
        info["valid"] = head.startswith(b"\xff\xfeS\x00k\x00") or \
            b"SketchUp" in head
        info["detail"] = "SketchUp 文件头" if info["valid"] else "无 SKP 头"
        info["entities"] = size // 4096
    return info


def _eval_drawing(paths, checks, task=None):
    exist = _check_exists(checks, paths, 10)
    drawings = [p for p in exist if p.suffix.lower() in _DRAWING_EXT]
    companions = [p for p in exist if p.suffix.lower() in _DOC_EXT
                  or p.suffix.lower() in _IMAGE_EXT]
    companion_text = "\n".join(
        _visible_plain(strip_hidden(_read_text(p))[0],
                       exclude_blocks=False)
        for p in companions if p.suffix.lower() in _DOC_EXT)
    visible_texts = []
    ontology = 0
    ontology_detail = "未检出图纸文件"
    layer_names = set()
    has_size = False
    binary_only = bool(drawings) and all(
        p.suffix.lower() not in (".svg", ".dxf") for p in drawings)
    for p in drawings:
        ext = p.suffix.lower()
        if ext == ".svg":
            info = _svg_info(p)
            visible_texts.extend(info["texts"])
            layer_names |= info["layers"]
            has_size = has_size or info["size"]
            score = 35 if info["elements"] >= 30 and info["coords"] >= 20 \
                else 28 if info["elements"] >= 15 and info["coords"] >= 10 \
                else 20 if info["elements"] >= 8 and info["coords"] >= 6 \
                else 10 if info["elements"] >= 4 else \
                4 if info["elements"] >= 1 else 0
            if info["elements"] >= 8 and info["coords"] < 5:
                checks.cap(69, "SVG 图元坐标几乎全同，疑似复制图元凑数")
            if score >= ontology:
                ontology = score
                ontology_detail = (
                    f"SVG 图元 {info['elements']} 个、坐标值 "
                    f"{info['coords']} 种、文字 {len(info['texts'])} 处")
            if info["elements"] < 5:
                checks.cap(49, f"SVG 图元仅 {info['elements']} 个，"
                               "空图/文字图不得过关")
        elif ext == ".dxf":
            info = _dxf_info(p)
            visible_texts.extend(info["texts"])
            layer_names |= info["layers"]
            has_size = True
            score = 35 if info["entities"] >= 50 else \
                28 if info["entities"] >= 25 else \
                20 if info["entities"] >= 12 else \
                10 if info["entities"] >= 5 else \
                4 if info["entities"] >= 1 else 0
            if score >= ontology:
                ontology = score
                ontology_detail = (
                    f"DXF 实体 {info['entities']} 个"
                    f"（{info['entity_types']}）、图层 "
                    f"{len(info['layers'])} 个")
            if info["entities"] < 5:
                checks.cap(49, f"DXF 实体仅 {info['entities']} 个，"
                               "空图不得过关")
            if info["entities"] >= 12 and info.get("coords", 0) < 8:
                checks.cap(69, "DXF 实体坐标几乎全同，疑似复制实体凑数")
        else:
            info = _binary_cad_info(p)
            if info["name"]:
                visible_texts.append(info["name"])
            if info["units"]:
                visible_texts.append(f"单位：{info['units']}")
            score = 0
            if info["valid"]:
                score = 35 if info["entities"] >= 100 else \
                    28 if info["entities"] >= 30 else \
                    20 if info["entities"] >= 10 else 12
            if score >= ontology:
                ontology = score
                ontology_detail = info["detail"] + \
                    "（二进制 CAD 专门路径：魔数/实体验证）"
            if not info["valid"]:
                checks.cap(39, f"{p.name} 二进制 CAD 本体验证未通过："
                               f"{info['detail']}")
    if not drawings and companions:
        # 只有预览图/说明：不是图纸本体
        checks.cap(49, "未登记图纸本体（SVG/DXF/DWG/STEP 等），"
                       "预览图/说明不能替代图纸")
    checks.add("ontology", "图纸本体（图元/实体计数）", ontology, 35,
               ontology_detail,
               "导出带真实图元/实体的图纸；空 SVG、只有标题栏文字的图不过关")
    hay = "\n".join(visible_texts) + "\n" + companion_text
    title_words = [w for w in ("标题栏", "图名", "图号", "设计", "审核",
                               "制图", "校对", "批准") if w in hay]
    if binary_only and not companion_text and len(title_words) < 3:
        s, d = 8, "二进制 CAD 标题栏无法规则解析且无伴随说明（部分分）"
        checks.cap(84, "二进制 CAD 无伴随标题栏说明，不得过旗舰档")
    else:
        s = 20 if len(title_words) >= 4 else 15 if len(title_words) == 3 \
            else 10 if len(title_words) == 2 else 5 if title_words else 0
        d = ("图面/伴随说明标题栏要素：" + "、".join(title_words)) \
            if title_words else \
            "未检出标题栏要素（须在图面可见文字或伴随说明中，注释不计数）"
    checks.add("title_block", "标题栏", s, 20, d,
               "补标准标题栏：图名、图号、比例、设计、审核、日期")
    scale = re.search(r"比例\s*[:：]?\s*1\s*[:/]\s*\d+|"
                      r"scale\s*[:=]?\s*1\s*[:/]\s*\d+|"
                      r"\b1:(?:10|20|25|30|40|50|75|100|150|200|250|"
                      r"500|1000)\b", hay, re.I)
    if binary_only and not scale and not companion_text:
        s, d = 6, "二进制 CAD 比例无法规则解析（部分分，需伴随说明）"
    else:
        s, d = (15, f"比例标注：{scale.group(0)}") if scale else \
            (0, "未检出比例标注（图面可见文字）")
    checks.add("scale", "比例标注", s, 15, d,
               "在标题栏与图面标注比例（如 1:50）")
    unit = re.search(r"单位\s*[:：]\s*(mm|cm|m|毫米|厘米|米|MILLI|METRE)|"
                     r"\(\s*mm\s*\)|\bmm\b|毫米", hay, re.I)
    if binary_only and not unit and not companion_text:
        s, d = 4, "二进制 CAD 单位无法规则解析（部分分，需伴随说明）"
    else:
        s, d = (10, f"单位标注：{unit.group(0)}") if unit else \
            (0, "未检出单位标注")
    checks.add("unit", "单位标注", s, 10, d,
               "标注单位（默认 mm），避免加工/施工误读")
    if len(layer_names) >= 2 and has_size:
        s, d = 10, f"图层 {len(layer_names)} 个（{'、'.join(sorted(layer_names)[:5])}）且尺寸完整"
    elif layer_names or has_size:
        s, d = 7, (f"图层 {len(layer_names)} 个" if layer_names
                   else "SVG 尺寸完整但无图层分组")
    else:
        s, d = 0, "无图层信息，SVG 也无尺寸"
    if binary_only and not layer_names:
        s, d = 6, "二进制 CAD 图层无法规则解析（部分分）"
    checks.add("layers_size", "图层/尺寸", s, 10, d,
               "按专业分图层命名；SVG 导出带 width/height/viewBox")
    checks.metrics["drawing"] = {
        "files": [p.name for p in drawings],
        "layers": sorted(layer_names), "binary_only": binary_only}


# ---------- 视频评分（MP4 box 本体解析） ----------

def _iter_boxes(data, start, end, depth=0):
    """MP4/MOV box 迭代（纯 Python，含 64 位 size）。"""
    pos = start
    while pos + 8 <= end and depth <= 6:
        size = struct.unpack(">I", data[pos:pos + 4])[0]
        btype = data[pos + 4:pos + 8].decode("latin1")
        header = 8
        if size == 1 and pos + 16 <= end:
            size = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end + 8:
            break
        yield btype, pos + header, min(end, pos + size)
        pos += size


def parse_mp4(path):
    """解析 MP4/MOV：ftyp/moov/mvhd 时长、trak（tkhd 分辨率、
    hdlr 音/视频轨、mdhd 时长、stsd 编码）、mdat 体量与零填充比。
    只读 box 结构，不解码帧；如实标注规则解析口径。"""
    info = {"valid": False, "brand": "", "duration": None,
            "width": None, "height": None, "video_tracks": 0,
            "audio_tracks": 0, "codecs": [], "mdat_bytes": 0,
            "mdat_zero_ratio": None, "detail": ""}
    try:
        size = path.stat().st_size
        with open(path, "rb") as fh:
            data = fh.read(min(size, 64 * 1024 * 1024))
    except OSError:
        info["detail"] = "文件不可读"
        return info
    top = list(_iter_boxes(data, 0, len(data)))
    types = [t for t, _, _ in top]
    for btype, s, e in top:
        if btype == "ftyp":
            info["brand"] = data[s:s + 4].decode("latin1").strip()
        elif btype == "mdat":
            info["mdat_bytes"] = e - s
            sample = data[s:min(e, s + 262144)]
            if sample:
                info["mdat_zero_ratio"] = round(
                    sample.count(0) / len(sample), 3)
        elif btype == "moov":
            for t2, s2, e2 in _iter_boxes(data, s, e, 1):
                if t2 == "mvhd" and e2 - s2 >= 20:
                    version = data[s2]
                    if version == 1 and e2 - s2 >= 32:
                        timescale = struct.unpack(
                            ">I", data[s2 + 20:s2 + 24])[0]
                        duration = struct.unpack(
                            ">Q", data[s2 + 24:s2 + 32])[0]
                    else:
                        timescale = struct.unpack(
                            ">I", data[s2 + 12:s2 + 16])[0]
                        duration = struct.unpack(
                            ">I", data[s2 + 16:s2 + 20])[0]
                    if timescale:
                        info["duration"] = duration / timescale
                elif t2 == "trak":
                    track = {"handler": "", "width": 0, "height": 0,
                             "duration": None, "codec": ""}
                    for t3, s3, e3 in _iter_boxes(data, s2, e2, 2):
                        if t3 == "tkhd" and e3 - s3 >= 8:
                            track["width"] = struct.unpack(
                                ">I", data[e3 - 8:e3 - 4])[0] >> 16
                            track["height"] = struct.unpack(
                                ">I", data[e3 - 4:e3])[0] >> 16
                        elif t3 == "mdia":
                            for t4, s4, e4 in _iter_boxes(
                                    data, s3, e3, 3):
                                if t4 == "hdlr" and e4 - s4 >= 12:
                                    track["handler"] = data[
                                        s4 + 8:s4 + 12].decode("latin1")
                                elif t4 == "mdhd" and e4 - s4 >= 20:
                                    version = data[s4]
                                    if version == 1 and e4 - s4 >= 32:
                                        ts = struct.unpack(
                                            ">I", data[s4 + 20:s4 + 24])[0]
                                        dur = struct.unpack(
                                            ">Q", data[s4 + 24:s4 + 32])[0]
                                    else:
                                        ts = struct.unpack(
                                            ">I", data[s4 + 12:s4 + 16])[0]
                                        dur = struct.unpack(
                                            ">I", data[s4 + 16:s4 + 20])[0]
                                    if ts:
                                        track["duration"] = dur / ts
                                elif t4 == "minf":
                                    for t5, s5, e5 in _iter_boxes(
                                            data, s4, e4, 4):
                                        if t5 != "stbl":
                                            continue
                                        for t6, s6, e6 in _iter_boxes(
                                                data, s5, e5, 5):
                                            if t6 == "stsd" and \
                                                    e6 - s6 >= 16:
                                                track["codec"] = data[
                                                    s6 + 12:s6 + 16] \
                                                    .decode("latin1")
                    if track["handler"] == "vide":
                        info["video_tracks"] += 1
                        if track["width"] and (
                                not info["width"] or
                                track["width"] * track["height"] >
                                info["width"] * info["height"]):
                            info["width"] = track["width"]
                            info["height"] = track["height"]
                    elif track["handler"] == "soun":
                        info["audio_tracks"] += 1
                    if track["codec"]:
                        info["codecs"].append(track["codec"].strip())
                    if info["duration"] is None and track["duration"]:
                        info["duration"] = track["duration"]
    info["valid"] = bool(info["brand"]) and "moov" in types and \
        info["mdat_bytes"] > 0 and info["video_tracks"] >= 1 and \
        bool(info["duration"])
    info["detail"] = (
        f"ftyp={info['brand'] or '无'}、时长 "
        f"{info['duration']:.1f}s" if info["duration"] else
        f"ftyp={info['brand'] or '无'}、时长未知") + \
        f"、视频轨 {info['video_tracks']}、音轨 {info['audio_tracks']}" \
        f"、编码 {'/'.join(info['codecs']) or '未知'}" \
        f"、mdat {info['mdat_bytes']} 字节"
    return info


def _image_size(path):
    """封面图尺寸解析（PNG/JPEG/GIF/WebP/BMP 头，纯 Python）。"""
    try:
        data = path.read_bytes()[:262144]
    except OSError:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24 and \
            data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        return (w, h) if w and h else None
    if data.startswith((b"GIF87a", b"GIF89a")) and len(data) >= 10:
        return struct.unpack("<HH", data[6:10])
    if data.startswith(b"BM") and len(data) >= 26:
        w, h = struct.unpack("<ii", data[18:26])
        return (abs(w), abs(h)) if w and h else None
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP" and \
            len(data) >= 30:
        if data[12:16] == b"VP8X":
            w = int.from_bytes(data[24:27], "little") + 1
            h = int.from_bytes(data[27:30], "little") + 1
            return (w, h)
        if data[12:16] == b"VP8L" and len(data) >= 25:
            bits = int.from_bytes(data[21:25], "little")
            return ((bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1)
        return None
    if data.startswith(b"\xff\xd8"):
        pos = 2
        while pos + 9 < len(data):
            if data[pos] != 0xFF:
                pos += 1
                continue
            marker = data[pos + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", data[pos + 5:pos + 9])
                return (w, h) if w and h else None
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                pos += 2
                continue
            length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
            if length < 2:
                break
            pos += 2 + length
    return None


def _subtitle_cues(path):
    """字幕 cue 解析：条数、时间轴单调性、末条结束时间、文字非空。"""
    text = _read_text(path)
    cues = []
    for m in re.finditer(
            r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*"
            r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})", text):
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        cues.append((start, end))
    if not cues and path.suffix.lower() in (".ass", ".ssa"):
        for m in re.finditer(
                r"Dialogue:\s*\d+,(\d+):(\d{2}):(\d{2})\.(\d{2}),"
                r"(\d+):(\d{2}):(\d{2})\.(\d{2})", text):
            g = [int(x) for x in m.groups()]
            cues.append((g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 100,
                         g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 100))
    text_lines = [ln.strip() for ln in text.splitlines()
                  if ln.strip() and not ln.strip().isdigit()
                  and "-->" not in ln
                  and not ln.startswith(("WEBVTT", "Dialogue:"))]
    unique_ratio = len(set(text_lines)) / max(1, len(text_lines))
    monotonic = all(cues[i][0] >= cues[i - 1][0]
                    for i in range(1, len(cues)))
    valid_span = all(e > s for s, e in cues)
    return {"cues": len(cues), "monotonic": monotonic,
            "valid_span": valid_span,
            "last_end": cues[-1][1] if cues else 0.0,
            "unique_ratio": round(unique_ratio, 3),
            "text_chars": len(re.sub(r"\s+", "", re.sub(
                r"\d{1,2}:\d{2}:\d{2}[,.]\d+\s*-->[^\n]*", "", text)))}


def _eval_video(paths, checks, task=None):
    exist = _existing(paths)
    videos = [p for p in exist if p.suffix.lower() in _VIDEO_EXT]
    # 伴随文件必须登记在回执产物中（不再扫同目录未登记文件）
    subs = [p for p in exist if p.suffix.lower() in _SUBTITLE_EXT]
    covers = [p for p in exist if p.suffix.lower() in _IMAGE_EXT]
    best = None
    best_path = None
    for v in videos:
        if v.suffix.lower() in (".mp4", ".mov", ".m4v"):
            info = parse_mp4(v)
        else:
            info = {"valid": False, "duration": None, "width": None,
                    "height": None, "video_tracks": 0, "audio_tracks": 0,
                    "codecs": [], "mdat_bytes": 0,
                    "mdat_zero_ratio": None,
                    "detail": f"{v.suffix} 容器规则解析有限，需转 MP4 复核"}
            checks.cap(84, f"{v.suffix} 容器无法完整规则解析，"
                           "旗舰档须交 MP4/MOV 或人工复核记录")
        if best is None or (info["valid"] and not best["valid"]) or \
                (info.get("duration") or 0) > (best.get("duration") or 0):
            best, best_path = info, v
    if videos and best and best["valid"]:
        checks.add("artifact_exists", "成片容器真实（box 解析）", 10, 10,
                   f"{best_path.name}：{best['detail']}")
    elif videos:
        checks.add("artifact_exists", "成片容器真实（box 解析）", 3, 10,
                   f"{best_path.name if best_path else ''} 本体验证未通过："
                   f"{best['detail'] if best else '无可解析成片'}",
                   "重新导出真实 MP4（ftyp+moov+mdat+视频轨），"
                   "改名/零填充文件不过关")
        checks.cap(49, "成片容器本体验证未通过（假视频/改名文件）")
    else:
        checks.add("artifact_exists", "成片容器真实（box 解析）", 0, 10,
                   "未检出视频成片文件（mp4/mov/webm/mkv）",
                   "导出成片并在回执登记成片路径")
    duration = best.get("duration") if best else None
    short_kind = bool(re.search(r"片头|logo|动图|短片",
                                _task_text(task, ("deliverable",
                                                  "title")), re.I))
    if duration:
        full_at = 2 if short_kind else 5
        s = 15 if duration >= full_at else 11 if duration >= 3 else \
            7 if duration >= 1 else 3
        d = f"时长 {duration:.1f} 秒（mvhd/mdhd 解析）"
    else:
        s, d = 0, "未能解析时长（无 mvhd/mdhd）"
    checks.add("duration", "时长", s, 15, d,
               "导出完整成片，时长与任务要求匹配")
    if best and best.get("width"):
        area = best["width"] * best["height"]
        s = 20 if area >= 1920 * 1080 else 16 if area >= 1280 * 720 \
            else 10 if area >= 640 * 480 else 5
        d = f"分辨率 {best['width']}x{best['height']}（tkhd 解析，文件名标注不计数）"
    else:
        s, d = 0, "未能解析分辨率（无视频轨 tkhd）"
    checks.add("resolution", "分辨率（视频轨）", s, 20, d,
               "横屏 1920x1080 / 竖屏 1080x1920 导出")
    audio = best.get("audio_tracks", 0) if best else 0
    s = 10 if audio >= 1 else 3 if videos else 0
    checks.add("audio_track", "音轨", s, 10,
               f"音轨 {audio} 条" if audio else
               "无音轨（静音成片只得部分分，配音/口播任务须补音轨）",
               "成片含配音/原声音轨，导出时勿丢音频")
    if best_path and duration:
        mbps = best_path.stat().st_size * 8 / duration / 1e6
        zero = best.get("mdat_zero_ratio")
        if zero is not None and zero > 0.95:
            s, d = 0, f"mdat 采样零字节占比 {zero:.0%}，疑似零填充假视频"
            checks.cap(49, "mdat 几乎全零，疑似填充假视频")
        elif 0.4 <= mbps <= 25:
            s, d = 10, f"平均码率 {mbps:.2f} Mbps，与时长匹配"
        elif 0.15 <= mbps < 0.4 or 25 < mbps <= 60:
            s, d = 6, f"平均码率 {mbps:.2f} Mbps，偏低/偏高"
        else:
            s, d = 2, f"平均码率 {mbps:.2f} Mbps，异常"
    else:
        s, d = 0, "无时长可算码率"
    checks.add("bitrate", "码率/体积合理", s, 10, d,
               "码率过低画质糊、过高体积暴涨，按平台参数导出")

    sub_info = [_subtitle_cues(p) for p in subs]
    total_cues = sum(i["cues"] for i in sub_info)
    coverage = (max((i["last_end"] for i in sub_info), default=0) /
                duration) if duration else 0
    monotonic = all(i["monotonic"] and i["valid_span"]
                    for i in sub_info) if sub_info else False
    need_cues = max(3, int(duration / 8)) if duration else 3
    sub_unique = min((i.get("unique_ratio", 1) for i in sub_info),
                     default=1)
    if total_cues >= need_cues and coverage >= 0.5 and monotonic and \
            sub_unique >= 0.5:
        s = 20
    elif total_cues >= 3 and monotonic:
        s = 14
    elif total_cues >= 1:
        s = 7
    else:
        s = 0
    if total_cues >= 5 and sub_unique < 0.3:
        s = min(s, 7)
        checks.cap(84, "字幕文本几乎全同，疑似复制 cue 凑数")
    checks.add("subtitles", "字幕 cue 数/覆盖", s, 20,
               f"字幕文件 {len(subs)} 个、cue {total_cues} 条"
               f"（需约 {need_cues} 条）、覆盖时长 {coverage:.0%}、"
               f"时间轴{'单调' if monotonic else '异常/无'}",
               "字幕逐句校对，cue 数与时长匹配并登记进回执产物")
    cover_sizes = [(p, _image_size(p)) for p in covers]
    good_covers = [(p, wh) for p, wh in cover_sizes if wh]
    if good_covers:
        p, (w, h) = max(good_covers, key=lambda x: x[1][0] * x[1][1])
        area = w * h
        s = 15 if area >= 1080 * 1080 and min(w, h) >= 720 else \
            11 if area >= 720 * 720 else 7 if area >= 400 * 400 else 4
        d = f"封面 {p.name} 尺寸 {w}x{h}（图头解析）"
        if p.stat().st_size < 8192 and area >= 720 * 720:
            s = min(s, 7)
            d += f"，但文件仅 {p.stat().st_size} 字节，疑似纯色/空白图"
    elif covers:
        s, d = 2, "有封面文件但图头无法解析尺寸（假图/损坏）"
        checks.cap(69, "封面图本体验证未通过")
    else:
        s, d = 0, "无封面伴随文件（须登记进回执产物）"
    checks.add("cover", "封面图尺寸", s, 15, d,
               "封面竖屏 1080x1920 或至少 720x720，手机小图可读")
    checks.metrics["video"] = {
        "duration": duration, "width": best.get("width") if best else None,
        "height": best.get("height") if best else None,
        "audio_tracks": audio, "subtitle_cues": total_cues,
        "cover_sizes": [list(wh) for _, wh in good_covers]}


# ---------- 数据评分（重复行/空值/合计勾稽） ----------

def _xlsx_rows(path):
    """xlsx 工作表行解析（sharedStrings + sheet XML，纯 Python）。"""
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            shared = []
            if "xl/sharedStrings.xml" in names:
                xml = zf.read("xl/sharedStrings.xml")[:_MAX_READ] \
                    .decode("utf-8", "ignore")
                for si in re.findall(r"<si>(.*?)</si>", xml, re.S):
                    shared.append("".join(re.findall(
                        r"<t[^>]*>(.*?)</t>", si, re.S)))
            rows = []
            for name in sorted(n for n in names
                               if re.match(r"xl/worksheets/sheet\d+\.xml",
                                           n)):
                xml = zf.read(name)[:_MAX_READ].decode("utf-8", "ignore")
                for tr in re.findall(r"<row\b[^>]*>(.*?)</row>", xml,
                                     re.S):
                    cells = []
                    for c in re.findall(r"<c\b([^>]*)>(.*?)</c>", tr,
                                        re.S):
                        attrs, inner = c
                        v = re.search(r"<v>(.*?)</v>", inner, re.S)
                        is_text = re.search(r"<is>.*?<t[^>]*>(.*?)</t>",
                                            inner, re.S)
                        if is_text:
                            value = _html.unescape(is_text.group(1))
                        elif v:
                            value = v.group(1)
                            if 't="s"' in attrs and value.isdigit() and \
                                    int(value) < len(shared):
                                value = shared[int(value)]
                            value = _html.unescape(value)
                        else:
                            value = ""
                        # 按单元格引用（r="C27"）落列，稀疏行不串列
                        ref = re.search(r'r="([A-Z]+)\d+"', attrs)
                        if ref:
                            col = 0
                            for ch in ref.group(1):
                                col = col * 26 + (ord(ch) - 64)
                            col -= 1
                            while len(cells) <= col:
                                cells.append("")
                            cells[col] = value
                        else:
                            cells.append(value)
                    if any(c.strip() for c in cells):
                        rows.append(cells)
            return rows
    except (zipfile.BadZipFile, OSError, KeyError, RuntimeError):
        return []


def _data_rows(paths):
    """数据产物 → (行列表, 来源说明)。CSV/TSV 用 csv 模块真解析。"""
    all_rows = []
    for p in _existing(paths):
        ext = p.suffix.lower()
        if ext == ".xlsx":
            all_rows.extend(_xlsx_rows(p))
        elif ext in (".csv", ".tsv"):
            text = _read_text(p)
            dialect = "\t" if ext == ".tsv" else ","
            try:
                rows = [r for r in csv.reader(io.StringIO(text),
                                              delimiter=dialect)
                        if any(c.strip() for c in r)]
            except csv.Error:
                rows = []
            all_rows.extend(rows)
    return all_rows


def _to_number(cell):
    if cell is None:
        return None
    s = str(cell).strip().replace(",", "").replace("¥", "") \
        .replace("￥", "").replace("%", "")
    if re.fullmatch(r"-?\d+(?:\.\d+)?", s):
        return float(s)
    return None


def _eval_data(paths, checks, task=None):
    exist = _check_exists(checks, paths, 10)
    rows = _data_rows(paths)
    text = "\n".join(_read_text(p) for p in exist
                     if p.suffix.lower() in _DOC_EXT)
    if not rows:
        for key, label, mx in (("header_fields", "表头/字段", 15),
                               ("unique_rows", "数据行（去重）", 20),
                               ("completeness", "空值率", 15),
                               ("table_structure", "表格结构", 10),
                               ("reconciliation", "合计勾稽/校验", 20),
                               ("format_trace", "格式与可追溯", 10)):
            checks.add(key, label, 0, mx, "未能解析出数据行"
                       "（xlsx/csv 本体解析失败或为空）",
                       "交付可解析的 xlsx/csv，表头+数据行齐全")
        checks.cap(39, "数据文件本体解析无数据行")
        return
    header = [c.strip() for c in rows[0]]
    data = rows[1:]
    total_idx = [i for i, r in enumerate(data)
                 if any(re.search(r"合计|总计|total", c, re.I)
                        for c in r)]
    data_rows = [r for i, r in enumerate(data) if i not in total_idx]
    total_rows = [data[i] for i in total_idx]

    nonempty_header = [h for h in header if h]
    distinct_header = len(set(nonempty_header))
    if len(nonempty_header) >= 3 and distinct_header == \
            len(nonempty_header):
        s, d = 15, f"表头 {len(nonempty_header)} 个字段且不重复：{'、'.join(nonempty_header[:6])}"
    elif len(nonempty_header) >= 2:
        s, d = 9, f"表头字段 {len(nonempty_header)} 个（ distinct {distinct_header}）"
    else:
        s, d = 0, "未检出完整表头"
    checks.add("header_fields", "表头/字段", s, 15, d,
               "第一行做表头，字段名清晰带单位且不重复")

    norm = [tuple(_exact_key(c) for c in r) for r in data_rows]
    unique_rows = len(set(norm))
    dup_ratio = 1 - unique_rows / max(1, len(data_rows))
    if unique_rows >= 20 and dup_ratio <= 0.05:
        s = 20
    elif unique_rows >= 10 and dup_ratio <= 0.1:
        s = 16
    elif unique_rows >= 5 and dup_ratio <= 0.2:
        s = 12
    elif unique_rows >= 2:
        s = 7
    elif unique_rows >= 1:
        s = 3
    else:
        s = 0
    checks.add("unique_rows", "数据行完整度（去重计）", s, 20,
               f"数据行 {len(data_rows)} 行、去重后 {unique_rows} 行、"
               f"重复占比 {dup_ratio:.0%}",
               "核对行数与来源一致；复制同一行凑行数会被去重扣分封顶")
    if dup_ratio > 0.5:
        checks.cap(49, f"数据重复行占比 {dup_ratio:.0%}，疑似复制凑数")
    elif dup_ratio > 0.2:
        checks.cap(69, f"数据重复行占比 {dup_ratio:.0%} 过高")

    width = max(len(header), max((len(r) for r in data_rows), default=0))
    cells = []
    for r in data_rows:
        cells.extend(list(r) + [""] * (width - len(r)))
    empty_ratio = sum(1 for c in cells if not str(c).strip()) / \
        max(1, len(cells))
    s = 15 if empty_ratio <= 0.05 else 11 if empty_ratio <= 0.15 else \
        7 if empty_ratio <= 0.3 else 3 if empty_ratio <= 0.5 else 0
    checks.add("completeness", "空值率", s, 15,
               f"空值占比 {empty_ratio:.0%}（{len(cells)} 个单元格）",
               "补齐空值或标注缺失原因，关键字段不得为空")
    if empty_ratio > 0.5:
        checks.cap(59, f"空值占比 {empty_ratio:.0%} 过高")

    widths = Counter(len(r) for r in data_rows)
    consistent = widths.most_common(1)[0][1] / max(1, len(data_rows)) \
        if data_rows else 0
    s = 10 if consistent >= 0.95 and width >= 3 else \
        7 if consistent >= 0.8 else 3 if data_rows else 0
    checks.add("table_structure", "表格结构", s, 10,
               f"列数一致率 {consistent:.0%}、列宽 {width}",
               "用 Excel/CSV 规整成表，每行列数一致")

    # 合计勾稽：合计行数值列 vs 数据行求和
    numeric_cols = []
    for col in range(width):
        vals = [_to_number(r[col]) if col < len(r) else None
                for r in data_rows]
        if sum(1 for v in vals if v is not None) >= \
                max(2, len(data_rows) * 0.6):
            numeric_cols.append(col)
    verify_col = any(re.search(r"校验|异常|勾稽|核对", h) for h in header)
    anomaly_text = bool(re.search(r"异常清单|异常\s*\d+\s*条|校验结果",
                                  text + " ".join(
                                      c for r in rows for c in r)))
    if total_rows and numeric_cols:
        checked, matched, mismatched = 0, 0, []
        for col in numeric_cols:
            total_val = None
            for tr in total_rows:
                if col < len(tr):
                    total_val = _to_number(tr[col])
                    if total_val is not None:
                        break
            if total_val is None:
                continue
            checked += 1
            summed = sum(_to_number(r[col]) or 0 for r in data_rows
                         if col < len(r))
            if abs(summed - total_val) <= max(0.01, abs(total_val) * 0.005):
                matched += 1
            else:
                mismatched.append(
                    f"{header[col] if col < len(header) else col}列"
                    f"合计 {total_val:g}≠明细和 {summed:g}")
        if checked and matched == checked:
            s, d = 20, f"合计勾稽通过（{checked} 个数值列明细和=合计）"
        elif checked and matched:
            s, d = 10, f"合计勾稽部分通过；不一致：{'；'.join(mismatched)}"
            checks.cap(84, "合计勾稽存在不一致列")
        elif checked:
            s, d = 0, f"合计勾稽不通过：{'；'.join(mismatched)}"
            checks.cap(69, "合计与明细和不一致，数据不可信")
        else:
            s, d = 6, "有合计行但数值列合计为空，无法勾稽"
    elif verify_col or anomaly_text:
        s, d = 12, "有校验/异常痕迹但无合计行可勾稽"
    elif numeric_cols:
        s, d = 6, "有数值列但无合计行、无校验说明"
    else:
        s, d = 4, "无数值列、无校验/异常说明"
    checks.add("reconciliation", "合计勾稽/校验", s, 20, d,
               "加合计行并保证明细和=合计；异常单独列清单")

    good = [p for p in exist if p.suffix.lower() in _DATA_EXT]
    trace_cols = [h for h in header
                  if re.search(r"编号|来源|日期|单号|票号|id", h, re.I)]
    s = 10 if good and trace_cols else 7 if good else 3 if exist else 0
    checks.add("format_trace", "格式与可追溯", s, 10,
               ("格式 " + "、".join(sorted({p.suffix.lower()
                                             for p in good}))
                + (f"；追溯字段：{'、'.join(trace_cols)}" if trace_cols
                   else "；无编号/来源/日期追溯字段"))
               if good else "非标准数据格式（xlsx/csv）",
               "交付 xlsx/csv，含编号/来源/日期字段可追溯")
    checks.metrics["data"] = {
        "rows": len(data_rows), "unique_rows": unique_rows,
        "duplicate_ratio": round(dup_ratio, 3),
        "empty_ratio": round(empty_ratio, 3),
        "numeric_columns": numeric_cols}


def _eval_other(task, paths, checks):
    exist = _check_exists(checks, paths, 30)
    total = sum(p.stat().st_size for p in exist)
    s = 25 if total >= 10240 else 18 if total >= 1024 else \
        10 if total >= 100 else 4 if total else 0
    checks.add("size", "产物规模", s, 25, f"产物总大小 {total} 字节",
               "确认产物内容完整，不是空壳/样品")
    summary = str(task.get("summary") or "") if isinstance(task, dict) \
        else ""
    s = 20 if len(summary) >= 30 else 12 if len(summary) >= 10 else \
        5 if summary else 0
    checks.add("summary", "回执说明", s, 20,
               f"回执摘要 {len(summary)} 字",
               "回执写明产物用途、位置与自检结果")
    named = [p for p in exist if len(p.stem) >= 3
             and p.stem.lower() not in ("out", "output", "tmp", "test",
                                        "新建文件", "未命名")]
    s = 15 if named and len(named) == len(exist) else 8 if named else 0
    checks.add("naming", "文件命名", s, 15,
               "命名可识别" if s == 15 else "命名过于随意（out/tmp 等）",
               "文件名带业务含义与日期，如 报价单-2026-12-29.xlsx")
    text = "\n".join(_visible_plain(strip_hidden(_read_text(p))[0],
                                    exclude_blocks=False)
                     for p in exist)
    plain_len = len(re.sub(r"\s+", "", text))
    s = 10 if plain_len >= 800 or total >= 102400 else \
        6 if plain_len >= 200 or total >= 10240 else \
        3 if plain_len or total else 0
    checks.add("content", "内容充实度", s, 10,
               f"可读文本约 {plain_len} 字",
               "补齐产物内容，避免只有标题/一句话")
    if plain_len >= 200:
        _placeholder_cap(checks, text)


_EVALUATORS = {"document": _eval_document, "software": _eval_software,
               "drawing": _eval_drawing, "video": _eval_video,
               "data": _eval_data}


def _grade(score):
    if score >= 90:
        return "优"
    if score >= 80:
        return "良"
    if score >= 70:
        return "中"
    if score >= 60:
        return "及格"
    return "差"


def evaluate_task_output(task, artifacts, tier=DEFAULT_TIER):
    """规则评分一份交付物（检查真实文件本体，非 AI 判断）。

    task: 任务 dict（deliverable 锁定类型；title/goal/summary 辅助）；
    artifacts: 产物路径列表（字符串或 {"path": ...}，目录自动展开）；
    tier: standard/premium/flagship（或中文名），决定通过阈值。
    返回 score/threshold/passed/grade/issues/checks/caps/type/
    locked_type/type_match/artifacts（含 sha256）/artifact_digest/
    metrics/source 等。审查时应复评并核对 artifact_digest。
    """
    tier_key = normalize_tier(tier)
    info = QUALITY_TIERS[tier_key]
    paths = _artifact_paths(artifacts)
    locked = locked_deliverable_type(task)
    dtype = locked or detect_deliverable_type(task, artifacts)
    checks = _Checks()

    if not paths:
        summary = str(task.get("summary") or "") \
            if isinstance(task, dict) else ""
        checks.add("artifact_exists", "产物文件真实存在且非空", 0, 90,
                   "回执未登记任何产物文件",
                   "把产物写入本线 artifacts 目录并在回执登记真实路径")
        checks.add("summary", "回执说明",
                   10 if len(summary) >= 30 else 5 if summary else 0, 10,
                   f"回执摘要 {len(summary)} 字",
                   "回执写明产物用途、位置与自检结果")
    elif dtype == "other":
        _eval_other(task, paths, checks)
    else:
        _EVALUATORS[dtype](paths, checks, task)

    # 类型锁定核对：实际产物类型与锁定类型不符 → 低分封顶
    actual_types = artifact_deliverable_types(paths)
    type_match = True
    if locked and paths:
        compatible = {locked}
        if locked == "drawing":
            compatible.add("image_companion")  # 图纸预览图可作伴随
        if not (actual_types & compatible):
            type_match = False
            checks.cap(
                39, f"交付物类型不符：任务 deliverable 锁定为"
                    f"「{TYPE_STANDARDS[locked]['label']}」，实际产物为"
                    f"{sorted(actual_types) or '无'}，改名/换类型交付无效")
        elif locked == "drawing" and "drawing" not in actual_types:
            type_match = False
            checks.cap(49, "任务要求图纸但只交了预览图/说明，无图纸本体")
    # 魔数核对：扩展名与本体不一致 → 封顶
    sniff_issues = []
    for p in _existing(paths):
        issue = _sniff_mismatch(p)
        if issue:
            sniff_issues.append(f"{p.name}：{issue}")
    if sniff_issues:
        checks.cap(49, "文件本体与扩展名不一致：" +
                   "；".join(sniff_issues[:3]))
    if paths and not _existing(paths):
        checks.cap(20, "登记的产物路径不存在")

    hashes = artifact_hashes(paths)
    score = max(0, min(100, checks.score))
    issues = checks.issues
    if not paths:
        issues.insert(0, "无产物：回执没有登记任何产物文件，不能凭摘要放行")
    if checks.caps:
        checks.items.append({
            "key": "score_cap", "label": "抗刷分封顶",
            "score": 0, "max": 0, "passed": checks.cap_limit >= 100,
            "detail": "；".join(f"封顶 {limit} 分：{reason}"
                                for limit, reason in checks.caps),
            "suggestion": "按封顶原因整改后重新提交回执"})
    return {
        "score": score,
        "raw_score": checks.raw_score,
        "threshold": info["threshold"],
        "passed": score >= info["threshold"],
        "grade": _grade(score),
        "issues": issues,
        "checks": checks.items,
        "caps": [{"limit": limit, "reason": reason}
                 for limit, reason in checks.caps],
        "metrics": checks.metrics,
        "type": dtype,
        "type_label": TYPE_STANDARDS[dtype]["label"],
        "locked_type": locked,
        "actual_types": sorted(actual_types),
        "type_match": type_match,
        "subclass": checks.metrics.get("subclass"),
        "tier": tier_key,
        "tier_label": info["label"],
        "cost_hint": info["cost_hint"],
        "standard": TYPE_STANDARDS[dtype]["standard"],
        "checklist": list(TYPE_STANDARDS[dtype]["checklist"]),
        "artifacts": hashes,
        "artifact_digest": _combined_digest(hashes),
        "source": QUALITY_SOURCE,
        "evaluated_at": datetime.now().isoformat(timespec="seconds"),
    }


# ---------- 文档高级排版模板库（五类真实结构） ----------

DOCUMENT_TEMPLATES = {
    "proposal": {
        "key": "proposal", "label": "方案", "accent": "#1d4ed8",
        "accent_soft": "#dbeafe", "cover_subtitle": "解决方案建议书",
        "description": "项目/产品方案：背景、目标、方案设计、实施计划表、"
                       "预算表、风险清单，封面+目录+图表齐全",
        "sections": ["项目背景与目标", "现状分析", "方案设计",
                     "实施计划与里程碑", "预算与资源", "风险与应对",
                     "预期成果"],
        "required": ["封面", "目录", "方案架构图/图表", "实施计划表",
                     "预算表", "风险清单"],
    },
    "tender": {
        "key": "tender", "label": "招投标", "accent": "#991b1b",
        "accent_soft": "#fee2e2", "cover_subtitle": "投标文件",
        "description": "招投标文件：响应矩阵、偏离表、资质清单、技术与"
                       "商务响应、签章页，逐条对应招标要求",
        "sections": ["投标函", "资格证明文件", "技术响应", "商务响应",
                     "响应矩阵与偏离表", "业绩与案例", "售后服务承诺"],
        "required": ["封面（项目名/编号）", "目录", "响应矩阵", "偏离表",
                     "资质清单", "报价表", "签章页"],
    },
    "report": {
        "key": "report", "label": "报告", "accent": "#0f766e",
        "accent_soft": "#ccfbf1", "cover_subtitle": "研究报告",
        "description": "调研/分析报告：结论先行、数据图表、来源清单可"
                       "追溯、事实与推断分开",
        "sections": ["执行摘要", "研究背景与方法", "主要发现",
                     "数据分析", "结论与建议", "附录与来源"],
        "required": ["封面", "目录", "执行摘要", "数据图表",
                     "结论与建议", "来源清单"],
    },
    "quotation": {
        "key": "quotation", "label": "报价", "accent": "#b45309",
        "accent_soft": "#fef3c7", "cover_subtitle": "报价单",
        "description": "报价文件：明细表自动合计、金额大小写一致、"
                       "含税口径、付款条件、有效期、签章",
        "sections": ["报价说明", "报价明细", "商务条款", "付款与交付",
                     "质保与售后"],
        "required": ["封面", "报价明细表", "金额大小写", "含税口径说明",
                     "付款条件", "报价有效期", "签章"],
    },
    "contract": {
        "key": "contract", "label": "合同", "accent": "#374151",
        "accent_soft": "#e5e7eb", "cover_subtitle": "合同文本",
        "description": "合同文本：条款编号（第X条）、主体、标的、价款"
                       "大小写、违约责任、争议解决、签章页",
        "sections": ["合同主体", "标的与范围", "价款与支付",
                     "履行期限与方式", "双方权利义务", "违约责任",
                     "争议解决", "其他约定"],
        "required": ["封面", "目录", "条款编号", "金额大小写", "签章页",
                     "附件清单"],
    },
}
_TEMPLATE_ALIASES = {"方案": "proposal", "招投标": "tender", "投标": "tender",
                     "招标": "tender", "bid": "tender", "报告": "report",
                     "报价": "quotation", "quote": "quotation",
                     "合同": "contract"}


def normalize_template_kind(kind):
    key = str(kind or "").strip().lower()
    if key in DOCUMENT_TEMPLATES:
        return key
    return _TEMPLATE_ALIASES.get(key, "proposal")


def document_templates():
    """5 类文档模板元数据（界面选择/岗位提示词用）。"""
    return [dict(v) for v in DOCUMENT_TEMPLATES.values()]


def _esc(value):
    return _html.escape(str(value or ""), quote=True)


_CN_DIGITS = "零壹贰叁肆伍陆柒捌玖"
_CN_UNITS = ("", "拾", "佰", "仟")
_CN_BIG = ("", "万", "亿", "兆")


def amount_in_words_cn(amount):
    """金额大写（人民币）：1234.56 → 壹仟贰佰叁拾肆元伍角陆分。"""
    try:
        value = round(float(amount) + 1e-9, 2)
    except (TypeError, ValueError):
        return ""
    if value < 0:
        return "负" + amount_in_words_cn(-value)
    integer = int(value)
    cents = int(round((value - integer) * 100))
    if integer == 0:
        words = "零元"
    else:
        groups = []
        n = integer
        while n:
            groups.append(n % 10000)
            n //= 10000
        parts = []
        zero_pending = False
        for gi in range(len(groups) - 1, -1, -1):
            group = groups[gi]
            if group == 0:
                zero_pending = True
                continue
            if zero_pending and parts:
                parts.append("零")
            zero_pending = False
            digits = f"{group:04d}"
            group_words = ""
            inner_zero = False
            for i, ch in enumerate(digits):
                d = int(ch)
                unit = _CN_UNITS[3 - i]
                if d == 0:
                    inner_zero = True
                else:
                    if inner_zero and group_words:
                        group_words += "零"
                    inner_zero = False
                    group_words += _CN_DIGITS[d] + unit
            parts.append(group_words + _CN_BIG[gi])
        words = "".join(parts) + "元"
    if cents == 0:
        words += "整"
    else:
        jiao, fen = divmod(cents, 10)
        if jiao:
            words += _CN_DIGITS[jiao] + "角"
        elif integer:
            words += "零"
        if fen:
            words += _CN_DIGITS[fen] + "分"
    return words


def _norm_sections(kind, sections):
    tpl = DOCUMENT_TEMPLATES[kind]
    if not sections:
        # 空模板只给显式占位骨架，不生成套话填充冒充内容；
        # 占位检测会拦截，未填实不得过任何档。
        return [{"title": title, "bullets": [], "chart": None,
                 "subsections": [],
                 "body": f"【待填入：{title}的真实内容——写清事实、"
                         "数字、日期、责任人与依据】"}
                for title in tpl["sections"]]
    out = []
    for item in sections:
        if isinstance(item, dict):
            title = item.get("title") or item.get("heading") or "未命名章节"
            body = item.get("body") or item.get("content") or \
                item.get("paragraphs") or ""
            bullets = item.get("bullets") or item.get("items") or []
            chart = item.get("chart") or item.get("bars")
            subs = item.get("subsections") or []
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            title, body, bullets, chart, subs = item[0], item[1], [], None, []
        else:
            title, body, bullets, chart, subs = str(item), "", [], None, []
        if isinstance(body, (list, tuple)):
            body = "\n\n".join(str(x) for x in body)
        if not str(body).strip() and not bullets and not subs:
            body = f"【待填入：{title}的真实内容】"
        norm_subs = []
        for sub in subs:
            if isinstance(sub, dict):
                norm_subs.append({
                    "title": str(sub.get("title") or "小节"),
                    "body": str(sub.get("body") or sub.get("content")
                                or "")})
        out.append({"title": str(title), "body": str(body or ""),
                    "bullets": [str(b) for b in bullets],
                    "chart": chart, "subsections": norm_subs})
    return out


def _norm_tables(tables):
    out = []
    for item in tables or []:
        if isinstance(item, dict):
            headers = item.get("headers") or item.get("columns") or []
            rows = item.get("rows") or []
            caption = item.get("title") or item.get("caption") or ""
            section = item.get("section") or item.get("section_title") \
                or ""
        elif isinstance(item, (list, tuple)) and item:
            headers, rows, caption, section = item[0], item[1:], "", ""
        else:
            continue
        out.append({"caption": str(caption), "section": str(section),
                    "headers": [str(h) for h in headers],
                    "rows": [[str(c) for c in row] for row in rows
                             if isinstance(row, (list, tuple))]})
    return out


def _bar_chart_svg(title, pairs, accent):
    """条形图（内联 SVG）：数值全等/无数据不生成假图，返回占位区。"""
    clean = []
    for k, v in pairs or []:
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if fv > 0:
            clean.append((str(k), fv))
    clean = clean[:8]
    if len(clean) < 2 or len({v for _, v in clean}) < 2:
        return ('<figure class="chart"><div class="chart-empty">'
                '图表区：【待填入真实数据后生成图表】，数据来源与口径'
                '在图题中注明。</div>'
                '<figcaption>图：关键数据对比</figcaption></figure>')
    max_v = max(v for _, v in clean)
    bar_h, gap, label_w, chart_w = 26, 12, 150, 420
    height = len(clean) * (bar_h + gap) + 16
    rows = []
    for i, (label, value) in enumerate(clean):
        y = 8 + i * (bar_h + gap)
        w = max(4, chart_w * value / max_v)
        shown = f"{value:g}"
        rows.append(
            f'<text x="{label_w - 8}" y="{y + bar_h * 0.68:.0f}" '
            f'text-anchor="end" class="chart-label">{_esc(label)}</text>'
            f'<rect x="{label_w}" y="{y}" width="{w:.0f}" '
            f'height="{bar_h}" rx="4" fill="{accent}"/>'
            f'<text x="{label_w + w + 8:.0f}" y="{y + bar_h * 0.68:.0f}" '
            f'class="chart-value">{_esc(shown)}</text>')
    return (f'<figure class="chart"><svg width="640" height="{height}" '
            f'viewBox="0 0 640 {height}" role="img">'
            + "".join(rows) +
            f'</svg><figcaption>图：{_esc(title)}</figcaption></figure>')


def _chart_pairs(sections, tables):
    for sec in sections:
        chart = sec.get("chart")
        if isinstance(chart, dict) and chart.get("values"):
            labels = chart.get("labels") or \
                [f"项{i + 1}" for i in range(len(chart["values"]))]
            try:
                return chart.get("title") or "关键数据对比", \
                    list(zip(labels, chart["values"]))
            except (TypeError, ValueError):
                pass
        if isinstance(chart, (list, tuple)) and chart:
            try:
                return "关键数据对比", [(k, v) for k, v in chart]
            except (TypeError, ValueError):
                pass
    for table in tables:  # 从表格数值列生成条形图，数据与正文一致
        for col in range(1, len(table["headers"])):
            pairs = []
            for row in table["rows"]:
                if col >= len(row) or "合计" in row[0]:
                    continue
                num = _to_number(row[col])
                if num is not None and num > 0:
                    pairs.append((row[0], num))
            if len(pairs) >= 2 and len({v for _, v in pairs}) >= 2:
                return (table["caption"] or "关键数据对比"), pairs
    return "关键数据对比", []


_TABLE_SECTION_HINTS = (
    ("响应矩阵", "响应矩阵"), ("偏离", "响应矩阵"), ("资质", "资格"),
    ("报价", "商务"), ("明细", "报价明细"), ("付款", "价款"),
    ("预算", "预算"), ("风险", "风险"), ("实施", "实施"),
    ("阶段", "实施"), ("里程碑", "实施"), ("来源", "附录"),
    ("参考", "附录"), ("数据", "数据"), ("业绩", "业绩"),
    ("售后", "售后"), ("质保", "质保"), ("交付", "付款与交付"),
)


def _assign_tables(secs, tbls):
    """表格按章节归位：显式 section > 表题关键词 > 与章节标题重叠。"""
    assigned = {i: [] for i in range(len(secs))}
    for table in tbls:
        target = None
        wanted = table.get("section") or ""
        if wanted:
            for i, sec in enumerate(secs):
                if wanted in sec["title"] or sec["title"] in wanted:
                    target = i
                    break
        if target is None:
            caption = table["caption"]
            for word, sec_word in _TABLE_SECTION_HINTS:
                if word in caption:
                    for i, sec in enumerate(secs):
                        if sec_word in sec["title"]:
                            target = i
                            break
                if target is not None:
                    break
        if target is None:
            best_overlap = 0
            for i, sec in enumerate(secs):
                overlap = len(set(sec["title"]) & set(table["caption"]))
                if overlap > best_overlap:
                    best_overlap, target = overlap, i
            if best_overlap < 2:
                target = min(1, len(secs) - 1) if secs else 0
        if secs:
            assigned[target].append(table)
    return assigned


def _table_html(table, idx):
    caption = table["caption"] or f"明细表 {idx + 1}"
    head = "".join(f"<th>{_esc(h)}</th>" for h in table["headers"])
    rows = "".join("<tr>" + "".join(f"<td>{_esc(c)}</td>" for c in row)
                   + "</tr>" for row in table["rows"])
    return (f"<table><caption>表 {idx + 1}：{_esc(caption)}</caption>"
            f"<thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>")


def _skeleton_table(caption, headers):
    """缺失的真实结构骨架：单占位行，占位检测拦截未填实文档。"""
    return {"caption": caption, "section": "", "headers": headers,
            "rows": [["【待填入】"] + [""] * (len(headers) - 1),
                     ["【待填入】"] + [""] * (len(headers) - 1)]}


def _kind_structure_tables(kind, tbls):
    """五类真实结构：缺响应矩阵/偏离表/资质/明细/预算/风险/来源时
    补骨架占位表（填实前过不了门禁），已供给则不重复添加。"""
    captions = " ".join(t["caption"] for t in tbls)
    extra = []
    if kind == "tender":
        if "响应矩阵" not in captions:
            extra.append(_skeleton_table(
                "响应矩阵（逐条对应招标要求）",
                ["招标要求条款", "响应内容", "偏离情况", "证明材料页码"]))
        if "偏离" not in captions:
            extra.append(_skeleton_table(
                "偏离表", ["条款号", "招标要求", "投标响应", "偏离说明"]))
        if "资质" not in captions:
            extra.append(_skeleton_table(
                "资质清单", ["资质名称", "证书编号", "有效期", "页码"]))
    elif kind == "quotation":
        if not any(w in captions for w in ("明细", "报价")):
            extra.append(_skeleton_table(
                "报价明细", ["项目", "规格", "数量", "单价（元）",
                             "金额（元）"]))
    elif kind == "proposal":
        if not any(w in captions for w in ("实施", "阶段", "里程碑")):
            extra.append(_skeleton_table(
                "实施计划表", ["阶段", "主要工作", "交付物", "完成日期"]))
        if "预算" not in captions:
            extra.append(_skeleton_table(
                "预算表", ["费用项", "金额（元）", "口径说明"]))
        if "风险" not in captions:
            extra.append(_skeleton_table(
                "风险清单", ["风险", "影响", "应对措施", "责任人"]))
    elif kind == "report":
        if not any(w in captions for w in ("来源", "参考")):
            extra.append(_skeleton_table(
                "来源清单", ["来源名称", "发布日期", "引用位置"]))
    return extra


def _quotation_total_html(tbls):
    """报价明细自动合计 + 金额大小写（与明细表勾稽）。"""
    for table in tbls:
        if not any(w in table["caption"] for w in ("明细", "报价")):
            continue
        amount_col = None
        for i, h in enumerate(table["headers"]):
            if re.search(r"金额|小计|总价|合价", h):
                amount_col = i
        if amount_col is None:
            continue
        total = 0.0
        found = False
        for row in table["rows"]:
            if row and re.search(r"合计|总计", row[0]):
                continue
            if amount_col < len(row):
                val = _to_number(row[amount_col])
                if val is not None:
                    total += val
                    found = True
        if found:
            return (f'<p class="amount">报价合计（小写）：'
                    f'¥{total:,.2f}；合计（大写）：人民币'
                    f'{amount_in_words_cn(total)}。</p>')
    return ""


_CN_NUM = "一二三四五六七八九十"


def _section_heading(kind, idx, title):
    if kind == "contract":
        num = _CN_NUM[idx] if idx < len(_CN_NUM) else str(idx + 1)
        return f"第{num}条 {title}"
    return f"{idx + 1}. {title}"


_CSS = """
@page { size: A4; margin: 22mm 18mm 20mm 18mm;
  @top-center { content: "__DOCTITLE__"; font-size: 9pt; color: #6b7280;
    font-family: "Microsoft YaHei", "PingFang SC", sans-serif; }
  @bottom-center { content: "第 " counter(page) " 页 / 共 " counter(pages)
    " 页"; font-size: 9pt; color: #6b7280;
    font-family: "Microsoft YaHei", "PingFang SC", sans-serif; } }
* { box-sizing: border-box; }
body { margin: 0; color: #1f2937; line-height: 1.75; font-size: 11pt;
  font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC",
  sans-serif; background: #f3f4f6; }
.page { max-width: 820px; margin: 24px auto; background: #fff;
  padding: 56px 64px; box-shadow: 0 4px 24px rgba(0,0,0,.08); }
.cover { text-align: center; padding: 120px 40px 100px;
  border-top: 10px solid __ACCENT__; page-break-after: always; }
.cover h1 { font-size: 30pt; line-height: 1.35; margin: 28px 0 16px;
  color: #111827; }
.cover .subtitle { font-size: 14pt; color: #4b5563; }
.cover .meta { margin-top: 90px; color: #6b7280; font-size: 10.5pt;
  line-height: 2; }
.cover .rule { width: 72px; height: 4px; background: __ACCENT__;
  margin: 28px auto; border-radius: 2px; }
h2 { font-size: 16pt; color: __ACCENT__; margin: 34px 0 12px;
  padding-bottom: 8px; border-bottom: 2px solid __ACCENT_SOFT__;
  page-break-after: avoid; }
h3 { font-size: 13pt; color: #111827; margin: 22px 0 8px;
  page-break-after: avoid; }
p { margin: 8px 0; text-align: justify; text-indent: 2em; }
p.amount { text-indent: 0; font-weight: 700; color: #111827; }
ul { margin: 8px 0 8px 1.2em; padding: 0; }
li { margin: 4px 0; }
.toc { page-break-after: always; }
.toc h2 { border-bottom: 2px solid __ACCENT__; }
.toc ol { line-height: 2.1; font-size: 12pt; }
.toc a { color: #1f2937; text-decoration: none; }
table { width: 100%; border-collapse: collapse; margin: 14px 0 22px;
  font-size: 10.5pt; page-break-inside: avoid; }
caption { caption-side: top; text-align: left; font-weight: 700;
  color: #111827; padding-bottom: 8px; }
th { background: __ACCENT__; color: #fff; padding: 9px 10px;
  text-align: left; font-weight: 700; }
td { padding: 8px 10px; border-bottom: 1px solid #e5e7eb; }
tbody tr:nth-child(even) td { background: __ACCENT_SOFT__; }
.chart { margin: 18px 0; text-align: center; page-break-inside: avoid; }
.chart figcaption { color: #4b5563; font-size: 10pt; margin-top: 8px; }
.chart-label { font-size: 12px; fill: #374151; }
.chart-value { font-size: 12px; fill: #111827; font-weight: 700; }
.chart-empty { border: 1.5px dashed #9ca3af; border-radius: 8px;
  padding: 42px 20px; color: #6b7280; }
.sign-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 48px;
  margin-top: 32px; line-height: 2.4; }
.footer-note { margin-top: 48px; padding-top: 14px;
  border-top: 1px solid #e5e7eb; color: #6b7280; font-size: 9.5pt;
  text-align: center; }
@media print { body { background: #fff; }
  .page { box-shadow: none; margin: 0; max-width: none; padding: 0; } }
"""


def render_document_html(kind, title, subtitle="", sections=None,
                         tables=None):
    """生成打印精美 HTML：封面、目录、页眉页脚与页码 CSS、按章节
    归位的真实结构表格、条形图。空模板只给占位骨架（过不了门禁，
    填实后才可交付）；封面不写内部元信息，文末不加通用结论套话。"""
    kind = normalize_template_kind(kind)
    tpl = DOCUMENT_TEMPLATES[kind]
    title = str(title or tpl["cover_subtitle"])
    subtitle = str(subtitle or tpl["cover_subtitle"])
    secs = _norm_sections(kind, sections)
    tbls = _norm_tables(tables)
    tbls = tbls + _kind_structure_tables(kind, tbls)
    assigned = _assign_tables(secs, tbls)
    today = datetime.now().strftime("%Y 年 %m 月 %d 日")
    css = (_CSS.replace("__ACCENT_SOFT__", tpl["accent_soft"])
           .replace("__ACCENT__", tpl["accent"])
           .replace("__DOCTITLE__", _esc(title)[:60]))

    toc_items = "".join(
        f'<li><a href="#sec-{i + 1}">'
        f'{_esc(_section_heading(kind, i, sec["title"]))}</a></li>'
        for i, sec in enumerate(secs))
    chart_title, pairs = _chart_pairs(secs, tbls)
    chart_section = next(
        (i for i, sec in enumerate(secs)
         if any(w in sec["title"] for w in ("数据", "现状", "分析",
                                            "方案设计", "主要发现"))),
        min(1, len(secs) - 1) if secs and kind in ("proposal", "report")
        else None)
    body = []
    table_counter = 0
    all_text = " ".join(sec["body"] for sec in secs)
    for i, sec in enumerate(secs):
        body.append(f'<section id="sec-{i + 1}">'
                    f'<h2>{_esc(_section_heading(kind, i, sec["title"]))}'
                    f'</h2>')
        for para in [p.strip() for p in re.split(r"\n\s*\n", sec["body"])
                     if p.strip()]:
            body.append(f"<p>{_esc(para)}</p>")
        for sub in sec["subsections"]:
            body.append(f"<h3>{_esc(sub['title'])}</h3>")
            for para in [p.strip() for p in
                         re.split(r"\n\s*\n", sub["body"]) if p.strip()]:
                body.append(f"<p>{_esc(para)}</p>")
        if sec["bullets"]:
            body.append("<ul>" + "".join(
                f"<li>{_esc(b)}</li>" for b in sec["bullets"]) + "</ul>")
        for table in assigned.get(i, []):
            body.append(_table_html(table, table_counter))
            table_counter += 1
            if kind == "quotation" and \
                    any(w in table["caption"] for w in ("明细", "报价")):
                body.append(_quotation_total_html([table]))
        if i == chart_section and kind in ("proposal", "report",
                                           "tender"):
            if pairs or kind in ("proposal", "report"):
                body.append(_bar_chart_svg(chart_title, pairs,
                                           tpl["accent"]))
        body.append("</section>")

    # 签章页：招投标/报价/合同真实结构（签字线为表单留白，非占位套话）
    if kind in ("tender", "quotation", "contract"):
        if kind == "contract" and "大写" not in all_text and \
                "大写" not in " ".join(c for t in tbls for r in t["rows"]
                                       for c in r):
            body.append('<section id="amount"><h2>合同金额</h2>'
                        '<p>【待填入：合同金额（大写）与小写金额，'
                        '大小写须一致】</p></section>')
        left, right = {
            "tender": ("投标人（盖章）", "法定代表人或授权代表（签字）"),
            "quotation": ("报价单位（盖章）", "经办人（签字）"),
            "contract": ("甲方（盖章）", "乙方（盖章）"),
        }[kind]
        body.append(
            '<section id="sign"><h2>签章页</h2><div class="sign-grid">'
            f'<div>{left}：<br>签字：____________<br>'
            '日期：____年__月__日</div>'
            f'<div>{right}：<br>签字：____________<br>'
            '日期：____年__月__日</div></div></section>')

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{_esc(title)}</title>
<style>{css}</style>
</head>
<body>
<div class="page">
<header class="cover">
<div class="rule"></div>
<h1>{_esc(title)}</h1>
<div class="subtitle">{_esc(subtitle)}</div>
<div class="meta">编制日期：{today}</div>
</header>
<nav class="toc">
<h2>目录</h2>
<ol>{toc_items}</ol>
</nav>
<main>
{''.join(body)}
</main>
<footer class="footer-note">{_esc(title)} · {today}</footer>
</div>
</body>
</html>
"""


# ---------- 样品文档（五类各一份真实结构样品） ----------

_SAMPLE_PROPOSAL = {
    "title": "智能办公室产出质量体系建设方案",
    "subtitle": "解决方案建议书 · 高级排版模板样品",
    "sections": [
        {"title": "项目背景与目标",
         "body": "本方案面向一家 2026 年 12 月起步的一人公司：日常要处理"
                 "公司文件、采购比价、招投标方案、电气与机械图纸、软件开发"
                 "与视频制作 6 条业务线，专职人员只有 1 人，外包协作 3 人。"
                 "2026 年 12 月抽查的 18 份交付物中，7 份文档没有目录和页码，"
                 "4 份软件缺使用说明，3 份图纸标题栏不全，返工平均占用"
                 "0.5 天/份。\n\n"
                 "建设目标写成可验收的数字：2027 年 2 月 28 日前，对外交付"
                 "一次通过率从抽查的 61% 提高到 90% 以上；每份交付物发出前"
                 "完成 1 次规则评分并留存哈希记录；招投标文件按旗舰档 92 分"
                 "验收，客户方案按高级档 85 分验收，内部材料按标准档 70 分"
                 "验收。负责人为张伟，复核人为李娜，周例会每周一 09:30 核对"
                 "通过率与打回原因。",
         "bullets": ["目标一：交付物结构完整，封面、目录、页码、图表齐全",
                     "目标二：审查前自动过质量门禁，未达阈值不放行",
                     "目标三：打回问题沉淀为规则，30 天内同类问题复发率低于 10%"],
         "subsections": [{"title": "验收口径",
                          "body": "通过率按「审查一次通过份数/提交审查总份数」"
                                  "计算，统计周期为自然周；质量分来自规则"
                                  "评分记录，不采用自评分数。2027 年 1 月"
                                  "先跑 4 周基线，再与 2 月数据对比。"}]},
        {"title": "现状分析",
         "body": "对 2026 年 10 月至 12 月的 42 份交付物逐份登记后，问题"
                 "分布很集中：文档类 19 份中 11 份缺目录，平均篇幅只有"
                 "900 字；软件类 8 份中 5 份没有测试结果记录；图纸类 9 份中"
                 "6 份缺比例或单位；视频类 6 份中 4 份没有字幕文件。问题"
                 "不是能力不足，而是「做完」的口径有 4 种版本，审查时只能"
                 "凭经验放行。\n\n"
                 "成本账同样清楚：42 份交付物共返工 17 次，累计 8.5 人天，"
                 "按 800 元/人天折算约 6800 元；其中 3 次返工导致客户验收"
                 "推迟 2 天以上。相比之下，交付前按清单自检约 10 分钟/份，"
                 "42 份合计 7 小时。把检查前置并写成规则，是当前投入产出"
                 "比最高的一项改进，依据为内部台账《2026年四季度交付登记表》。",
         "bullets": ["文档问题占比最高：19 份中 11 份缺目录",
                     "软件缺测试记录 5/8，图纸缺比例单位 6/9",
                     "返工 17 次累计 8.5 人天，折算约 6800 元"]},
        {"title": "方案设计",
         "body": "方案由三层组成。第一层是质量档位：标准档 70 分、高级档"
                 "85 分、旗舰档 92 分，建线时选定并写入宪章，岗位开工前"
                 "就知道验收线。第二层是规则评分引擎：回执提交时检查真实"
                 "产物本体，文档查标题、目录、真实数据表、页码、图表数值、"
                 "占位套话与 AI 味三指标；软件查说明、结构化测试证据与"
                 "硬编码密钥；图纸数图元/实体；视频解析 MP4 时长、音轨与"
                 "字幕 cue 数；数据查重复行、空值与合计勾稽。\n\n"
                 "第三层是审查门禁与哈希绑定：评分记录产物 SHA-256，审查"
                 "通过时复评并核对哈希，产物被替换必须重新提交回执。文档"
                 "排版提供方案、招投标、报告、报价、合同 5 类模板，响应"
                 "矩阵、报价大小写、合同签章等真实结构内置，空模板带占位"
                 "标记过不了门禁。评分口径标注为规则检测，不冒充语义判断；"
                 "内容对错仍由审查岗位独立核对，依据 GB/T 8567-2006 的"
                 "文档编制要求组织章节。",
         "bullets": ["三档阈值：标准 70 分、高级 85 分、旗舰 92 分",
                     "规则评分查本体：注释藏词、重复灌水、假文件均封顶",
                     "审查复评+哈希绑定，产物替换须重交回执"]},
        {"title": "实施计划与里程碑",
         "body": "实施分 4 个阶段，2027 年 1 月 5 日启动，2 月 26 日验收。"
                 "阶段一用 5 天上线档位、类型锁定与规则评分，旧任务无评分"
                 "记录时兼容放行；阶段二用 4 天上线 5 类文档模板与样品，"
                 "各岗位用模板产出首批正式交付物并实际打印核对；阶段三用"
                 "6 天把能力包清单与评分口径对齐，岗位提示词统一带质量"
                 "要求；阶段四用 10 天跑真实业务数据，按周导出通过率、"
                 "打回原因与返工时长。\n\n"
                 "每个阶段设硬验收点：阶段一以对抗样本测试全绿为准，阶段二"
                 "以 5 类样品均达高级档为准，阶段三以 12 个岗位提示词抽查"
                 "合格为准，阶段四以一次通过率达到 85% 以上为准。任一阶段"
                 "未达标，先修复再进入下一阶段，不把隐患带进正式交付。",
         "bullets": ["阶段一：质量门禁后端与审查拦截，5 天",
                     "阶段二：文档模板库与样品验证，4 天",
                     "阶段三：能力包清单与岗位提示词对齐，6 天",
                     "阶段四：真实业务数据复盘，10 天"]},
        {"title": "预算与资源",
         "body": "预算分三档测算。标准档一次成稿加规则自检，单份成本约"
                 "120 元；高级档允许一轮整改，单份约 180 元；旗舰档多轮"
                 "打磨与复核，单份约 300 元。按每月 20 份交付物、其中高级档"
                 "12 份、旗舰档 3 份、标准档 5 份测算，月成本约 3660 元，"
                 "低于当前返工折算的月均 2267 元加延期损失。派活时按交付"
                 "对象选档，内部材料不用旗舰档，招投标不用标准档。\n\n"
                 "资源方面不新增软件采购：评分引擎与模板库为内置实现，零"
                 "第三方依赖，文件不出本机。人力投入集中在首周标准制定约"
                 "16 小时，之后每份交付增加自检约 10 分钟。预算逐笔登记在"
                 "《质量体系费用台账》，超支 15% 时先复盘档位选择。",
         "bullets": ["高级档为对客户交付默认档，单份约 180 元",
                     "旗舰档只用于招投标与对外发布，单份约 300 元",
                     "内置实现零采购，文件不出本机"]},
        {"title": "风险与应对",
         "body": "主要风险有三类。第一，标准过严拖慢交付：用分档解决，"
                 "内部材料走标准档，打回清单逐条给出改法，整改时限 1 个"
                 "工作日。第二，规则评分误判内容质量：评分只查结构、本体"
                 "与具体性，内容判断归审查岗位，评分记录标注规则检测口径。"
                 "第三，岗位绕过门禁：审查通过被系统拦截后只能整改或打回，"
                 "例外放行须负责人在审查意见中说明并留痕，2027 年 3 月"
                 "统一复盘例外记录。\n\n"
                 "量化监控指标共 4 个：一次通过率、平均返工次数、打回原因"
                 "前三位占比、例外放行次数。任一指标连续 2 周恶化，触发"
                 "阈值或检查项校准会议，参会人为张伟、李娜、王强。",
         "bullets": ["分档使用避免一刀切，内部材料不浪费预算",
                     "规则评分只查结构与本体，内容判断归审查岗位",
                     "门禁无后门，例外放行留痕并在 2027 年 3 月复盘"]},
        {"title": "预期成果",
         "body": "2027 年 2 月 26 日验收时应看到四项成果：5 类文档模板与"
                 "样品可直接复用；6 类交付物各有本体检查清单；审查记录含"
                 "评分、问题清单与产物哈希，可逐份追溯；一次通过率达到"
                 "90% 的目标有 4 周连续数据支撑。客户侧的直接变化是文件"
                 "有封面目录页码、报价大小写一致、图纸标题栏齐全、视频带"
                 "字幕与封面。\n\n"
                 "后续 90 天只做两件事：按打回原因分布补检查项，每月新增"
                 "不超过 3 项；把高频交付物沉淀为模板，目标新增 4 类。"
                 "2027 年 5 月 31 日做第二次复盘，用返工工时与客户反馈"
                 "决定是否把旗舰档扩展到全部对外交付。",
         "bullets": ["验收日：2027 年 2 月 26 日，一次通过率目标 90%",
                     "90 天内新增模板 4 类，检查项每月新增不超过 3 项"]},
    ],
    "tables": [
        {"title": "各类型交付物质量标准一览", "section": "方案设计",
         "headers": ["交付物类型", "核心检查项", "高级档阈值"],
         "rows": [["文档", "标题/目录/真实数据表/页码/AI味三指标", "85"],
                  ["软件", "说明/结构化测试/错误处理/密钥扫描", "85"],
                  ["图纸", "图元实体计数/标题栏/比例/单位/图层", "85"],
                  ["视频", "时长音轨解析/字幕cue/封面尺寸/码率", "85"],
                  ["数据", "表头/去重行/空值率/合计勾稽", "85"]]},
        {"title": "实施计划表", "section": "实施计划与里程碑",
         "headers": ["阶段", "主要工作", "天数", "完成日期"],
         "rows": [["阶段一", "质量门禁后端与审查拦截", "5", "2027-01-09"],
                  ["阶段二", "文档模板库与样品验证", "4", "2027-01-15"],
                  ["阶段三", "能力包清单与提示词对齐", "6", "2027-01-23"],
                  ["阶段四", "真实业务数据复盘", "10", "2027-02-26"]]},
        {"title": "预算表", "section": "预算与资源",
         "headers": ["档位", "单份成本（元）", "月份数", "月成本（元）"],
         "rows": [["标准档", "120", "5", "600"],
                  ["高级档", "180", "12", "2160"],
                  ["旗舰档", "300", "3", "900"]]},
        {"title": "风险清单", "section": "风险与应对",
         "headers": ["风险", "影响", "应对措施", "责任人"],
         "rows": [["标准过严拖慢交付", "延期 1-2 天", "分档使用+整改时限1天", "张伟"],
                  ["规则误判内容", "误放行", "内容判断归审查岗位", "李娜"],
                  ["绕过门禁", "质量失控", "例外留痕+月度复盘", "王强"]]},
    ],
}

_SAMPLE_TENDER = {
    "title": "配电柜及 PLC 控制系统采购投标文件",
    "subtitle": "投标文件 · 高级排版模板样品（项目编号 ZB-2026-118）",
    "sections": [
        {"title": "投标函",
         "body": "致华东明州科技有限公司采购部：恒远智能装备有限公司参加"
                 "项目编号 ZB-2026-118 的配电柜及 PLC 控制系统采购投标，"
                 "投标总价为人民币 486000 元，含 13% 增值税、运费与现场"
                 "调试费。投标有效期为 2027 年 1 月 29 日起 90 天，交货期"
                 "为合同签订后 35 天，质保期为验收合格后 24 个月。\n\n"
                 "我方承诺投标文件全部内容真实，资质证书在有效期内，"
                 "响应矩阵逐条对应招标文件第 3 章至第 6 章要求，偏离事项"
                 "已在偏离表如实列明共 2 项。若中标，我方在收到中标通知"
                 "5 个工作日内签订合同，并按招标文件第 2.4 条缴纳履约"
                 "保证金 24300 元。法定代表人刘洋，授权代表王强，联系"
                 "电话见资格证明文件第 2 页。",
         "bullets": ["投标总价 486000 元，含税 13%、运费与调试费",
                     "交货期 35 天，质保期 24 个月，有效期 90 天"],
         "subsections": [{"title": "承诺事项",
                          "body": "我方近 3 年无重大违法记录，未被列入"
                                  "失信被执行人名单，查询日期为 2026 年"
                                  "12 月 28 日，查询结果截图见资格证明"
                                  "文件第 9 页。"}]},
        {"title": "资格证明文件",
         "body": "营业执照统一社会信用代码见资质清单，注册资本 2000 万元，"
                 "成立于 2016 年 5 月 18 日，经营范围含电气设备制造与"
                 "自动化系统集成。安全生产许可证有效期至 2028 年 6 月"
                 "30 日，ISO 9001 质量管理体系证书编号为 QMS-2024-"
                 "0817，有效期至 2027 年 9 月 15 日。2025 年度审计报告"
                 "显示营业收入 3860 万元，资产负债率 42%。\n\n"
                 "项目经理张伟持有二级建造师证书（机电工程），近 5 年主持"
                 "同类项目 6 个；电气工程师李娜持有注册电气工程师证书；"
                 "PLC 工程师王强持有 CODESYS 培训结业证书。社保缴纳证明"
                 "覆盖上述 3 人最近 6 个月记录，见本章第 12 页至第 14 页。",
         "bullets": ["注册资本 2000 万元，2025 年营收 3860 万元",
                     "项目经理、电气工程师、PLC 工程师证书齐全"]},
        {"title": "技术响应",
         "body": "配电柜采用 GGD 型柜体，尺寸 800mm×600mm×2200mm，"
                 "防护等级 IP40，主母线额定电流 1600A，短路耐受电流"
                 "50kA/1s。断路器选用分断能力 65kA 的框架式产品，进线"
                 "回路配置多功能电表，计量精度 0.5 级，通讯接口为 "
                 "Modbus RTU，波特率 9600。柜内温升按 GB/T 7251.1-"
                 "2023 试验要求控制，满载温升不超过 65K。\n\n"
                 "PLC 采用支持 IEC 61131-3 的控制器，数字量输入 64 点、"
                 "输出 48 点，模拟量输入 16 路，扫描周期不大于 10ms。"
                 "程序含急停联锁、电机过载保护与断电恢复自检，急停响应"
                 "时间不大于 100ms。触摸屏 10.1 英寸，分辨率 1024×600，"
                 "历史报警保留 10000 条。调试含 72 小时连续运行测试，"
                 "测试记录随竣工资料交付。",
         "bullets": ["GGD 柜体 IP40，主母线 1600A，短路耐受 50kA/1s",
                     "PLC 数字量 64 入 48 出，急停响应不大于 100ms",
                     "72 小时连续运行测试，记录随竣工资料交付"]},
        {"title": "商务响应",
         "body": "付款方式响应招标文件第 5.2 条：合同签订后预付 30% 即"
                 "145800 元，设备到货验收后付 40% 即 194400 元，调试"
                 "验收合格后付 25% 即 121500 元，质保期满后付尾款 5%"
                 "即 24300 元。发票为增值税专用发票，税率 13%，开票"
                 "信息在合同附件中列明。\n\n"
                 "交货地点为采购方 2 号厂房配电室，运输保险由我方承担，"
                 "到货提前 3 天通知。培训包含操作培训 2 天、维护培训 "
                 "1 天，培训人数不超过 12 人，教材与签到表归档。备品"
                 "备件清单含熔断器 10 只、指示灯 20 只、中间继电器 8 只，"
                 "随设备一同交付。",
         "bullets": ["付款 30%/40%/25%/5%，金额分别为 145800/194400/"
                     "121500/24300 元",
                     "培训 3 天不超过 12 人，备件随设备交付"]},
        {"title": "响应矩阵与偏离表",
         "body": "响应矩阵逐条对应招标文件技术要求 23 条、商务要求 11 条，"
                 "每条注明响应结论、证明材料与页码。23 条技术要求中完全"
                 "响应 21 条、正偏离 2 条、无负偏离；11 条商务要求全部"
                 "响应。偏离表列明 2 项正偏离：触摸屏由 7 英寸提高到 "
                 "10.1 英寸，质保期由 18 个月延长到 24 个月，均不增加"
                 "投标总价。\n\n"
                 "废标条款逐条核对结果：投标保证金 10000 元已于 2026 年"
                 "12 月 27 日汇出，汇款凭证见本章末页；投标文件正本 "
                 "1 份、副本 4 份、电子版 U 盘 1 个，密封与签章按招标"
                 "文件第 2.6 条执行。开标时间为 2027 年 1 月 29 日 "
                 "09:00，地点为采购方 3 楼会议室。",
         "bullets": ["技术要求 23 条：完全响应 21 条、正偏离 2 条",
                     "商务要求 11 条全部响应，废标条款逐条核对"]},
        {"title": "业绩与案例",
         "body": "近 3 年同类业绩 6 项，合同总额 412 万元。其中 2025 年"
                 "3 月交付的食品厂配电改造项目合同额 96 万元，含 4 台"
                 "配电柜与 PLC 控制系统，验收结论为合格；2025 年 11 月"
                 "交付的物流园配电项目合同额 128 万元，工期 32 天，"
                 "客户评价为优。验收报告与合同关键页复印件见本章附件，"
                 "原件备查。\n\n"
                 "案例可核查联系人已在业绩表中列明，采购方可电话核实。"
                 "6 项业绩均无质量事故与工期索赔记录，质保期内故障响应"
                 "平均时长 3.5 小时，最长一次为 2026 年 4 月的变频器"
                 "参数恢复，用时 6 小时。",
         "bullets": ["近 3 年同类业绩 6 项，合同总额 412 万元",
                     "质保故障响应平均 3.5 小时"]},
        {"title": "售后服务承诺",
         "body": "质保期 24 个月内，故障报修后 2 小时内电话响应，省内"
                 "24 小时内到场，省外 48 小时内到场。质保期内每年免费"
                 "巡检 2 次，巡检内容含母线测温、端子紧固与 PLC 程序"
                 "备份，巡检报告 5 个工作日内提交。常用备件库存保持 "
                 "3 年，停产部件提前 6 个月通知并提供替代方案。\n\n"
                 "服务热线工作日 08:30 至 17:30 有工程师值守，夜间故障"
                 "转值班手机。服务满意度每半年回访 1 次，回访记录归档"
                 "备查。质保期外维修只收成本价，报价单逐项列明人工与"
                 "材料费用，经采购方确认后实施。",
         "bullets": ["2 小时电话响应，省内 24 小时到场",
                     "每年免费巡检 2 次，备件库存保持 3 年"]},
    ],
    "tables": [
        {"title": "资质清单", "section": "资格证明文件",
         "headers": ["资质名称", "证书编号", "有效期", "页码"],
         "rows": [["营业执照", "91320594MA1XXXXX01", "长期", "第3页"],
                  ["安全生产许可证", "苏JZ安许证字2025-0318", "2028-06-30", "第5页"],
                  ["ISO 9001证书", "QMS-2024-0817", "2027-09-15", "第7页"],
                  ["二级建造师（张伟）", "苏23220210817", "2027-12-31", "第11页"]]},
        {"title": "报价表", "section": "商务响应",
         "headers": ["项目", "数量", "单价（元）", "金额（元）"],
         "rows": [["GGD配电柜", "4台", "68500", "274000"],
                  ["PLC控制系统", "1套", "142000", "142000"],
                  ["安装调试与培训", "1项", "46000", "46000"],
                  ["备品备件", "1批", "24000", "24000"]]},
        {"title": "响应矩阵（逐条对应招标要求）",
         "section": "响应矩阵与偏离表",
         "headers": ["招标要求条款", "响应内容", "偏离情况", "证明材料页码"],
         "rows": [["3.1 柜体防护IP40", "GGD柜体IP40", "无偏离", "第18页"],
                  ["3.4 主母线1600A", "主母线1600A/50kA", "无偏离", "第19页"],
                  ["3.9 触摸屏7英寸", "10.1英寸1024×600", "正偏离", "第22页"],
                  ["5.2 付款30/40/25/5", "完全响应", "无偏离", "第31页"],
                  ["5.6 质保18个月", "质保24个月", "正偏离", "第34页"]]},
        {"title": "偏离表", "section": "响应矩阵与偏离表",
         "headers": ["条款号", "招标要求", "投标响应", "偏离说明"],
         "rows": [["3.9", "触摸屏7英寸", "10.1英寸", "正偏离，不加价"],
                  ["5.6", "质保18个月", "质保24个月", "正偏离，不加价"]]},
    ],
}

_SAMPLE_REPORT = {
    "title": "一人公司 AI 交付质量抽查报告",
    "subtitle": "研究报告 · 高级排版模板样品",
    "sections": [
        {"title": "执行摘要",
         "body": "2026 年 12 月 20 日至 28 日抽查 42 份交付物，一次通过率"
                 "为 61%，返工 17 次累计 8.5 人天。问题集中在三处：文档"
                 "缺目录与页码占 58%，软件缺测试记录占 62%，视频缺字幕"
                 "占 67%。结论是先补结构与本体检查，再谈内容打磨；预计"
                 "2027 年 2 月一次通过率可达到 85% 以上。\n\n"
                 "建议按优先级排 4 项：上线规则评分门禁、5 类文档模板、"
                 "审查哈希绑定、打回原因周复盘。每项给出责任人与日期，"
                 "见结论与建议章。报告数据来自内部台账与评分记录，来源"
                 "清单列于附录，事实与推断在正文中分开标注。",
         "bullets": ["抽查 42 份，一次通过率 61%，返工 8.5 人天",
                     "三类问题占比均超过 55%，先补结构与本体检查"],
         "subsections": [{"title": "核心数字",
                          "body": "文档 19 份平均 900 字，软件 8 份中 5 份"
                                  "无测试记录，图纸 9 份中 6 份缺比例或"
                                  "单位，视频 6 份中 4 份无字幕。返工折算"
                                  "成本约 6800 元。"}]},
        {"title": "研究背景与方法",
         "body": "抽查范围为 2026 年 10 月 1 日至 12 月 28 日登记的全部"
                 "对外交付物共 42 份，按类型分为文档 19 份、软件 8 份、"
                 "图纸 9 份、视频 6 份。方法为逐份登记结构要素与返工"
                 "记录，口径与质量门禁检查项一致；评分由规则引擎计算，"
                 "人工只登记事实，不做主观打分。样本量小，结论只适用于"
                 "本公司当前业务结构。\n\n"
                 "对照标准采用 GB/T 8567-2006 的文档章节要求与内部"
                 "《交付登记表》字段定义。统计时同一交付物多次返工按"
                 "次数计，工时按登记表填报值汇总，未登记工时的 3 次"
                 "返工按 0.5 天估算并在附录注明。",
         "bullets": ["样本 42 份：文档 19、软件 8、图纸 9、视频 6",
                     "口径与门禁检查项一致，人工只登记事实"]},
        {"title": "主要发现",
         "body": "发现一，结构缺失比内容错误更常见：42 份中 24 份因目录、"
                 "标题栏、字幕等结构要素缺失被打回，内容事实错误打回只有"
                 "5 份。发现二，检查口径不统一：4 个岗位对「做完」的定义"
                 "互不一致，同一份报价单在两个岗位的自检结论相反。发现三，"
                 "问题不沉淀：17 次返工中 9 次是重复问题，其中报价大小写"
                 "不一致出现 4 次。\n\n"
                 "推断部分单独标注：若结构检查前置到回执环节，预计可"
                 "减少约 60% 的返工次数，该比例来自 24 份结构打回占全部"
                 "打回的份额，未做对照实验，2027 年 1 月用 4 周数据验证。",
         "bullets": ["结构打回 24 份，内容错误打回 5 份",
                     "重复问题占返工 9/17，报价大小写出现 4 次"]},
        {"title": "数据分析",
         "body": "按类型看一次通过率：文档 53%（10/19），软件 50%（4/8），"
                 "图纸 67%（6/9），视频 83%（5/6）但视频样本只有 6 份，"
                 "置信区间宽。按月份看，10 月通过率 55%，11 月 60%，"
                 "12 月 65%，改善缓慢，说明靠经验提醒效果有限。返工工时"
                 "与篇幅无明显相关，与结构要素缺失数相关：缺失 3 项以上"
                 "的交付物平均返工 1.8 次，缺失 0 项的平均 0.2 次。\n\n"
                 "成本测算：返工 8.5 人天按 800 元/人天为 6800 元；规则"
                 "自检每份约 10 分钟，42 份合计 7 小时，按同口径约 700 元。"
                 "即使自检只能减少一半返工，季度净收益也约 2700 元，"
                 "尚未计入延期对客户关系的影响。",
         "bullets": ["文档通过率 53%，软件 50%，图纸 67%",
                     "结构缺失 3 项以上平均返工 1.8 次"]},
        {"title": "结论与建议",
         "body": "结论：当前质量问题的主因是结构与本体检查缺位，不是"
                 "内容能力。建议一，2027 年 1 月 9 日前上线规则评分门禁，"
                 "责任人张伟；建议二，1 月 15 日前上线 5 类文档模板，"
                 "责任人李娜；建议三，审查通过时复评并核对产物哈希，"
                 "1 月 23 日前完成，责任人王强；建议四，每周一 09:30 "
                 "复盘打回原因前三位，持续 8 周。\n\n"
                 "验收标准：2027 年 2 月连续 4 周一次通过率达到 85% 以上，"
                 "重复问题返工占比降到 20% 以下。若未达标，先检查档位"
                 "选择与模板使用率，再考虑调整阈值，不直接放宽门禁。",
         "bullets": ["四项建议均有责任人与日期，验收看 4 周连续数据",
                     "未达标先查执行，再议阈值"]},
        {"title": "附录与来源",
         "body": "附录含抽查登记表字段定义、3 次未登记工时返工的估算"
                 "说明、评分规则口径。来源清单逐项列明名称、发布日期与"
                 "引用位置，正文数字均可回溯到登记表行号。报告版本为 "
                 "V1.0，发布日期 2026 年 12 月 29 日，作者为研究岗位，"
                 "复核人为审查岗位。\n\n"
                 "局限说明：样本量 42 份且来自单一公司，视频类只有 6 份；"
                 "工时为自报数据，可能低估。后续每季度复查一次，样本"
                 "累计到 150 份后重新估计通过率目标。",
         "bullets": ["版本 V1.0，2026 年 12 月 29 日发布",
                     "样本局限已注明，季度复查"]},
    ],
    "tables": [
        {"title": "数据分析表：各类型一次通过率", "section": "数据分析",
         "headers": ["类型", "样本数", "一次通过", "通过率（%）"],
         "rows": [["文档", "19", "10", "53"],
                  ["软件", "8", "4", "50"],
                  ["图纸", "9", "6", "67"],
                  ["视频", "6", "5", "83"]]},
        {"title": "来源清单", "section": "附录与来源",
         "headers": ["来源名称", "发布日期", "引用位置"],
         "rows": [["内部台账《2026年四季度交付登记表》", "2026-12-28", "执行摘要、数据分析"],
                  ["GB/T 8567-2006 计算机软件文档编制规范", "2006-03-14", "研究背景与方法"],
                  ["质量门禁评分记录导出", "2026-12-28", "主要发现"]]},
    ],
}

_SAMPLE_QUOTATION = {
    "title": "配电柜及 PLC 控制系统报价单",
    "subtitle": "报价单 · 高级排版模板样品（报价编号 BJ-2026-047）",
    "sections": [
        {"title": "报价说明",
         "body": "报价编号 BJ-2026-047，报价日期 2026 年 12 月 29 日，"
                 "报价单位为恒远智能装备有限公司，客户为华东明州科技"
                 "有限公司。本报价含 13% 增值税、运费与现场调试费，不含"
                 "土建基础与外部电缆敷设。设备规格以明细表为准，柜体 "
                 "GGD 型 800mm×600mm×2200mm，防护等级 IP40，主母线"
                 "1600A。报价有效期至 2027 年 1 月 28 日，逾期需重新"
                 "确认铜排与断路器价格。\n\n"
                 "交货期为合同签订后 35 天，交货地点为客户 2 号厂房"
                 "配电室。验收按 GB/T 7251.1-2023 与双方确认的测试大纲"
                 "执行，含绝缘电阻、工频耐压与联锁功能 3 类试验，试验"
                 "记录随设备交付。经办人王强，联系电话见签章页。",
         "bullets": ["含税 13%、运费与调试费，有效期至 2027 年 1 月 28 日",
                     "交货期 35 天，验收含 3 类试验"],
         "subsections": [{"title": "口径说明",
                          "body": "单价为含税价，金额列为数量乘单价，"
                                  "合计与大写金额由明细自动勾稽；铜价"
                                  "波动超过 5% 时双方另行协商。"}]},
        {"title": "报价明细",
         "body": "明细共 5 项：配电柜 4 台、PLC 控制系统 1 套、触摸屏"
                 "1 台、安装调试与培训 1 项、备品备件 1 批。配电柜单价"
                 "68500 元含断路器与多功能电表；PLC 系统含控制器、"
                 "64 点数字量输入与 48 点输出模块及编程调试；培训含"
                 "操作 2 天与维护 1 天，不超过 12 人。\n\n"
                 "备品备件含熔断器 10 只、指示灯 20 只、中间继电器 8 只，"
                 "随设备一同交付并单独装箱。明细金额逐项勾稽，合计与"
                 "大写金额见表后，大小写不一致时以大写为准并重新出具"
                 "报价单。",
         "bullets": ["明细 5 项，金额逐项勾稽",
                     "备件单独装箱随设备交付"]},
        {"title": "商务条款",
         "body": "付款条件：合同签订后预付 30%，设备到货验收后付 40%，"
                 "调试验收合格后付 25%，质保期满后付尾款 5%。发票为"
                 "增值税专用发票，税率 13%，每笔付款前 5 个工作日开具。"
                 "逾期付款按日万分之三计违约金，累计不超过合同额的 5%。\n\n"
                 "报价有效期内客户确认订单即锁定价格；规格变更须书面"
                 "确认，变更增减金额以补充报价单列明。知识产权方面，"
                 "PLC 程序源文件随验收交付，客户可在本项目范围内使用"
                 "与备份。",
         "bullets": ["付款 30%/40%/25%/5%，增值税专用发票 13%",
                     "规格变更书面确认，补充报价单列明"]},
        {"title": "付款与交付",
         "body": "交付分两批：配电柜 4 台在合同签订后 30 天内到货，PLC "
                 "控制系统与触摸屏在 35 天内到货并完成联调。到货提前 "
                 "3 天通知客户准备卸货场地，运输保险由报价方承担。"
                 "现场调试 5 天，含上电测试、联锁验证与 72 小时连续"
                 "运行观察。\n\n"
                 "验收文件含出厂试验报告、合格证、图纸 2 套与操作维护"
                 "手册 2 册。验收不合格项在 7 天内整改复验，复验仍不"
                 "合格的，客户有权退货并要求退还已付款。",
         "bullets": ["分两批交付，35 天内完成联调",
                     "验收文件含试验报告、图纸 2 套、手册 2 册"]},
        {"title": "质保与售后",
         "body": "质保期为验收合格后 24 个月。质保期内故障 2 小时内电话"
                 "响应，省内 24 小时到场，省外 48 小时到场；每年免费"
                 "巡检 2 次，含母线测温与端子紧固，巡检报告 5 个工作日"
                 "内提交。易损件熔断器与指示灯质保 6 个月。\n\n"
                 "质保期外维修只收成本价，报价逐项列明人工与材料，经"
                 "客户确认后实施。常用备件库存保持 3 年，停产部件提前"
                 "6 个月通知。服务热线工作日 08:30 至 17:30 有工程师"
                 "值守。",
         "bullets": ["质保 24 个月，每年免费巡检 2 次",
                     "备件库存保持 3 年"]},
    ],
    "tables": [
        {"title": "报价明细表", "section": "报价明细",
         "headers": ["项目", "规格", "数量", "单价（元）", "金额（元）"],
         "rows": [["GGD配电柜", "800×600×2200mm IP40", "4台", "68500", "274000"],
                  ["PLC控制系统", "64入48出 IEC 61131-3", "1套", "142000", "142000"],
                  ["触摸屏", "10.1英寸 1024×600", "1台", "8600", "8600"],
                  ["安装调试与培训", "调试5天 培训3天", "1项", "46000", "46000"],
                  ["备品备件", "熔断器/指示灯/继电器", "1批", "24000", "24000"]]},
    ],
}

_SAMPLE_CONTRACT = {
    "title": "配电柜及 PLC 控制系统采购合同",
    "subtitle": "合同文本 · 高级排版模板样品（合同编号 HT-2026-089）",
    "sections": [
        {"title": "合同主体",
         "body": "甲方为华东明州科技有限公司，住所地见营业执照，法定"
                 "代表人刘洋；乙方为恒远智能装备有限公司，法定代表人"
                 "陈强。合同编号 HT-2026-089，签订日期 2026 年 12 月 "
                 "29 日，签订地点为甲方 3 楼会议室。双方联系人：甲方"
                 "李娜，乙方王强，通知以书面送达对方联系人地址为准。\n\n"
                 "双方确认已阅读全部条款，附件清单共 3 项：技术规格书、"
                 "报价单 BJ-2026-047、验收测试大纲，附件与本合同具有"
                 "同等效力，冲突时以本合同正文为准。",
         "bullets": ["合同编号 HT-2026-089，附件 3 项"],
         "subsections": [{"title": "主体信息核对",
                          "body": "双方营业执照复印件作为附件存档，"
                                  "统一社会信用代码与开票信息一致，"
                                  "变更时提前 10 天书面通知。"}]},
        {"title": "标的与范围",
         "body": "标的为 GGD 配电柜 4 台、PLC 控制系统 1 套、触摸屏 "
                 "1 台及备品备件 1 批，规格以附件技术规格书为准：柜体"
                 "800mm×600mm×2200mm，防护 IP40，主母线 1600A，PLC "
                 "数字量 64 入 48 出。乙方负责供货、运输、安装调试与"
                 "培训 3 天，甲方负责提供配电室场地与外部电源接入点。\n\n"
                 "不含土建基础、外部电缆敷设与消防验收。范围变更须双方"
                 "书面确认，增减金额以补充协议列明，未经确认的新增工作"
                 "不计价。",
         "bullets": ["标的 4 台配电柜、1 套 PLC、1 台触摸屏",
                     "范围变更书面确认"]},
        {"title": "价款与支付",
         "body": "合同总价为人民币肆拾玖万肆仟陆佰元整（大写），小写 "
                 "¥494,600.00，含 13% 增值税、运费与调试费。付款分四期："
                 "签订后 5 个工作日内预付 30% 即 148380 元；到货验收后"
                 "付 40% 即 197840 元；调试验收合格后付 25% 即 123650 元；"
                 "质保期满后付尾款 5% 即 24730 元。每笔付款前乙方开具"
                 "等额增值税专用发票。\n\n"
                 "甲方逾期付款按日万分之三支付违约金，累计不超过合同"
                 "总价的 5%。乙方收款账户变更须加盖公章书面通知，口头"
                 "变更无效。",
         "bullets": ["总价大写肆拾玖万肆仟陆佰元整，小写 ¥494,600.00",
                     "四期付款 30%/40%/25%/5%"]},
        {"title": "履行期限与方式",
         "body": "乙方在合同签订后 30 天内交付配电柜，35 天内完成 PLC "
                 "系统到货与联调，交货地点为甲方 2 号厂房配电室。到货"
                 "提前 3 天通知，运输保险由乙方承担。安装调试 5 天，"
                 "含上电测试、联锁验证与 72 小时连续运行观察。\n\n"
                 "验收按附件测试大纲执行，甲方在收到验收申请后 7 天内"
                 "组织验收；逾期未验收且未提出书面异议的，视为验收"
                 "合格，但隐蔽缺陷除外。验收文件含试验报告、合格证、"
                 "图纸 2 套与手册 2 册。",
         "bullets": ["35 天内完成联调，验收申请后 7 天内验收"]},
        {"title": "双方权利义务",
         "body": "甲方义务：按期付款、提供场地与电源接入、指定验收"
                 "联系人李娜并在 3 个工作日内反馈验收意见。乙方义务："
                 "按规格供货、保证设备为全新未使用、提供 PLC 程序源"
                 "文件与备份、培训不超过 12 人并提交签到表。\n\n"
                 "乙方保证设备不侵犯第三方知识产权；因乙方原因导致"
                 "甲方停产的，乙方赔偿直接损失，上限为合同总价的 20%。"
                 "甲方可在本项目范围内使用与备份 PLC 程序。",
         "bullets": ["乙方交付程序源文件，甲方可备份使用"]},
        {"title": "违约责任",
         "body": "乙方逾期交货按日千分之一支付违约金，累计不超过合同"
                 "总价的 10%；逾期超过 30 天的，甲方有权解除合同并"
                 "要求退还已付款。设备质量不符合规格的，乙方在 7 天内"
                 "整改或更换，复验仍不合格的甲方有权退货。\n\n"
                 "甲方逾期付款违约金见价款与支付条。任一方违约导致"
                 "对方损失的，赔偿范围限于直接损失，法律另有规定的"
                 "除外。不可抗力发生后 5 天内书面通知对方并提供证明，"
                 "履行期限相应顺延。",
         "bullets": ["逾期交货日千分之一，上限合同总价 10%"]},
        {"title": "争议解决",
         "body": "争议先协商，协商期 15 天；协商不成的，提交甲方所在地"
                 "人民法院诉讼解决。争议期间无争议部分继续履行。合同"
                 "解释以中文文本为准，附件与正文冲突时以正文为准。\n\n"
                 "送达地址以合同主体条所列联系人地址为准，变更未通知"
                 "的按原地址送达视为有效。电子邮件送达以发送成功记录"
                 "为凭证，重要通知同时寄送纸质件。",
         "bullets": ["协商 15 天不成，提交甲方所在地法院"]},
        {"title": "其他约定",
         "body": "质保期为验收合格后 24 个月，质保期内每年免费巡检 "
                 "2 次，故障响应时限见报价单售后条款。合同一式 4 份，"
                 "甲乙双方各执 2 份，自双方盖章之日起生效。未尽事宜"
                 "以补充协议约定，补充协议与本合同同等效力。\n\n"
                 "附件清单：附件一技术规格书 6 页，附件二报价单 "
                 "BJ-2026-047 共 3 页，附件三验收测试大纲 4 页。签章页"
                 "在正文之后，双方盖章并由法定代表人或授权代表签字。",
         "bullets": ["合同一式 4 份，盖章生效，附件共 13 页"]},
    ],
    "tables": [
        {"title": "付款节点表", "section": "价款与支付",
         "headers": ["期次", "触发条件", "比例", "金额（元）"],
         "rows": [["第一期", "合同签订后5个工作日", "30%", "148380"],
                  ["第二期", "到货验收合格", "40%", "197840"],
                  ["第三期", "调试验收合格", "25%", "123650"],
                  ["第四期", "质保期满", "5%", "24730"]]},
    ],
}

_SAMPLES = {"proposal": _SAMPLE_PROPOSAL, "tender": _SAMPLE_TENDER,
            "report": _SAMPLE_REPORT, "quotation": _SAMPLE_QUOTATION,
            "contract": _SAMPLE_CONTRACT}
# 兼容旧引用
_SAMPLE_SECTIONS = _SAMPLE_PROPOSAL["sections"]
_SAMPLE_TABLES = _SAMPLE_PROPOSAL["tables"]


def generate_sample_document(path, kind="proposal"):
    """写一份样品文档 HTML（五类真实结构模板的实际效果），返回路径。
    样品内容具体可核对（数字/日期/责任人/来源齐全），应达高级档
    以上，可作为文档类产物的质量评分参照。"""
    kind = normalize_template_kind(kind)
    sample = _SAMPLES[kind]
    html_text = render_document_html(
        kind, sample["title"], sample["subtitle"],
        sections=sample["sections"], tables=sample["tables"])
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html_text, encoding="utf-8")
    return str(target)
