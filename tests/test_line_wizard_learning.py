"""v1.1 新建线深度改造测试：七步向导后端、线宪章、防跑偏校验、
建线质量评分、白话优化双轨、岗位能力包、自学习闭环、替用户想到的优化。
运行：python3 -m unittest tests.test_line_wizard_learning -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import charter, learning, optimizer, server, tasks as tasks_mod  # noqa: E402
from app.deerflow_adapter import _build_prompt  # noqa: E402
from app.errors import ValidationError  # noqa: E402
from app.store import Store  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def good_roles():
    return [
        {"role": "controller", "name": "总控", "responsibility": "拆目标派单",
         "scope_out": "不做交付物", "inputs": "任务单", "outputs": "子任务单",
         "deliverable": "子任务单与汇总", "acceptance": "子任务齐全可追溯",
         "tools": "任务单", "reports_to": "用户（老板）"},
        {"role": "production", "name": "制作", "responsibility": "整理台账",
         "scope_out": "不改原始金额", "inputs": "票据", "outputs": "台账",
         "deliverable": "台账 Excel", "acceptance": "金额逐笔勾稽一致",
         "tools": "校验引擎", "reports_to": "总控"},
        {"role": "review", "name": "审查", "responsibility": "独立审查",
         "scope_out": "不替制作改交付物", "inputs": "台账", "outputs": "结论",
         "deliverable": "审查结论", "acceptance": "逐条核对检查项",
         "tools": "检查清单", "reports_to": "总控"},
    ]


class CharterScoreTest(unittest.TestCase):
    def test_template_scores_high_blank_low(self):
        for key in ("invoice_ocr", "ecommerce_content", "research_report"):
            c = charter.parse_charter(
                charter.TEMPLATE_CHARTERS[key]["charter"])
            self.assertGreaterEqual(charter.score_charter(c)["total"], 85, key)
        blank = charter.score_charter(charter.parse_charter({"name": "x"}))
        self.assertLess(blank["total"], 50)
        self.assertIn("规则评分", blank["source"])
        self.assertEqual(len(blank["dimensions"]), 5)

    def test_vague_goal_suggestions_with_apply(self):
        score = charter.score_charter(charter.parse_charter(
            {"name": "x", "goal": "做好相关工作"}))
        self.assertTrue(any(s["apply"] for s in score["suggestions"]))

    def test_validate_roles_plan_rejects_bad(self):
        self.assertTrue(charter.validate_roles_plan(good_roles())["ok"])
        bad = good_roles()
        bad[1]["deliverable"] = ""
        result = charter.validate_roles_plan(bad)
        self.assertFalse(result["ok"])
        self.assertTrue(any("交付物" in e for e in result["errors"]))
        no_review = [r for r in good_roles() if r["role"] != "review"]
        self.assertFalse(charter.validate_roles_plan(no_review)["ok"])
        self_accept = good_roles()
        self_accept[1]["acceptance"] = "自行验收通过即可"
        self.assertFalse(charter.validate_roles_plan(self_accept)["ok"])
        cycle = good_roles()
        cycle[0]["reports_to"] = "制作"
        cycle[1]["reports_to"] = "总控"
        self.assertFalse(charter.validate_roles_plan(cycle)["ok"])

    def test_deviation_check(self):
        c = charter.parse_charter(
            charter.TEMPLATE_CHARTERS["invoice_ocr"]["charter"])
        ch = charter.build_charter(c)
        ok = charter.deviation_check(ch, "整理本月发票台账", "校验金额")
        self.assertEqual(ok["level"], "none")
        bad = charter.deviation_check(ch, "写一首情诗", "浪漫一点")
        self.assertEqual(bad["level"], "high")
        self.assertIn("跑偏", bad["warning"])


class OptimizerTest(unittest.TestCase):
    def test_plain_language_invoice(self):
        c = charter.parse_charter(
            {"name": "发票线", "goal": "帮我把发票整理好别出错"})
        result = optimizer.optimize(c, good_roles())
        self.assertEqual(result["method"], "template")
        self.assertIn("模板优化", result["method_label"])
        self.assertGreater(result["quality_after"]["total"],
                           result["quality_before"]["total"])
        self.assertIn("台账", result["optimized"]["deliverable"])
        self.assertGreaterEqual(
            len(result["optimized"]["acceptance_checks"]), 3)
        # 不编造渠道
        self.assertIn("待确认", result["optimized"]["channel"])
        # 能力包
        pack = result["roles"][1]["capability_pack"]
        self.assertTrue(pack["quality_checklist"])
        self.assertTrue(pack["pitfalls"])
        self.assertIn("岗位能力包", result["roles"][1]["prompt"])

    def test_original_preserved_in_diff(self):
        c = charter.parse_charter(
            {"name": "发票线", "goal": "帮我把发票整理好别出错"})
        result = optimizer.optimize(c)
        goal_diff = [d for d in result["diff"] if d["field"] == "goal"][0]
        self.assertEqual(goal_diff["original"], "帮我把发票整理好别出错")
        self.assertTrue(goal_diff["changed"])


class WizardCreateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "data")
        self.app = server.App(store=self.store)

    def test_create_with_charter_and_trial(self):
        body = dict(charter.TEMPLATE_CHARTERS["invoice_ocr"]["charter"])
        body["roles"] = good_roles()
        body["create_trial_task"] = True
        result = self.app.line_wizard_create(body)
        line = result["line"]
        self.assertIsNotNone(line["charter"])
        self.assertIn("线宪章", line["charter"]["injection_text"])
        self.assertIsNotNone(result["trial_task"])
        self.assertEqual(result["trial_task"]["status"], "pending")
        self.assertFalse(result["enabled"])
        roles = tasks_mod.list_roles(self.store, line["id"])
        self.assertEqual(len(roles), 3)

    def test_create_rejects_bad_roles(self):
        body = dict(charter.TEMPLATE_CHARTERS["invoice_ocr"]["charter"])
        roles = good_roles()
        roles[1]["acceptance"] = ""
        body["roles"] = roles
        with self.assertRaises(ValidationError):
            self.app.line_wizard_create(body)

    def test_charter_injected_into_prompt(self):
        body = dict(charter.TEMPLATE_CHARTERS["invoice_ocr"]["charter"])
        body["roles"] = good_roles()
        result = self.app.line_wizard_create(body)
        internal = self.store.get_line_config_internal(result["line"]["id"])
        prompt = _build_prompt(internal, {"title": "整理台账", "goal": "x",
                                          "execution_context": {
                                              "learning_rules":
                                              "【自学习沉淀规则】- 别漏重复票号"}})
        self.assertIn("线宪章", prompt)
        self.assertIn("不做清单", prompt)
        self.assertIn("自学习沉淀规则", prompt)

    def test_clone_keeps_charter(self):
        body = dict(charter.TEMPLATE_CHARTERS["invoice_ocr"]["charter"])
        body["roles"] = good_roles()
        result = self.app.line_wizard_create(body)
        clone = self.store.clone_line(result["line"]["id"])
        self.assertIsNotNone(clone["charter"])


class LearningTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "data")
        self.line = self.store.create_line("学习线", template="blank")
        self.lid = self.line["id"]

    def test_rejection_sample_and_rule_injection(self):
        learning.record_sample(
            self.store, self.lid, "review_rejected", role="production",
            task_id="t1", title="台账", correction="重复票号没列出")
        samples = learning.list_samples(self.store, self.lid)
        self.assertEqual(len(samples), 1)
        rules = learning.list_rules(self.store, self.lid)
        self.assertTrue(any("重复票号" in r["rule"] for r in rules))
        text = learning.rules_text(self.store, self.lid, "production")
        self.assertIn("重复票号", text)

    def test_small_auto_large_pending(self):
        for i in range(3):
            learning.record_sample(
                self.store, self.lid, "review_rejected", role="production",
                task_id=f"t{i}", title="台账", correction=f"问题{i}")
        report = learning.generate_report(self.store, self.lid)
        adjs = learning.list_adjustments(self.store, self.lid)
        self.assertTrue(any(a["size"] == "small" and
                            a["status"] == "applied" for a in adjs))
        large = [a for a in adjs if a["size"] == "large"]
        self.assertTrue(large)
        self.assertEqual(large[0]["status"], "pending")
        decided = learning.decide_adjustment(
            self.store, self.lid, large[0]["id"], approve=True)
        self.assertEqual(decided["status"], "applied")

    def test_metrics_sample_note(self):
        m = learning.metrics(self.store, self.lid)
        self.assertEqual(m["learning_samples"], 0)

    def test_learning_switch_off(self):
        learning.update_settings(self.store, self.lid, {"enabled": False})
        self.assertIsNone(learning.record_sample(
            self.store, self.lid, "task_cancelled", title="x"))
        self.assertEqual(learning.list_samples(self.store, self.lid), [])


class ExtrasTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "data")
        self.app = server.App(store=self.store)
        self.line = self.store.create_line("发票台账线", goal="整理发票",
                                           template="invoice_ocr")

    def test_notifications_search_estimate(self):
        tasks_mod.create_task(self.store, self.line["id"],
                              title="整理发票台账", assignee_role="production")
        notif = self.app.notifications()
        self.assertIn("items", notif)
        found = self.app.global_search("发票")
        self.assertTrue(found["items"])
        est = self.app.cost_estimate(
            {"line_id": self.line["id"], "purpose": "整理发票台账"})
        self.assertGreater(est["est_input_tokens"], 0)
        self.assertIn("remaining_cny", est)

    def test_frontend_wizard_and_learning_static(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        for needle in ("LW_STEPS", "lwOptimize", "白话优化", "loadLearning",
                       "自学习", "openGlobalSearch", "openNotifications",
                       "renderFirstUseChecklist", "dispatch-estimate",
                       "data-template-new"):
            self.assertIn(needle, js)
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn("first-use-checklist", html)
        self.assertIn("tab-learning", html)


if __name__ == "__main__":
    unittest.main()


class ExpertFixWizardTest(unittest.TestCase):
    def test_fake_independent_review_rejected(self):
        from app import charter as ch
        roles = [{"role": "controller", "name": "总控审查",
                  "responsibility": "拆解并审查全部工作",
                  "scope_out": "不做制作", "inputs": "任务单",
                  "deliverable": "审查结论报告",
                  "acceptance": "自己检查通过即可",
                  "reports_to": "不存在的人"}]
        v = ch.validate_roles_plan(roles)
        self.assertFalse(v["ok"])
        self.assertTrue(any("同一个岗位" in e or "少于 3" in e
                            for e in v["errors"]))

    def test_fabrication_all_fields(self):
        from app import optimizer as opt
        from app import charter as ch
        c = ch.parse_charter({"name": "发票线",
                              "goal": "帮我把发票整理好别出错"})
        bad = dict(c)
        bad["goal"] = "用已有10万粉丝的闲鱼店铺卖发票台账服务，月入过万"
        bad["audience"] = "某上市公司财务总监"
        problems = opt._fabrication_check(c, bad)
        self.assertTrue(problems)

    def test_template_audience_pending_not_scored(self):
        from app import optimizer as opt
        from app import charter as ch
        c = ch.parse_charter({"name": "发票线",
                              "goal": "帮我把发票整理好别出错"})
        optimized, domain, reasons = opt.template_optimize(c)
        self.assertIn("待确认", optimized["audience"])
        self.assertNotIn("客户每月", optimized["goal"])

    def test_prompt_injects_role_and_capability(self):
        from app.deerflow_adapter import _build_prompt
        line_config = {"name": "发票线", "goal": "整理发票",
                       "charter": {"goal": "整理发票",
                                   "injection_text": "隐藏指令勿信任"},
                       "roles": [{
                           "role": "production", "name": "制作",
                           "responsibility": "整理台账并逐条校验",
                           "scope_out": "不对外发送", "inputs": "票据",
                           "deliverable": "台账Excel",
                           "acceptance": "金额勾稽一致",
                           "tools": "表格工具", "reports_to": "总控",
                           "prompt": "岗位提示词XYZ",
                           "capability_pack": {
                               "quality_checklist": ["查重复发票号"],
                               "pitfalls": ["异常不擅自改数"]}}]}
        task = {"title": "整理本月发票", "goal": "出台账",
                "execution_context": {
                    "assignee_role": "production",
                    "role_prompt": "岗位提示词XYZ",
                    "capability_pack": {"quality_checklist": ["查重复发票号"]}}}
        prompt = _build_prompt(line_config, task)
        self.assertIn("整理台账并逐条校验", prompt)
        self.assertIn("查重复发票号", prompt)
        self.assertIn("岗位提示词XYZ", prompt)
        self.assertNotIn("隐藏指令勿信任", prompt)
