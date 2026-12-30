"""销售分类：CRM/报价跟进/话术/竞品/合同回款/渠道。"""
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from app import capabilities as cap
from app.role_generator import _infer_steps


class SalesCategoryTest(unittest.TestCase):
    def test_category_and_count(self):
        counts = Counter(p["category"] for p in cap.CATALOG)
        self.assertEqual(counts["sales"], 9)
        self.assertEqual(len(cap.CATALOG), 120)
        self.assertIn("销售管理", dict(cap.CATEGORIES)["sales"])

    def test_packs_cover_six_areas(self):
        ids = {p["id"] for p in cap.CATALOG if p["category"] == "sales"}
        self.assertTrue({"crm-kit", "quote-followup-kit", "sales-script-kit",
                         "market-competitor-kit",
                         "sales-contract-payment-kit",
                         "channel-kit"} <= ids)

    def test_licenses_verified(self):
        by_id = {p["id"]: p for p in cap.CATALOG}
        self.assertIn("AGPL-3.0", by_id["espocrm"]["license"])
        self.assertIn("AGPL-3.0", by_id["twenty-crm"]["license"])
        self.assertIn("Enterprise", by_id["twenty-crm"]["license"])
        self.assertIn("GPL-3.0", by_id["mautic"]["license"])
        for pid in ("espocrm", "twenty-crm", "mautic"):
            self.assertEqual(by_id[pid]["tier"], "heavy")

    def test_five_parts_and_sales_role(self):
        for p in cap.CATALOG:
            if p["category"] == "sales":
                self.assertIn("销售", p["roles"], p["id"])
                for key in ("professional_knowledge", "tool_skills",
                            "deliverable_template", "quality_checklist",
                            "pitfalls"):
                    self.assertTrue(p["skill_five"][key], (p["id"], key))

    def test_recommend_matching(self):
        root = tempfile.mkdtemp()
        cases = {
            "销售客户管理CRM商机跟进": "crm-kit",
            "报价单跟进议价成交": "quote-followup-kit",
            "销售话术异议处理拜访": "sales-script-kit",
            "市场竞品分析客户画像": "market-competitor-kit",
            "销售合同回款应收账款催款": "sales-contract-payment-kit",
            "渠道经销商代理商价格体系": "channel-kit",
        }
        for text, pack_id in cases.items():
            recs = cap.recommend(root, text)["recommendations"]
            ids = {r["pack_id"] for r in recs}
            self.assertIn(pack_id, ids, text)
            role = next(r["role"] for r in recs if r["pack_id"] == pack_id)
            self.assertEqual(role, "销售", text)

    def test_infer_steps_sales(self):
        biz = {"name": "", "goal": "销售客户管理报价回款",
               "description": "", "process": "", "channel": ""}
        steps = _infer_steps(biz)
        self.assertIn("客户", steps[0])
        self.assertIn("回款", steps[2])

    def test_role_template_in_frontend(self):
        js = Path("static/app.js").read_text(encoding="utf-8")
        self.assertIn('name: "销售"', js)


if __name__ == "__main__":
    unittest.main()
