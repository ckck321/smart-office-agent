"""开关式体验测试：示例线开关 / 线启停 / 跨线交互开关。

覆盖：示例打开真实生成（岗位+示例任务+人工状态标注）、重复打开不重复建、
关闭移除、有用户内容时需确认、跨线开关打开后转交/共享直接生效、
关闭恢复审批、开关持久化（重开 Store 仍在）、发布仍走审批。
运行：python3 -m unittest tests.test_switches -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import approvals, switches, tasks as tasks_mod  # noqa: E402
from app.errors import ValidationError  # noqa: E402
from app.store import Store  # noqa: E402


class SwitchesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.store = Store(self.tmp)

    def test_example_enable_creates_real_line(self):
        result = switches.enable_example(self.store, "invoice_ocr")
        self.assertTrue(result["created"])
        line = result["line"]
        self.assertTrue(line["is_example"])
        self.assertEqual(line["example_key"], "invoice_ocr")
        self.assertEqual(line["status"], "running")
        roles = tasks_mod.list_roles(self.store, line["id"])
        self.assertEqual(len(roles), 4)
        task_list = tasks_mod.list_tasks(self.store, line["id"])
        self.assertEqual(len(task_list), 4)
        for t in task_list:
            self.assertTrue(t["input"]["example"])
        manual = [t for t in task_list if t["status"] == "running"]
        self.assertEqual(len(manual), 1)
        self.assertTrue(manual[0]["manual"])  # 人工状态，不冒充智能体

    def test_example_enable_idempotent_and_persistent(self):
        first = switches.enable_example(self.store, "ecommerce_content")
        second = switches.enable_example(self.store, "ecommerce_content")
        self.assertFalse(second["created"])
        self.assertEqual(first["line"]["id"], second["line"]["id"])
        self.assertEqual(len(self.store.list_lines()), 1)
        reopened = Store(self.tmp)  # 持久化：新 Store 仍看到开关打开
        examples = {e["key"]: e for e in switches.list_examples(reopened)}
        self.assertTrue(examples["ecommerce_content"]["enabled"])
        self.assertFalse(examples["invoice_ocr"]["enabled"])

    def test_example_disable_removes(self):
        switches.enable_example(self.store, "research_report")
        result = switches.disable_example(self.store, "research_report")
        self.assertTrue(result["removed"])
        self.assertEqual(self.store.list_lines(), [])
        again = switches.disable_example(self.store, "research_report")
        self.assertFalse(again["removed"])  # 重复关不报错

    def test_example_disable_with_user_content_needs_confirm(self):
        line = switches.enable_example(self.store, "invoice_ocr")["line"]
        tasks_mod.create_task(self.store, line["id"], title="我的真实任务",
                              assignee_role="production",
                              acceptance="做完")
        result = switches.disable_example(self.store, "invoice_ocr")
        self.assertTrue(result["needs_confirm"])
        self.assertEqual(len(self.store.list_lines()), 1)  # 未误删
        forced = switches.disable_example(self.store, "invoice_ocr",
                                          force=True)
        self.assertTrue(forced["removed"])
        self.assertEqual(self.store.list_lines(), [])

    def test_unknown_example_rejected(self):
        with self.assertRaises(ValidationError):
            switches.enable_example(self.store, "nope")

    def _two_lines(self):
        a = self.store.create_line(name="线A", template="blank")
        b = self.store.create_line(name="线B", template="blank")
        return a, b

    def test_cross_link_default_isolated_transfer_needs_approval(self):
        a, b = self._two_lines()
        self.assertFalse(switches.cross_link_enabled(
            self.store, a["id"], b["id"]))
        approval = approvals.request_transfer(
            self.store, a["id"], b["id"], "转交任务", {})
        self.assertEqual(approval["status"], "pending")
        self.assertEqual(tasks_mod.list_tasks(self.store, b["id"]), [])

    def test_cross_link_on_transfer_and_share_direct(self):
        a, b = self._two_lines()
        switches.set_cross_link(self.store, a["id"], b["id"], True)
        approval = approvals.request_transfer(
            self.store, a["id"], b["id"], "转交任务", {})
        self.assertEqual(approval["status"], "approved")
        self.assertTrue(approval["approval_skipped_by_permission"])
        titles = [t["title"] for t in tasks_mod.list_tasks(self.store, b["id"])]
        self.assertIn("转交任务", titles)
        # 共享素材同样直接生效
        artifact = self.store.line_dir(a["id"]) / "artifacts" / "note.txt"
        artifact.write_text("素材", encoding="utf-8")
        share = approvals.request_share(self.store, a["id"], b["id"],
                                        "artifacts/note.txt")
        self.assertEqual(share["status"], "approved")
        self.assertEqual(len(approvals.list_shares(self.store, b["id"])), 1)
        # 反方向未打开，仍隔离
        self.assertFalse(switches.cross_link_enabled(
            self.store, b["id"], a["id"]))

    def test_cross_link_off_restores_approval_and_persists(self):
        a, b = self._two_lines()
        switches.set_cross_link(self.store, a["id"], b["id"], True)
        reopened = Store(self.tmp)
        self.assertTrue(switches.cross_link_enabled(
            reopened, a["id"], b["id"]))  # 持久化
        switches.set_cross_link(self.store, a["id"], b["id"], False)
        approval = approvals.request_transfer(
            self.store, a["id"], b["id"], "隔离后转交", {})
        self.assertEqual(approval["status"], "pending")

    def test_cross_link_audit_logged(self):
        a, b = self._two_lines()
        switches.set_cross_link(self.store, a["id"], b["id"], True)
        from app import guardrails
        actions = [l["action"] for l in
                   guardrails.list_logs(self.store, a["id"])]
        self.assertIn("cross_link_enabled", actions)

    def test_publish_still_needs_approval_even_with_cross_on(self):
        a, b = self._two_lines()
        switches.set_cross_link(self.store, a["id"], b["id"], True)
        approval = approvals.create_approval(
            self.store, "publish",
            {"line_id": a["id"], "summary": "发布商品"})
        self.assertEqual(approval["status"], "pending")

    def test_cross_link_self_rejected(self):
        a, _ = self._two_lines()
        with self.assertRaises(ValidationError):
            switches.set_cross_link(self.store, a["id"], a["id"], True)

    def test_line_start_stop_switch_backend(self):
        a, _ = self._two_lines()
        self.assertEqual(a["status"], "stopped")
        self.assertEqual(self.store.start_line(a["id"])["status"], "running")
        self.assertEqual(self.store.stop_line(a["id"])["status"], "stopped")


if __name__ == "__main__":
    unittest.main()
