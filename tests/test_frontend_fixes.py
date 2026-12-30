"""前端修复批断言：令牌/allow_local/草稿/折叠/UI/质量透明。

只读 static/ 三件套做契约断言（与既有前端测试同风格），
不依赖后端实现细节。
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / "static/app.js").read_text(encoding="utf-8")
HTML = (ROOT / "static/index.html").read_text(encoding="utf-8")
CSS = (ROOT / "static/style.css").read_text(encoding="utf-8")
OFFICE = (ROOT / "static/office3d.js").read_text(encoding="utf-8")


class TokenAndDownloadTest(unittest.TestCase):
    def test_all_fetch_carry_token(self):
        # fetch 只允许出现在 api()/apiDownload()/uploadMaterial()/kbImportFiles()/previewResult()，
        # 三处都必须带 X-MLA-Token
        fetches = [m.start() for m in re.finditer(r"\bfetch\(", JS)]
        self.assertEqual(len(fetches), 5, fetches)
        for pos in fetches:
            window = JS[max(0, pos - 900):pos + 500]
            self.assertIn("X-MLA-Token", window)

    def test_downloads_use_fetch_blob_not_bare_links(self):
        self.assertIn("async function apiDownload", JS)
        self.assertIn("resp.blob()", JS)
        self.assertIn("data-download-url", JS)
        # 产物/样品下载不再生成裸 <a href=url>
        self.assertNotIn("'<a href=\"' + esc(url)", JS)
        self.assertNotIn('href="\' + esc(url) + \'" target="_blank" rel="noopener">打开/下载', JS)


class AllowLocalAndFakeIpTest(unittest.TestCase):
    def test_allow_local_checkbox_three_places(self):
        self.assertEqual(HTML.count('name="allow_local"'), 3)
        self.assertIn("这是本地 / 内网模型", HTML)
        for token in ("f.allow_local.checked", "allow_local: allowLocal",
                      "allow_local: values.allow_local",
                      "f.elements.allow_local.checked"):
            self.assertIn(token, JS)

    def test_fake_ip_plain_language(self):
        self.assertIn("fakeIpNoteHtml", JS)
        self.assertIn("这不是内网地址，已按公网加密接口放行", JS)
        self.assertIn("如果你并没有使用代理", JS)

    def test_key_expiry_topbar_one_click(self):
        self.assertIn('id="key-expiry-strip"', HTML)
        self.assertIn('id="btn-key-recheck"', HTML)
        self.assertIn("refreshKeyExpiry", JS)
        self.assertIn("recheckExpiredKeys", JS)
        self.assertIn("verified_expired", JS)
        self.assertIn("不用重填", JS)


class WizardDispatchPoolTest(unittest.TestCase):
    def test_wizard_draft_autosave_restore(self):
        for token in ("mla-line-wizard-draft", "lwDraftSave", "lwDraftLoad",
                      "lwDraftClear", "已恢复上次未建完的草稿",
                      "清空草稿重填"):
            self.assertIn(token, JS)

    def test_dispatch_more_options_folded(self):
        self.assertIn('id="dispatch-more-options"', JS)
        self.assertIn("更多选项（交付物 / 优先级", JS)
        self.assertIn('id="task-more-options"', HTML)

    def test_assignee_real_roles_only(self):
        self.assertNotIn(
            "sel.innerHTML = '<option value=\"production\">制作</option>'", JS)
        self.assertIn("controllerOf", JS)
        self.assertIn("这条线还没有岗位，不能派活", JS)

    def test_pool_test_timeout_waiting_disabled(self):
        self.assertIn("已等待 ", JS)
        self.assertIn("timeoutMs: 90000", JS)
        self.assertIn("最多等 90 秒，超时会明确报错", JS)
        self.assertIn("b.disabled = true", JS)

    def test_settings_fold_when_not_ready(self):
        for card in ("model-pool-card", "sample-selfcheck-card",
                     "about-settings"):
            self.assertIn('id="%s"' % card, HTML)
        self.assertIn("applySetupFolds", JS)
        self.assertIn("userToggled", JS)

    def test_plain_terms(self):
        self.assertNotIn("接口地址 base_url", HTML)
        self.assertIn('id="setup-base-url-fold"', HTML)
        self.assertIn('id="line-base-url-fold"', HTML)
        self.assertIn('id="pool-base-url-fold"', HTML)
        self.assertNotIn("artifacts/materials", JS)
        self.assertIn("产物文件夹", JS)
        # 示例/样品命名统一：样品台账自检，不再叫样品线
        self.assertNotIn("样品线", HTML)
        self.assertIn("样品台账自检", HTML)

    def test_sandbox_unchecked_toast(self):
        self.assertIn("未保存：请先勾选", JS)
        self.assertIn("confirmEl.focus", JS)

    def test_capability_search_debounce_and_real_role(self):
        self.assertIn("capSearchTimer", JS)
        self.assertIn("setTimeout(loadCapabilities, 300)", JS)
        self.assertIn("data-cap-role-select", JS)
        self.assertIn("capRolesOf", JS)
        self.assertNotIn('data-cap-role="${esc((p.roles', JS)


class UiFixesTest(unittest.TestCase):
    def test_no_emoji_icons(self):
        for ch in ("🎙", "⏹", "⚠"):
            self.assertNotIn(ch, JS)
            self.assertNotIn(ch, HTML)
        self.assertIn("ICON_PATHS", JS)
        self.assertIn('icon("mic")', JS)

    def test_css_root_not_nested_pool_styles(self):
        root_block = CSS.split(":root{", 1)[1].split("\n}", 1)[0]
        self.assertNotIn(".pool-card", root_block)
        self.assertIn(".pool-card{", CSS)
        self.assertIn(".cap-grid{", CSS)
        self.assertIn(".cap-badges{", CSS)

    def test_quality_bar_solid_not_gradient(self):
        self.assertNotIn(
            "background:linear-gradient(90deg,var(--accent-strong),var(--ok))",
            CSS)
        self.assertNotIn(
            "background:linear-gradient(90deg,var(--warn),var(--bad))", CSS)

    def test_long_url_and_bubble_and_sidebar(self):
        self.assertIn("a{overflow-wrap:anywhere", CSS)
        self.assertIn("-webkit-line-clamp:2", CSS)
        self.assertIn(".brand-title{overflow-wrap:anywhere", CSS)
        self.assertIn("#office-stage-head{min-height:52px}", CSS)
        self.assertIn("chip.title", OFFICE)

    def test_cloud_theme_daylight_and_settheme(self):
        self.assertIn("hemiInt: 1.12", OFFICE)
        self.assertIn("pendantInt: 2.2", OFFICE)
        self.assertIn("if (!this.motion || !this.active)", OFFICE)
        self.assertIn("lights: {", OFFICE)  # snapshotState 暴露光照实测

    def test_office_empty_composition(self):
        self.assertIn("const empty = this.roles.length === 0", OFFICE)
        self.assertIn("this._extent = empty ? 7.6", OFFICE)

    def test_warning_dedup(self):
        self.assertIn("check-guidance-fold", JS)
        self.assertIn("详细说明", JS)


class QualityTransparencyTest(unittest.TestCase):
    def test_gate_score_composition(self):
        self.assertIn("分数构成（逐项：得分 / 满分，补齐约涨多少分）", JS)
        self.assertIn("补什么：", JS)
        self.assertIn("补齐约涨 ", JS)
        self.assertIn("抗刷分封顶", JS)
        self.assertIn("item.suggestion", JS)

    def test_wizard_dimension_gain(self):
        self.assertIn("lw-dim-gain", JS)
        self.assertIn("补什么：", JS)
        self.assertIn("d.suggestions", JS)


if __name__ == "__main__":
    unittest.main()
