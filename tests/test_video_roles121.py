import tempfile, unittest
from pathlib import Path
from app import capabilities as cap, optimizer, role_generator as rg
from app.store import Store
from app import tasks as tasks_mod

FIVE = {"professional_knowledge", "tool_skills", "deliverable_template",
        "quality_checklist", "pitfalls"}

class VideoRoles121Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()

    def test_video_category_and_packs(self):
        self.assertIn(("video", "视频制作"), cap.CATEGORIES)
        ids = {p["id"] for p in cap.CATALOG if p["category"] == "video"}
        for want in ("ffmpeg-edit", "faster-whisper", "edge-tts",
                     "pillow-cover", "remotion-motion",
                     "short-video-pipeline", "mobile-compress"):
            self.assertIn(want, ids)
        view = cap.catalog_view(self.root, category="video")
        self.assertEqual(view["total"], len(ids))
        self.assertTrue(all(p["skill_five"] for p in view["packs"]))

    def test_video_recommend_assigns_roles(self):
        r = cap.recommend(self.root,
            "批量做短视频：剪辑合成、字幕配音、封面，手机压缩版",
            [{"name": "制作"}, {"name": "审查"}])
        ids = [x["pack_id"] for x in r["recommendations"]]
        for want in ("ffmpeg-edit", "short-video-pipeline"):
            self.assertIn(want, ids)
        self.assertTrue(all(x["role"] for x in r["recommendations"]))

    def test_skill_five_complete_all_packs(self):
        for p in cap.CATALOG:
            self.assertEqual(set(p["skill_five"]), FIVE, p["id"])
            for k, v in p["skill_five"].items():
                self.assertTrue(v, (p["id"], k))

    def test_role_why_and_builtin_skills(self):
        biz = rg.parse_business({"name": "短视频线",
                                 "goal": "每周交付10条产品短视频"})
        roles = optimizer.enhance_roles(rg.deterministic_roles(biz), "video")
        self.assertGreaterEqual(len(roles), 5)
        for r in roles:
            self.assertIn("为什么设置", r["why_text"])
            self.assertTrue(r["why"]["problem"])
            self.assertTrue(r["why"]["if_missing"])
            self.assertIn("上游", r["why"]["upstream"])
            self.assertIn("下游", r["why"]["downstream"])
            self.assertEqual(set(r["builtin_skills"]) - {"capability_packs"},
                             FIVE)
            for k in FIVE:
                self.assertTrue(r["builtin_skills"][k], (r["name"], k))
            self.assertIn("专业知识", r["prompt"])

    def test_why_persists_and_pack_assign_merges_five(self):
        store = Store(self.root)
        line = store.create_line(name="视频线", goal="短视频", template="blank")
        biz = rg.parse_business({"name": "视频线", "goal": "交付短视频"})
        roles = optimizer.enhance_roles(rg.deterministic_roles(biz), "video")
        tasks_mod.save_roles(store, line["id"], roles)
        loaded = tasks_mod.list_roles(store, line["id"])
        self.assertTrue(all(r["why_text"] for r in loaded))
        out = cap.assign_packs(store, line["id"],
                               [{"pack_id": "ffmpeg-edit", "role": "配音与剪辑合成"}])
        self.assertEqual(len(out["assigned"]), 1)
        loaded = tasks_mod.list_roles(store, line["id"])
        merged = [r["builtin_skills"] for r in loaded
                  if "FFmpeg" in str(r["builtin_skills"].get(
                      "capability_packs", []))]
        self.assertTrue(merged)
        for k in FIVE:
            self.assertTrue(merged[0][k], k)

    def test_frontend_why_and_video_market(self):
        js = (Path(__file__).parent.parent / "static" / "app.js").read_text(
            encoding="utf-8")
        for s in ("为什么这么设置", "内置技能（五部分）",
                  "岗位技能五部分", "已手动修改岗位"):
            self.assertIn(s, js)

if __name__ == "__main__":
    unittest.main()
