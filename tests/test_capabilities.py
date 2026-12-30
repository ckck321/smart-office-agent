import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from app import capabilities as cap
from app.errors import ValidationError
from app.store import Store
from app import tasks as tasks_mod

class CapabilitiesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()

    def test_catalog_complete(self):
        cats = {c for c, _ in cap.CATEGORIES}
        self.assertGreaterEqual(len(cap.CATALOG), 30)
        for p in cap.CATALOG:
            self.assertIn(p["category"], cats)
            for k in ("name","solves","roles","source_url","license",
                      "install","size","risk","verified_at","usage",
                      "deliverables","checklist"):
                self.assertTrue(p[k], (p["id"], k))
        covered = {p["category"] for p in cap.CATALOG}
        self.assertEqual(covered, cats)

    def test_recommend_tender(self):
        r = cap.recommend(self.root, "帮公司做招投标文件和方案编写，整理PDF标书",
                          [{"name":"制作"},{"name":"审查"}])
        ids = [x["pack_id"] for x in r["recommendations"]]
        self.assertIn("tender-kit", ids)
        self.assertTrue(all(x["reason"] for x in r["recommendations"]))

    def test_recommend_electrical_plc(self):
        r = cap.recommend(self.root, "生成电气图纸原理图，PLC用CODESYS结构化文本，Modbus通讯",
                          [{"name":"制作"}])
        ids = [x["pack_id"] for x in r["recommendations"]]
        for want in ("schemdraw", "iec61131", "pymodbus"):
            self.assertIn(want, ids)

    def test_install_status_and_confirm_gate(self):
        view = cap.catalog_view(self.root)
        by_id = {p["id"]: p for p in view["packs"]}
        self.assertEqual(by_id["tender-kit"]["install_status"]["status"], "ready")
        self.assertEqual(by_id["freecad"]["install_status"]["status"], "guide")
        r = cap.install_pack(self.root, "schemdraw", confirm=False)
        self.assertEqual(r["status"], "needs_confirm")
        r = cap.install_pack(self.root, "freecad", confirm=True)
        self.assertFalse(r["ok"]); self.assertIn("官方下载", r["message"])

    def test_assign_to_role_injects_pack(self):
        store = Store(self.root)
        line = store.create_line(name="投标线", goal="做标书", template="blank")
        roles = tasks_mod.list_roles(store, line["id"])
        out = cap.assign_packs(store, line["id"],
                               [{"pack_id":"tender-kit","role":"制作"}])
        self.assertEqual(len(out["assigned"]), 1)
        roles = tasks_mod.list_roles(store, line["id"])
        packs = [p for r in roles
                 for p in (r.get("capability_pack") or {}).get("open_source_packs", [])]
        self.assertEqual(packs[0]["id"], "tender-kit")
        lst = cap.line_assignments(self.root, line["id"])
        self.assertEqual(len(lst["assignments"]), 1)
        cap.unassign_pack(store, line["id"], "tender-kit",
                          out["assigned"][0]["role"])
        self.assertEqual(cap.line_assignments(self.root, line["id"])["assignments"], [])

    def test_custom_pack_validation(self):
        with self.assertRaises(ValidationError):
            cap.add_custom_pack(self.root, "not-a-url")
        fake = {"full_name":"o/r","description":"demo","html_url":"https://github.com/o/r",
                "license":{"spdx_id":"GPL-3.0"}}
        import io, json as _j
        class Resp:
            def __enter__(self): return self
            def __exit__(self,*a): pass
            def read(self, n=-1): return _j.dumps(fake).encode()
        class Opener:
            def open(self, req, timeout=None): return Resp()
        with patch.object(cap.urllib.request, "build_opener",
                          return_value=Opener()):
            r = cap.add_custom_pack(self.root, "https://github.com/o/r")
        self.assertIn("GPL", r["risk"])
        with self.assertRaises(ValidationError):
            with patch.object(cap.urllib.request, "build_opener",
                              return_value=Opener()):
                cap.add_custom_pack(self.root, "https://github.com/o/r")

    def test_prompt_includes_packs(self):
        from app.deerflow_adapter import _build_prompt
        cfg = {"name":"投标线","goal":"标书","roles":[
            {"name":"制作","role":"maker","capability_pack":{
                "open_source_packs":[{"name":"招投标文件编制包","license":"方法内置",
                "usage":["响应矩阵"],"checklist":["废标条款"],
                "install_status":"内置即用"}]}}]}
        prompt = _build_prompt(cfg, {"title":"t","goal":"g"})
        self.assertIn("开源能力包", prompt); self.assertIn("响应矩阵", prompt)

if __name__ == "__main__":
    unittest.main()
