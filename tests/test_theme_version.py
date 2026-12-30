"""右上角主题入口 + 软件版本号测试。

覆盖：版本单一来源 app/version.py 与界面静态兜底/README/桌面壳
version.go/versioninfo.json/installer.iss 一致；/api/version 与
setup/status 版本字段；主题经接口切换后 setup/status 同步且落库
持久化（右上角下拉与设置卡共用同一接口）；前端右上角控件接线
（顶栏位置、菜单五选项、两处同步、点外/Esc 关闭）。
运行：python3 -m unittest tests.test_theme_version -v
"""
import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app  # noqa: E402
from app import server  # noqa: E402
from app.store import Store  # noqa: E402
from app.version import APP_NAME, VERSION, VERSION_LABEL, version_info  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent


def read(rel):
    return (PROJECT / rel).read_text(encoding="utf-8")


class TestVersionSingleSource(unittest.TestCase):
    def test_version_value_and_package_export(self):
        self.assertRegex(VERSION, r"^\d+\.\d+\.\d+$")
        self.assertEqual(VERSION_LABEL, f"v{VERSION}")
        self.assertEqual(app.__version__, VERSION)
        info = version_info("/tmp/data")
        self.assertEqual(info, {"name": APP_NAME, "version": VERSION,
                                "version_label": VERSION_LABEL,
                                "data_dir": "/tmp/data"})

    def test_frontend_static_fallback_matches_source(self):
        html = read("static/index.html")
        fallbacks = re.findall(r"data-app-version>([^<]+)<", html)
        # 品牌区、侧栏底部、设置页「关于」三处兜底都与版本源一致
        self.assertGreaterEqual(len(fallbacks), 3)
        self.assertEqual(set(fallbacks), {VERSION_LABEL})
        self.assertIn('id="about-settings"', html)
        self.assertIn('id="about-data-dir"', html)
        js = read("static/app.js")
        self.assertIn('"/api/version"', js)
        self.assertIn("[data-app-version]", js)
        self.assertIn("document.title", js)

    def test_docs_and_installer_match_source(self):
        self.assertIn(f"版本 {VERSION_LABEL}", read("README.md"))
        self.assertIn(f"当前 {VERSION_LABEL}", read("docs/API.md"))
        iss = read("packaging/installer.iss")
        self.assertIn(f'#define MyAppVersion "{VERSION}"', iss)
        self.assertIn('#define MyAppExeName "智能办公室Agent.exe"', iss)

    def test_launcher_version_files_match_source(self):
        version_go = read("packaging/launcher/version.go")
        self.assertIn(f'const appVersion = "{VERSION}"', version_go)
        main_go = read("packaging/launcher/main.go")
        self.assertIn('"智能办公室 Agent v" + appVersion', main_go)
        info = json.loads(read("packaging/launcher/versioninfo.json"))
        parts = [int(p) for p in VERSION.split(".")]
        for key in ("FileVersion", "ProductVersion"):
            fv = info["FixedFileInfo"][key]
            self.assertEqual([fv["Major"], fv["Minor"], fv["Patch"]], parts)
        strings = info["StringFileInfo"]
        self.assertEqual(strings["ProductName"], APP_NAME)
        self.assertEqual(strings["FileDescription"], APP_NAME)
        self.assertEqual(strings["FileVersion"], VERSION)
        self.assertEqual(strings["ProductVersion"], VERSION)
        self.assertEqual(strings["OriginalFilename"], "智能办公室Agent.exe")
        self.assertEqual(info["IconPath"], "app.ico")
        # 图标+版本资源 syso 已生成（goversioninfo），不再用旧 rsrc 文件
        self.assertTrue((PROJECT / "packaging/launcher"
                         / "resource_windows_amd64.syso").is_file())
        self.assertFalse((PROJECT / "packaging/launcher"
                          / "rsrc_windows_amd64.syso").exists())


class TestTopbarThemeSwitcherWiring(unittest.TestCase):
    def test_switcher_in_topbar_next_to_display_toggles(self):
        html = read("static/index.html")
        topbar = html[html.index('id="topbar"'):html.index("</header>")]
        self.assertIn('id="theme-switcher-btn"', topbar)
        self.assertIn('id="theme-switcher-label"', topbar)
        self.assertIn('id="theme-switcher-dot"', topbar)
        self.assertIn('id="theme-menu"', topbar)
        # 主题控件在 3D 场景/动效开关旁（其之前），所有页面共用顶栏
        self.assertLess(topbar.index('id="theme-switcher-btn"'),
                        topbar.index('id="toggle-3d"'))
        self.assertLess(topbar.index('id="theme-switcher-btn"'),
                        topbar.index('id="toggle-motion"'))

    def test_frontend_sync_and_menu_behavior(self):
        js = read("static/app.js")
        for needle in ("bindThemeSwitcher", "renderThemeMenu",
                       "syncThemeUI", "closeThemeMenu",
                       "theme-menu-item", "menuitemradio",
                       "主题 · ", "aria-expanded", '"Escape"',
                       'closest(".theme-switcher")'):
            self.assertIn(needle, js)
        # applyTheme 统一同步两处；菜单与设置卡共用 selectTheme 落库
        self.assertIn("syncThemeUI(valid);", js)
        self.assertIn('api("PUT", "/api/setup/theme"', js)
        # 五个主题选项齐全
        for theme_id, label in (("ink", "墨夜"), ("cloud", "云白"),
                                ("forest", "森系"), ("sunset", "落日"),
                                ("system", "跟随系统")):
            self.assertIn(f'["{theme_id}", "{label}"', js)
        css = read("static/style.css")
        for needle in (".theme-switcher-btn", ".theme-menu{",
                       ".theme-menu-item.selected", ".theme-dot-ink",
                       ".theme-dot-cloud", ".theme-dot-forest",
                       ".theme-dot-sunset", ".theme-dot-system",
                       ".version-chip", ".app-version-line"):
            self.assertIn(needle, css)


class TestVersionAndThemeApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        vendor = self.root / "vendor" / "deer-flow"
        (vendor / "backend").mkdir(parents=True)
        (vendor / "frontend").mkdir(parents=True)
        (vendor / "config.example.yaml").write_text("sandbox: {}\n")
        (vendor / "LICENSE").write_text("MIT\n")
        self.store = Store(self.root / "data")
        self.app = server.App(store=self.store, project_root=self.root)
        self.httpd = server.make_server(port=0, app=self.app)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self.httpd.shutdown)

    def req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json",
                   "X-MLA-Token": self.app.local_token}
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data,
            method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_version_api_and_setup_status_consistent(self):
        code, body = self.req("GET", "/api/version")
        self.assertEqual(code, 200)
        self.assertEqual(body["name"], APP_NAME)
        self.assertEqual(body["version"], VERSION)
        self.assertEqual(body["version_label"], VERSION_LABEL)
        self.assertEqual(body["data_dir"], str(self.store.root))
        code, status = self.req("GET", "/api/setup/status")
        self.assertEqual(code, 200)
        self.assertEqual(status["version"], VERSION_LABEL)
        self.assertEqual(status["app"]["version"], VERSION)
        self.assertEqual(status["app"]["name"], APP_NAME)
        self.assertEqual(status["app"]["data_dir"], body["data_dir"])

    def test_theme_switch_syncs_status_and_persists(self):
        # 右上角下拉与设置卡都走 PUT /api/setup/theme；
        # 切换后 GET theme 与 setup/status 必须一致（两处同步的数据源）
        for theme in ("sunset", "cloud", "system", "ink"):
            code, body = self.req("PUT", "/api/setup/theme",
                                  {"theme": theme})
            self.assertEqual((code, body["theme"]), (200, theme))
            code, got = self.req("GET", "/api/setup/theme")
            self.assertEqual(got["theme"], theme)
            code, status = self.req("GET", "/api/setup/status")
            self.assertEqual(status["theme"]["theme"], theme)
        # 落库持久化：重开 Store 仍是最后选择
        self.assertEqual(Store(self.root / "data")
                         .get_theme_settings()["theme"], "ink")
        code, _ = self.req("PUT", "/api/setup/theme", {"theme": "neon"})
        self.assertEqual(code, 400)
        code, got = self.req("GET", "/api/setup/theme")
        self.assertEqual(got["theme"], "ink")


if __name__ == "__main__":
    unittest.main()
