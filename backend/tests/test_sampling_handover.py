"""抽检空样复检与复检交班回执 — 业务链路测试。"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient


class SamplingHandoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tempdir = tempfile.TemporaryDirectory()
        db_path = str(Path(cls.tempdir.name) / "sampling.sqlite3")
        with patch.dict(os.environ, {"WORKBENCH_DB": db_path}):
            from app.store import store
            cls.previous_path = store.path
            store.__init__()
            from app.main import app
            cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        from app.store import store
        store.path = cls.previous_path
        cls.tempdir.cleanup()

    # ---- 辅助 ----

    def create_sample(self, no: str, batch: str, lead: str = "黄志强", shift: str = "白班"):
        resp = self.client.post("/api/sampling", json={"values": {
            "抽检编号": no, "抽检批次": batch,
            "抽检时间": "2026-12-06 22:00", "取样地点": "门岗",
            "领单人": lead, "原班次": shift,
        }})
        data = resp.json()
        self.assertTrue(data["ok"], data["message"])
        return data["entry"]

    def act(self, module: str, entry_id: int, action: str, **values):
        return self.client.post(
            f"/api/{module}/{entry_id}/actions", json={"action": action, "values": values}
        ).json()

    def only_receipt(self, sample_no: str) -> dict:
        items = self.client.get(
            "/api/handover", params={"原抽检编号": sample_no}
        ).json()["items"]
        self.assertEqual(len(items), 1, "同一无样事实只能有一项本轮复检")
        return items[0]

    def todos(self, receipt_no: str) -> list[dict]:
        items, _ = self.client.get(
            "/api/schedule_todo", params={"size": 200}
        ).json()["items"], None
        return [row for row in items if row["关联回执编号"] == receipt_no]

    # ---- 无样 / 报告读取失败分开 ----

    def test_01_no_sample_is_distinct_from_report_failure(self):
        # 已实际取样，实验室暂未回报：不能登记无样
        sample = self.create_sample("Q5-T01", "Q5-T01-B")
        data = self.act("sampling", sample["id"], "报告取样结果",
                        原抽检编号="Q5-T01", 样品编号="S-T01",
                        取样时间="2026-12-06 22:10", 取样人="黄志强")
        self.assertTrue(data["ok"], data["message"])
        self.assertEqual(data["entry"]["status"], "已取样待回报")
        self.assertEqual(data["entry"]["空样标记"], "")

        data = self.act("sampling", sample["id"], "登记无样",
                        无样原因="实验室没声音", 登记人="刘大勇")
        self.assertFalse(data["ok"])
        self.assertIn("等待实验室结果", data["message"])

        # 报告读取失败同样不能登记无样，只能重试读取
        data = self.act("sampling", sample["id"], "标记报告读取失败")
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["status"], "报告读取失败")
        data = self.act("sampling", sample["id"], "登记无样",
                        无样原因="读取失败", 登记人="刘大勇")
        self.assertFalse(data["ok"])
        self.assertIn("重试读取报告", data["message"])

        data = self.act("sampling", sample["id"], "重新读取实验室报告", 报告读取结果="未回报")
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["status"], "已取样待回报")
        self.assertEqual(data["entry"]["报告读取状态"], "待实验室回报")

        # 已取样记录不许再排取样
        data = self.act("sampling", sample["id"], "登记空样复检",
                        交班班次="夜班", 接班人="夜班值班员")
        self.assertFalse(data["ok"])
        self.assertIn("不应再排一次取样", data["message"])

    def test_02_empty_sample_requires_reason_and_marks_recheck(self):
        sample = self.create_sample("Q5-T02", "Q5-T02-B")
        data = self.act("sampling", sample["id"], "登记无样", 登记人="刘大勇")
        self.assertFalse(data["ok"])
        self.assertIn("无样原因", data["message"])

        data = self.act("sampling", sample["id"], "登记无样",
                        无样原因="22:00 样品车未到", 登记人="刘大勇", 是否离线="是")
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["status"], "确实无样")
        self.assertEqual(data["entry"]["空样标记"], "需再抽检")
        self.assertIn("无样事实", data["message"])

    # ---- 一次无样事实只对应一项复检 ----

    def test_03_one_empty_fact_one_receipt_and_todos(self):
        sample = self.create_sample("Q5-T03", "Q5-T03-B")
        self.act("sampling", sample["id"], "登记无样",
                 无样原因="未收到样", 登记人="刘大勇", 是否离线="是")
        data = self.act("sampling", sample["id"], "登记空样复检",
                        交班班次="夜班", 接班人="夜班值班员", 报告对象="陈海生")
        self.assertTrue(data["ok"], data["message"])
        receipt = data["entry"]
        self.assertEqual(receipt["原抽检编号"], "Q5-T03")
        self.assertEqual(receipt["原领单状态"], "待确认收回")
        self.assertEqual(receipt["处理方式"], "再取样")

        # 重复登记 / 交班中断后重试：仍只有一项
        again = self.act("sampling", sample["id"], "登记空样复检",
                         交班班次="夜班", 接班人="夜班值班员")
        self.assertTrue(again["ok"])
        self.assertIn("已有本轮复检回执", again["message"])
        self.only_receipt("Q5-T03")
        self.assertEqual(len(self.todos(receipt["回执编号"])), 2)

        # 上一班与夜班都能看到原编号与复检编号
        day_shift = [t for t in self.todos(receipt["回执编号"]) if t["班次"] == "白班"]
        night = [t for t in self.todos(receipt["回执编号"]) if t["班次"] == "夜班"]
        self.assertEqual(len(day_shift), 1)
        self.assertEqual(len(night), 1)
        for todo in day_shift + night:
            self.assertEqual(todo["关联抽检编号"], "Q5-T03")
            self.assertEqual(todo["关联回执编号"], receipt["回执编号"])

    # ---- 交班相遇：先收回原领单才能再取样 ----

    def test_04_handover_blocks_double_dispatch(self):
        sample = self.create_sample("Q5-T04", "Q5-T04-B")
        self.act("sampling", sample["id"], "登记无样",
                 无样原因="未收到样", 登记人="刘大勇")
        receipt = self.act("sampling", sample["id"], "登记空样复检",
                           交班班次="夜班", 接班人="夜班值班员")["entry"]

        data = self.act("handover", receipt["id"], "再派复检取样")
        self.assertFalse(data["ok"])
        self.assertIn("先接班", data["message"])

        data = self.act("handover", receipt["id"], "接班确认",
                        接班人="夜班值班员", 接班时间="2026-12-06 23:00")
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["status"], "已接班")
        self.assertIn("先确认原领单收回", data["message"])

        data = self.act("handover", receipt["id"], "再派复检取样")
        self.assertFalse(data["ok"])
        self.assertIn("尚待确认收回", data["message"])

        data = self.act("handover", receipt["id"], "确认收回原领单", 原领单编号="Q5-T04")
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["原领单状态"], "已确认收回")

        data = self.act("handover", receipt["id"], "再派复检取样")
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["status"], "已派复检")

        # 重试不会把同一批次再派一次
        data = self.act("handover", receipt["id"], "再派复检取样")
        self.assertTrue(data["ok"])
        self.assertIn("已派发", data["message"])
        self.assertLessEqual(
            len(self.client.get("/api/sampling", params={"抽检批次": "Q5-T04-B"}).json()["items"]), 1
        )

    # ---- 门岗实到：批次一致、不能重复、与原编号绑定 ----

    def test_05_gate_arrival_stays_on_original_batch(self):
        sample = self.create_sample("Q5-T05", "Q5-T05-B")
        self.act("sampling", sample["id"], "登记无样",
                 无样原因="未收到样", 登记人="刘大勇", 是否离线="是")
        receipt = self.act("sampling", sample["id"], "登记空样复检",
                           交班班次="夜班", 接班人="夜班值班员")["entry"]

        # 门岗补报不能记入另一个批次
        wrong = self.client.post("/api/gate", json={"values": {
            "关联抽检编号": "Q5-T05", "抽检批次": "Q5-T06-B",
            "到场时间": "2026-12-06 23:20", "实到证明": "DM-ZM-T05", "登记人": "门岗老张",
        }}).json()
        self.assertFalse(wrong["ok"])
        self.assertIn("不一致", wrong["message"])

        right = self.client.post("/api/gate", json={"values": {
            "关联抽检编号": "Q5-T05", "抽检批次": "Q5-T05-B",
            "到场时间": "2026-12-06 23:20", "实到证明": "DM-ZM-T05", "登记人": "门岗老张",
        }}).json()
        self.assertTrue(right["ok"], right["message"])
        self.assertEqual(right["entry"]["关联回执编号"], receipt["回执编号"])

        # 重复补报同一到场被拒绝
        dup = self.client.post("/api/gate", json={"values": {
            "关联抽检编号": "Q5-T05", "抽检批次": "Q5-T05-B",
            "到场时间": "2026-12-06 23:25", "实到证明": "DM-ZM-T05", "登记人": "门岗老张",
        }}).json()
        self.assertFalse(dup["ok"])

        # 接班人看得出改为在场样品核验，并有明确报告对象
        data = self.act("handover", receipt["id"], "接班确认", 接班人="夜班值班员")
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["status"], "已在场待核验")
        self.assertEqual(data["entry"]["处理方式"], "在场样品核验")
        self.assertEqual(data["entry"]["报告对象"], "夜班值班员")
        self.assertIn("在场样品核验", data["message"])
        self.assertEqual(data["entry"]["到场时间"], "2026-12-06 23:20")
        self.assertEqual(data["entry"]["门岗实到证明"], "DM-ZM-T05")

        # 改做在场样品核验后不能再派取样
        data = self.act("handover", receipt["id"], "再派复检取样")
        self.assertFalse(data["ok"])
        self.assertIn("在场样品核验", data["message"])

        # 门岗实到样凭原领单编号验收
        data = self.act("handover", receipt["id"], "转验收实到样")
        self.assertFalse(data["ok"])
        data = self.act("handover", receipt["id"], "转验收实到样", 原领单编号="Q5-T05")
        self.assertTrue(data["ok"], data["message"])
        self.assertEqual(data["entry"]["status"], "已验收实到样")
        sample_after = self.client.get(f"/api/sampling/{sample['id']}").json()
        self.assertEqual(sample_after["实际取样"], "是")
        self.assertEqual(sample_after["取样来源"], "门岗实到样")
        self.assertEqual(sample_after["空样标记"], "")

        data = self.act("handover", receipt["id"], "再派复检取样")
        self.assertFalse(data["ok"])
        self.assertIn("已有实际样品", data["message"])

        # 待办已按回执闭环
        receipt_after = self.client.get(f"/api/handover/{receipt['id']}").json()
        for todo in self.todos(receipt["回执编号"]):
            self.assertEqual(todo["status"], "已闭环")
            self.assertEqual(todo["处理结果"], receipt_after["处理结果"])

    # ---- 原班离线发现未取样，凭原编号回收 ----

    def test_06_offline_original_crew_reports_under_original_number(self):
        sample = self.create_sample("Q5-T06", "Q5-T06-B", lead="林育贤")
        self.act("sampling", sample["id"], "登记无样",
                 无样原因="离线区未取样", 登记人="刘大勇", 是否离线="是")
        receipt = self.act("sampling", sample["id"], "登记空样复检",
                           交班班次="夜班", 接班人="夜班值班员")["entry"]

        # 用别的编号报告会被拒
        data = self.act("sampling", sample["id"], "报告取样结果",
                        原抽检编号="Q5-T06-OTHER", 样品编号="S-T06",
                        取样时间="2026-12-07 01:00")
        self.assertFalse(data["ok"])
        self.assertIn("Q5-T06", data["message"])

        data = self.act("sampling", sample["id"], "报告取样结果",
                        原抽检编号="Q5-T06", 样品编号="S-T06",
                        取样时间="2026-12-07 01:00", 取样人="林育贤")
        self.assertTrue(data["ok"], data["message"])
        self.assertEqual(data["entry"]["status"], "复检已取样")
        self.assertIn("停止再派复检", data["message"])

        receipt_after = self.client.get(f"/api/handover/{receipt['id']}").json()
        self.assertEqual(receipt_after["原领单状态"], "已凭原编号回收结果")
        self.assertEqual(receipt_after["status"], "已收回领单")
        self.assertEqual(receipt_after["处理方式"], "凭原编号回收结果")
        for todo in self.todos(receipt["回执编号"]):
            self.assertEqual(todo["status"], "已闭环")

        # 已实际取样的 Q5 不再派取样，也不再接受空样
        data = self.act("sampling", sample["id"], "登记空样复检")
        self.assertFalse(data["ok"])
        data = self.act("sampling", sample["id"], "报告取样结果",
                        原抽检编号="Q5-T06", 样品编号="S-T06",
                        取样时间="2026-12-07 01:00")
        self.assertTrue(data["ok"])
        self.assertIn("不会重复排取样", data["message"])

    # ---- 已登记无样后，门岗到样仍走原批次 ----

    def test_07_gate_after_empty_confirmation(self):
        sample = self.create_sample("Q5-T07", "Q5-T07-B")
        self.act("sampling", sample["id"], "登记无样",
                 无样原因="22:00 未收到样", 登记人="刘大勇", 是否离线="是")
        self.act("sampling", sample["id"], "登记空样复检",
                 交班班次="夜班", 接班人="夜班值班员")

        data = self.client.post("/api/gate", json={"values": {
            "关联抽检编号": "Q5-T07", "抽检批次": "Q5-T07-B",
            "到场时间": "2026-12-06 23:40", "实到证明": "DM-ZM-T07", "登记人": "门岗老张",
        }}).json()
        self.assertTrue(data["ok"], data["message"])
        sample_after = self.client.get(f"/api/sampling/{sample['id']}").json()
        self.assertEqual(sample_after["status"], "已到场待核验")
        self.assertEqual(sample_after["到场时间"], "2026-12-06 23:40")
        # 到样后不能登记无样或再派取样
        data = self.act("sampling", sample["id"], "登记无样",
                        无样原因="再次无样", 登记人="刘大勇")
        self.assertFalse(data["ok"])
        self.assertIn("在场样品核验", data["message"])

    # ---- 先到场、后交班：接班页标记原领单待确认收回 ----

    def test_08_gate_before_handover_marks_pending_original(self):
        sample = self.create_sample("Q5-T08", "Q5-T08-B")
        data = self.client.post("/api/gate", json={"values": {
            "关联抽检编号": "Q5-T08", "抽检批次": "Q5-T08-B",
            "到场时间": "2026-12-06 21:50", "实到证明": "DM-ZM-T08", "登记人": "门岗老张",
        }}).json()
        self.assertTrue(data["ok"], data["message"])

        # 领单还在待取样，不能当作已取样；原持有人可报告取样结果
        data = self.act("sampling", sample["id"], "报告取样结果",
                        原抽检编号="Q5-T08", 样品编号="S-T08",
                        取样时间="2026-12-06 22:00")
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["status"], "已取样待回报")
        # 已实际取样不能再验收门岗实到样
        gate_item = self.client.get("/api/gate", params={"关联抽检编号": "Q5-T08"}).json()["items"][0]
        data = self.act("gate", gate_item["id"], "验收实到样")
        self.assertFalse(data["ok"])
        self.assertIn("已报告实际取样结果", data["message"])

    # ---- 排班待办办理 ----

    def test_09_schedule_todo_follows_receipt(self):
        sample = self.create_sample("Q5-T09", "Q5-T09-B")
        self.act("sampling", sample["id"], "登记无样",
                 无样原因="未到样", 登记人="刘大勇")
        receipt = self.act("sampling", sample["id"], "登记空样复检",
                           交班班次="夜班", 接班人="夜班值班员")["entry"]
        todos = self.todos(receipt["回执编号"])
        night = next(t for t in todos if t["班次"] == "夜班")

        # 回执尚未接班时，待办不能抢先办理
        data = self.act("schedule_todo", night["id"], "对照回执办理", 处理结果="已联系门岗")
        self.assertFalse(data["ok"])
        self.assertIn("尚未接班", data["message"])

        data = self.act("handover", receipt["id"], "接班确认", 接班人="夜班值班员")
        self.assertTrue(data["ok"])
        data = self.act("schedule_todo", night["id"], "对照回执办理", 处理结果="已联系门岗")
        self.assertTrue(data["ok"], data["message"])
        self.assertEqual(data["entry"]["status"], "已接班")
        self.assertEqual(data["entry"]["处理结果"], "已联系门岗")

        data = self.act("schedule_todo", night["id"], "闭环", 处理结果="未取样，待夜班复检")
        self.assertFalse(data["ok"])
        self.assertIn("尚未处理完成", data["message"])

        self.act("handover", receipt["id"], "确认收回原领单", 原领单编号="Q5-T09")
        self.act("handover", receipt["id"], "再派复检取样")
        data = self.act("schedule_todo", night["id"], "对照回执办理", 处理结果="复检已派")
        self.assertTrue(data["ok"])
        self.assertEqual(data["entry"]["status"], "已闭环")

    # ---- 列表读取失败与暂无样品分得开 ----

    def test_10_missing_module_and_empty_list(self):
        resp = self.client.get("/api/sampling", params={"抽检编号": "NO-SUCH-SAMPLE"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["items"], [])
        self.assertEqual(resp.json()["total"], 0)


if __name__ == "__main__":
    unittest.main()
