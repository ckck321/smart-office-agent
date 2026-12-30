"""公司职能部门分类：会计/采购/行政/人事/工程/法律。"""
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from app import capabilities as cap
from app.role_generator import _infer_steps


class FunctionDepartmentsTest(unittest.TestCase):
    def test_categories_and_counts(self):
        counts = Counter(p["category"] for p in cap.CATALOG)
        self.assertEqual(counts["accounting"], 5)
        self.assertEqual(counts["admin"], 3)
        self.assertEqual(counts["hr"], 4)
        self.assertEqual(counts["engineering"], 4)
        self.assertEqual(counts["legal"], 4)
        self.assertGreaterEqual(counts["procurement"], 6)
        names = dict(cap.CATEGORIES)
        self.assertIn("不替代律师", names["legal"])

    def test_legal_disclaimer(self):
        for p in cap.CATALOG:
            if p["category"] == "legal":
                self.assertIn("律师", p["risk"], p["id"])

    def test_five_parts_and_roles(self):
        func_roles = {"会计", "采购", "行政", "人事", "工程", "法务"}
        for p in cap.CATALOG:
            if p["category"] in ("accounting", "admin", "hr",
                                 "engineering", "legal"):
                self.assertTrue(func_roles & set(p["roles"]), p["id"])
                for key in ("professional_knowledge", "tool_skills",
                            "deliverable_template", "quality_checklist",
                            "pitfalls"):
                    self.assertTrue(p["skill_five"][key], (p["id"], key))

    def test_recommend_matching(self):
        root = tempfile.mkdtemp()
        cases = {
            "帮我记账做财务报表和报税": "accounting-kit",
            "招聘筛选简历做考勤绩效": "recruiting-kit",
            "合同审查和合规风险": "contract-review-kit",
            "工程项目进度和图纸会审": "project-mgmt-kit",
            "行政公文会议纪要档案": "admin-doc-kit",
            "供应商比价采购合同库存": "supplier-kit",
        }
        for text, pack_id in cases.items():
            ids = {r["pack_id"] for r in cap.recommend(root, text)["recommendations"]}
            self.assertIn(pack_id, ids, text)

    def test_infer_steps_departments(self):
        def biz(goal):
            return {"name": "", "goal": goal, "description": "",
                    "process": "", "channel": ""}
        self.assertIn("记账", _infer_steps(biz("会计记账做报表"))[1])
        self.assertIn("简历", _infer_steps(biz("人事招聘"))[0])
        self.assertIn("合同", _infer_steps(biz("法务合同审查"))[0])

    def test_role_templates_in_frontend(self):
        js = Path("static/app.js").read_text(encoding="utf-8")
        for name in ("会计", "采购", "行政", "人事", "工程", "法务"):
            self.assertIn(f'name: "{name}"', js)


if __name__ == "__main__":
    unittest.main()
