"""v1.5.4 GitHub 更新：检查/下载校验/保留数据/回滚（本地模拟 Release）。"""
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from app import updater
from app.errors import ValidationError


def make_portable_zip(path, version="9.9.9"):
    with zipfile.ZipFile(path, "w") as z:
        root = "智能办公室Agent-Windows便携版"
        z.writestr(f"{root}/智能办公室Agent.exe", b"new-exe")
        z.writestr(f"{root}/使用说明.txt", f"v{version}")
        z.writestr(f"{root}/_internal/app/version.py",
                   f'VERSION = "{version}"')
        for rel in ("_internal/run.py", "_internal/app/server.py",
                    "_internal/runtime/pythonw.exe",
                    "_internal/runtime/python312.dll",
                    "_internal/runtime/python312.zip",
                    "_internal/static/index.html"):
            z.writestr(f"{root}/{rel}", b"x")
        z.writestr(f"{root}/knowledge/知识库说明.txt", "新说明")
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class GithubUpdateTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.data = self.root / "data"
        self.data.mkdir()
        self.zip_path = self.root / "pkg.zip"
        self.sha = make_portable_zip(self.zip_path)
        updater.save_config(self.data, {"repo": "zhangsan/smart-office"})

    def tearDown(self):
        self.td.cleanup()

    def opener(self, req, timeout=30):
        url = req.full_url
        if url.endswith("/releases/latest"):
            body = {
                "tag_name": "v9.9.9", "body": "新版说明\n"
                f"智能办公室Agent-Windows便携版.zip SHA256: {self.sha}",
                "published_at": "2026-12-30T00:00:00Z",
                "html_url": "https://github.com/zhangsan/smart-office/releases/v9.9.9",
                "assets": [{
                    "name": "智能办公室Agent-Windows便携版.zip",
                    "size": self.zip_path.stat().st_size,
                    "browser_download_url":
                        "https://github.com/zhangsan/smart-office/releases/download/v9.9.9/pkg.zip",
                    "url": "https://api.github.com/repos/zhangsan/smart-office/releases/assets/1",
                }],
            }
            return FakeResp(json.dumps(body).encode())
        return FakeResp(self.zip_path.read_bytes())

    def test_default_repo_is_user_private_repo(self):
        fresh = self.root / "fresh-data"
        fresh.mkdir()
        self.assertEqual(updater.public_config(fresh)["repo"],
                         "ckck321/smart-office-agent")
        self.assertEqual(updater.DEFAULT_REPO,
                         "ckck321/smart-office-agent")

    def test_check_and_install_stage(self):
        checked = updater.check_update(self.data, opener=self.opener)
        self.assertTrue(checked["has_update"])
        self.assertTrue(checked["can_install"])
        self.assertEqual(checked["sha256"], self.sha)
        soft = self.root / "soft"
        soft.mkdir()
        job = updater.install_update(self.data, confirm=True,
                                     opener=self.opener, root=soft)
        self.assertEqual(job["status"], "restart_required")
        manifest = json.loads((soft / "update-pending.json")
                              .read_text(encoding="utf-8"))
        self.assertEqual(manifest["sha256"], self.sha)
        self.assertTrue((soft / ".update" / "update-v9.9.9.zip").is_file())

    def test_no_confirm_and_bad_repo(self):
        with self.assertRaises(ValidationError):
            updater.install_update(self.data, confirm=False,
                                   opener=self.opener)
        with self.assertRaises(ValidationError):
            updater.save_config(self.data, {"repo": "不是仓库"})
        cfg = updater.save_config(
            self.data, {"repo": "https://github.com/a/b.git",
                        "token": "secret-token"})
        self.assertEqual(cfg["repo"], "a/b")
        self.assertTrue(cfg["has_token"])
        self.assertNotIn("secret-token", json.dumps(cfg))

    def test_checksum_mismatch_rejected(self):
        def bad_opener(req, timeout=30):
            if req.full_url.endswith("/releases/latest"):
                return self.opener(req, timeout)
            return FakeResp(b"tampered")
        soft = self.root / "soft2"
        soft.mkdir()
        with self.assertRaises(ValidationError):
            updater.install_update(self.data, confirm=True,
                                   opener=bad_opener, root=soft)
        self.assertFalse((soft / "update-pending.json").exists())

    def test_apply_preserves_data_knowledge(self):
        soft = self.root / "soft3"
        (soft / "data").mkdir(parents=True)
        (soft / "knowledge").mkdir()
        for rel in updater.REQUIRED_PROGRAM_FILES:
            f = soft / rel; f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"old")
        (soft / "data" / "keep.txt").write_text("我的数据")
        (soft / "knowledge" / "keep.txt").write_text("我的知识")
        (soft / "智能办公室Agent.exe").write_bytes(b"old-exe")
        result = updater.apply_package(self.zip_path, soft)
        self.assertEqual((soft / "data" / "keep.txt").read_text(), "我的数据")
        self.assertEqual((soft / "knowledge" / "keep.txt").read_text(),
                         "我的知识")
        self.assertEqual((soft / "智能办公室Agent.exe").read_bytes(),
                         b"new-exe")
        self.assertTrue(Path(result["backup"]).is_dir())

    def test_safe_extract_rejects_traversal(self):
        evil = self.root / "evil.zip"
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("../evil.txt", "x")
            z.writestr("_internal/a.txt", "y")
        with self.assertRaises(ValidationError):
            updater.apply_package(evil, self.root / "soft4")
        self.assertFalse((self.root / "evil.txt").exists())

    def test_frontend_wiring(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / "static" / "index.html").read_text(encoding="utf-8")
        js = (root / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("btn-check-update", html)
        self.assertIn("检查更新", html)
        self.assertIn("ckck321/smart-office-agent", html)
        self.assertIn("/api/update/check", js)
        self.assertIn("/api/update/install", js)
        self.assertTrue((root / ".gitignore").is_file())
        self.assertTrue((root / ".github" / "workflows"
                         / "release.yml").is_file())


if __name__ == "__main__":
    unittest.main()


class VersionedPackageNameTest(unittest.TestCase):
    """v1.6.5：压缩包文件名带版本号，更新器认新名且兼容旧名。"""

    def test_build_and_release_names_carry_version(self):
        from app.version import VERSION_LABEL
        build = Path("packaging/build_portable.py").read_text(
            encoding="utf-8")
        release = Path("packaging/release.py").read_text(encoding="utf-8")
        self.assertIn(
            'f"智能办公室Agent-Windows便携版-{VERSION_LABEL}.zip"', build)
        self.assertIn(
            'f"智能办公室Agent-源码-{VERSION_LABEL}.zip"', build)
        self.assertIn(
            'f"智能办公室Agent-Windows便携版-{VERSION_LABEL}.zip"', release)
        self.assertIn(
            'f"智能办公室Agent-源码-{VERSION_LABEL}.zip"', release)
        self.assertRegex(VERSION_LABEL, r"^v\d+\.\d+\.\d+$")

    def test_select_asset_versioned_and_github_renamed(self):
        rel = {"tag_name": "v1.6.5", "assets": [
            {"name": "智能办公室Agent-源码-v1.6.5.zip"},
            {"name": "Agent-Windows-v1.6.5.zip"},
            {"name": "SHA256SUMS.txt"}]}
        self.assertEqual(updater.select_asset(rel)["name"],
                         "Agent-Windows-v1.6.5.zip")
        rel2 = {"tag_name": "v1.6.5", "assets": [
            {"name": "智能办公室Agent-源码-v1.6.5.zip"},
            {"name": "智能办公室Agent-Windows便携版-v1.6.5.zip"}]}
        self.assertEqual(
            updater.select_asset(rel2)["name"],
            "智能办公室Agent-Windows便携版-v1.6.5.zip")

    def test_select_asset_compat_old_name_never_source(self):
        rel = {"tag_name": "v1.6.4", "assets": [
            {"name": "智能办公室Agent-源码.zip"},
            {"name": "智能办公室Agent-Windows便携版.zip"}]}
        self.assertEqual(updater.select_asset(rel)["name"],
                         "智能办公室Agent-Windows便携版.zip")
        only_source = {"tag_name": "v1.6.5", "assets": [
            {"name": "智能办公室Agent-源码-v1.6.5.zip"}]}
        self.assertIsNone(updater.select_asset(only_source))
