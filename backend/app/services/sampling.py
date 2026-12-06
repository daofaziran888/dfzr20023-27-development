"""抽检样品、空样复检、复检交班回执与门岗实到登记。

业务分界：
- 「登记无样」只处理确实没有拿到样品的情况；
- 已取样但实验室未回报/报告读取失败，走「重新读取实验室报告」，不能登记无样；
- 空样复检按无样事实编号幂等生成一份本轮复检，并同步排班待办；
- 门岗实到只挂到原抽检编号，不另开批次；
- 已实际取样的抽检单只能凭原编号回收结果，不能再派取样。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _require(values: dict[str, Any], fields: list[tuple[str, str]]) -> str | None:
    for field, label in fields:
        if not str(values.get(field) or "").strip():
            return f"缺少{label}"
    return None


def _sampling_row(sample_no: str) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows("sampling") if row.get("抽检编号") == sample_no), None
    )


def _current_handover(sample_no: str) -> dict[str, Any] | None:
    rows = [
        row for row in store.rows("handover")
        if row.get("原抽检编号") == sample_no
        and row.get("status") not in ("已撤回", "已闭环")
    ]
    return rows[-1] if rows else None


def _handover_for_fact(fact_no: str) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows("handover") if row.get("空样事实编号") == fact_no),
        None,
    )


def _gate_for_sample(sample_no: str) -> dict[str, Any] | None:
    rows = [
        row for row in store.rows("gate")
        if row.get("关联抽检编号") == sample_no and row.get("status") != "已退回"
    ]
    return rows[-1] if rows else None


def _recommendation(receipt: dict[str, Any], sample: dict[str, Any] | None) -> str:
    """接班页上的处理建议：再取样 / 在场样品核验 / 凭原编号回收。"""
    sampled = bool(sample and sample.get("实际取样") == "是")
    arrived = bool(receipt.get("门岗实到证明") or receipt.get("到场时间"))
    if sampled:
        return "凭原编号回收结果"
    if arrived:
        return "在场样品核验"
    if receipt.get("原领单状态") == "待确认收回":
        return "先确认原领单收回"
    return "再取样"


def _sync_todos(
    receipt: dict[str, Any],
    *,
    report_to: str,
    outgoing_shift: str,
    outgoing_person: str,
    incoming_person: str,
) -> None:
    """生成/复用排班待办；按待办编号幂等，重试不会多派一份。"""
    todos = store.rows("schedule_todo")
    incoming_shift = receipt.get("交班班次") or "夜班"
    entry_date = str(receipt.get("交班日期") or _now()[:10])
    specs = [
        (
            f"TB-{receipt['回执编号']}-OUT",
            outgoing_shift,
            outgoing_person,
            f"交班前确认原领单 {receipt['原抽检编号']} 是否收回/实际取样",
            report_to,
        ),
        (
            f"TB-{receipt['回执编号']}-IN",
            incoming_shift,
            incoming_person,
            f"按复检交班回执处理 {receipt['原抽检编号']}（本轮复检 {receipt['本轮复检编号']}）",
            report_to,
        ),
    ]
    for todo_no, shift, person, matter, target in specs:
        if any(row.get("待办编号") == todo_no for row in todos):
            continue
        todos.append({
            "id": _next_id(todos),
            "待办编号": todo_no,
            "值班日期": entry_date,
            "班次": shift,
            "值班人员": person,
            "关联抽检编号": receipt["原抽检编号"],
            "关联回执编号": receipt["回执编号"],
            "本轮复检编号": receipt.get("本轮复检编号", ""),
            "到场时间": receipt.get("到场时间", ""),
            "事项": matter,
            "报告对象": target,
            "处理结果": "",
            "备注": "空样复检确认自动同步",
            "status": "待接班",
            "pending": True,
            "abnormal": True,
        })


def _refresh_todo_receipt(receipt: dict[str, Any]) -> None:
    """回执补充到场信息后，让上下班待办看到同样的原编号与到场时间。"""
    for todo in store.rows("schedule_todo"):
        if todo.get("关联回执编号") != receipt.get("回执编号"):
            continue
        todo["本轮复检编号"] = receipt.get("本轮复检编号", "")
        todo["到场时间"] = receipt.get("到场时间", "")
        todo["门岗实到证明"] = receipt.get("门岗实到证明", "")
        todo["处理方式"] = receipt.get("处理方式", "")
        todo["原领单状态"] = receipt.get("原领单状态", "")


def _close_todos(receipt_no: str, result: str) -> None:
    for todo in store.rows("schedule_todo"):
        if todo.get("关联回执编号") == receipt_no and todo.get("status") != "已撤回":
            todo["status"] = "已闭环"
            todo["pending"] = False
            todo["处理结果"] = result


def _mark_todo_status(receipt_no: str, shift: str, status: str) -> None:
    for todo in store.rows("schedule_todo"):
        if todo.get("关联回执编号") == receipt_no and todo.get("班次") == shift:
            todo["status"] = status
            todo["pending"] = status != "已闭环"


class SamplingService(BaseModuleService):
    MODULE = "sampling"
    ENTITY = "抽检样品"
    LIST_FIELDS = [
        "抽检编号", "抽检批次", "抽检时间", "取样地点", "领单人", "原班次",
        "领单状态", "实际取样", "空样标记", "复检轮次", "复检编号",
        "到场时间", "报告读取状态", "备注",
    ]
    REQUIRED_FIELDS = ["抽检编号", "抽检批次", "抽检时间", "领单人"]
    STATUS_ORDER = [
        "待取样", "已取样待回报", "报告读取失败", "确实无样",
        "待复检", "复检已取样", "已到场待核验", "已闭环", "已撤回",
    ]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = ["撤回记录"]
    ACTIONS = [
        "报告取样结果", "登记无样", "登记空样复检",
        "重新读取实验室报告", "标记报告读取失败", "撤回记录",
    ]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit("sampling"):
            return self._create_entry(values)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        sample_no = str(values["抽检编号"]).strip()
        batch = str(values["抽检批次"]).strip()
        if any(row.get("抽检编号") == sample_no for row in rows):
            return None, [f"抽检编号 {sample_no} 已存在，请勿重复领单"]
        active = ("待取样", "已取样待回报", "报告读取失败", "确实无样",
                  "待复检", "复检已取样", "已到场待核验")
        busy = next(
            (row for row in rows
             if row.get("抽检批次") == batch and row.get("status") in active),
            None,
        )
        if busy:
            return None, [
                f"批次 {batch} 已有未闭环抽检单 {busy.get('抽检编号')}，同一批次不能重复派单"
            ]
        entry = {
            "id": _next_id(rows),
            "抽检编号": sample_no,
            "抽检批次": batch,
            "抽检时间": values.get("抽检时间"),
            "取样地点": values.get("取样地点"),
            "领单人": values.get("领单人"),
            "原班次": values.get("原班次") or "原班",
            "领单状态": "已领出",
            "实际取样": "否",
            "空样标记": "",
            "复检轮次": 0,
            "复检编号": "",
            "到场时间": "",
            "报告读取状态": "未送检",
            "取样编号": "",
            "取样时间": "",
            "取样人": "",
            "取样来源": "",
            "无样事实编号": "",
            "无样原因": "",
            "无样登记人": "",
            "是否离线": "",
            "备注": values.get("备注") or "",
            "status": "待取样",
            "pending": True,
            "abnormal": False,
        }
        rows.append(entry)
        return entry, []

    def run_action(self, entry_id: int, action: str, **kwargs: Any):
        with store.edit(self.MODULE, "handover", "gate", "schedule_todo"):
            return self._run_action(entry_id, action, **kwargs)

    def _run_action(
        self,
        entry_id: int,
        action: str,
        *,
        values: dict[str, Any] | None = None,
        remark: str | None = None,
        actor: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        row = store.find(self.MODULE, entry_id)
        if row is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTIONS:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        data = values or {}
        handler = getattr(self, f"_action_{action}", None)
        if handler is None:
            return None, f"动作「{action}」尚未实现"
        return handler(row, data, remark or "", actor or "")

    # ---- 动作实现 ----

    def _action_报告取样结果(self, row, data, remark, actor):
        status = row.get("status")
        if status in ("已取样待回报", "复检已取样") and row.get("实际取样") == "是":
            return row, "取样结果已报告，请等待实验室回报，不会重复排取样"
        if status == "已撤回":
            return None, "抽检单已撤回，不能报告取样结果"
        needs_proof = status in ("确实无样", "待复检", "复检已取样", "已到场待核验", "报告读取失败")
        if needs_proof:
            original = str(data.get("原抽检编号") or "").strip()
            if original != row.get("抽检编号"):
                return None, (
                    f"须凭原抽检编号 {row.get('抽检编号')} 回收实际取样结果，"
                    "不能以其他批次或新编号登记"
                )
        err = _require(data, [("样品编号", "样品编号"), ("取样时间", "取样时间")])
        if err:
            return None, err
        row["实际取样"] = "是"
        row["取样编号"] = data["样品编号"]
        row["取样时间"] = data["取样时间"]
        row["取样人"] = data.get("取样人") or actor or row.get("领单人") or ""
        row["取样来源"] = data.get("取样来源") or "原领单"
        row["报告读取状态"] = "待实验室回报"
        row["空样标记"] = ""
        row["领单状态"] = "已确认收回"
        row["status"] = "复检已取样" if row.get("复检轮次") else "已取样待回报"
        row["pending"] = True
        row["abnormal"] = False
        receipt = _current_handover(row["抽检编号"])
        if receipt:
            receipt["原领单状态"] = "已凭原编号回收结果"
            receipt["status"] = "已收回领单"
            receipt["处理方式"] = "凭原编号回收结果"
            receipt["处理结果"] = f"凭原编号 {row['抽检编号']} 回收实际取样结果，停止再派复检"
            receipt["pending"] = False
            _mark_todo_status(receipt["回执编号"], receipt.get("交班班次", ""), "已接班")
            _close_todos(receipt["回执编号"], receipt["处理结果"])
        return row, (
            f"已凭原抽检编号 {row['抽检编号']} 回收取样结果；"
            "实验室回报前不会重复排取样，停止再派复检"
        )

    def _action_登记无样(self, row, data, remark, actor):
        status = row.get("status")
        if status == "确实无样":
            return row, f"该无样事实已登记（{row.get('无样事实编号')}），不会重复生成无样事实"
        if status in ("已取样待回报", "复检已取样"):
            return None, (
                "记录已有实际样品、正在等待实验室结果，须凭原编号回收结果，"
                "不能再登记无样或排取样"
            )
        if status == "报告读取失败":
            return None, "这是实验室报告读取失败，应重试读取报告，不能登记为无样"
        if status == "待复检":
            return None, "本轮复检已派发，不能再登记无样"
        if status == "已到场待核验":
            return None, "门岗已实到样品，须改做在场样品核验，不能登记无样"
        if status in ("已闭环", "已撤回"):
            return None, f"抽检单状态为{status}，不能登记无样"
        err = _require(data, [("无样原因", "无样原因"), ("登记人", "登记人")])
        if err:
            return None, err
        fact_no = f"{row['抽检编号']}-NS{int(row.get('复检轮次', 0)) + 1}"
        row["无样事实编号"] = fact_no
        row["无样原因"] = data["无样原因"]
        row["无样登记人"] = data["登记人"]
        row["是否离线"] = "是" if data.get("是否离线") in (True, "是", "true", "1") else "否"
        row["实际取样"] = "否"
        row["空样标记"] = "需再抽检"
        row["报告读取状态"] = "无样品"
        row["status"] = "确实无样"
        row["pending"] = True
        row["abnormal"] = True
        return row, (
            f"已登记确实无样，无样事实编号 {fact_no}，标记需再抽检；"
            "已取样待实验室结果的记录不会重复排取样"
        )

    def _action_登记空样复检(self, row, data, remark, actor):
        status = row.get("status")
        if status in ("已取样待回报", "复检已取样"):
            return None, "已有实际样品等待实验室结果，不应再排一次取样"
        if status == "报告读取失败":
            return None, "实验室报告读取失败，不是无样，应先重试读取报告"
        if status not in ("确实无样", "待复检"):
            return None, f"当前状态为{status}，不能登记空样复检"
        fact_no = row.get("无样事实编号")
        if not fact_no:
            return None, "缺少无样事实编号，请先登记无样"
        existing = _handover_for_fact(fact_no)
        if existing:
            # 重开/重试都复用同一份回执，本轮不产生第二项复检。
            row["status"] = "待复检"
            row["pending"] = True
            row["空样标记"] = "需再抽检"
            _sync_todos(
                existing,
                report_to=existing.get("报告对象") or "当班督导",
                outgoing_shift=row.get("原班次") or "原班",
                outgoing_person=row.get("领单人") or "",
                incoming_person=existing.get("接班人") or "夜班值班员",
            )
            return existing, (
                f"同一无样事实 {fact_no} 已有本轮复检回执 {existing['回执编号']}，"
                "重开也只保留这一项，不重复派单"
            )
        if not row.get("复检编号"):
            round_no = int(row.get("复检轮次", 0)) + 1
            row["复检轮次"] = round_no
            row["复检编号"] = f"RJ-{row['抽检编号']}-R{round_no}"
        round_no = int(row.get("复检轮次", 1))
        receipt_no = f"JJ-{row['抽检编号']}-R{round_no}"
        if any(r.get("回执编号") == receipt_no for r in store.rows("handover")):
            return None, f"回执编号 {receipt_no} 已存在但无样事实不一致，拒绝重复派单"
        shift = str(data.get("交班班次") or "夜班")
        successor = str(data.get("接班人") or "夜班值班员")
        report_to = str(data.get("报告对象") or successor)
        receipt = {
            "id": _next_id(store.rows("handover")),
            "回执编号": receipt_no,
            "原抽检编号": row["抽检编号"],
            "抽检批次": row["抽检批次"],
            "本轮复检编号": row["复检编号"],
            "复检轮次": round_no,
            "空样事实编号": fact_no,
            "交班班次": shift,
            "交班日期": data.get("交班日期") or _now()[:10],
            "接班人": successor,
            "处理方式": "再取样",
            "原领单状态": "待确认收回",
            "到场时间": row.get("到场时间") or "",
            "门岗实到证明": "",
            "报告对象": report_to,
            "接班时间": "",
            "处理结果": "",
            "备注": data.get("备注") or "",
            "status": "待接班",
            "pending": True,
            "abnormal": True,
        }
        store.rows("handover").append(receipt)
        row["status"] = "待复检"
        row["pending"] = True
        row["空样标记"] = "需再抽检"
        _sync_todos(
            receipt,
            report_to=report_to,
            outgoing_shift=row.get("原班次") or "原班",
            outgoing_person=row.get("领单人") or "",
            incoming_person=successor,
        )
        return receipt, (
            f"已生成复检交班回执 {receipt_no}（本轮复检 {row['复检编号']}），"
            f"排班待办已同步给{shift}，原领单仍待确认收回"
        )

    def _action_重新读取实验室报告(self, row, data, remark, actor):
        status = row.get("status")
        if status in ("待取样", "确实无样", "待复检"):
            return None, "尚无实际样品，不能读取实验室报告"
        if status in ("已闭环", "已撤回"):
            return None, f"抽检单状态为{status}，不能读取报告"
        result = str(data.get("报告读取结果") or "未回报")
        if result == "成功":
            row["status"] = "已取样待回报"
            row["报告读取状态"] = "已读取"
            row["abnormal"] = False
            row["pending"] = True
            return row, "实验室报告读取成功"
        if result == "失败":
            row["status"] = "报告读取失败"
            row["报告读取状态"] = "读取失败"
            row["abnormal"] = True
            row["pending"] = True
            return row, "实验室报告读取失败；请重试读取，不能按无样处理"
        row["status"] = "已取样待回报"
        row["报告读取状态"] = "待实验室回报"
        row["abnormal"] = False
        row["pending"] = True
        return row, "实验室暂未回报，样品已在实际取样记录中，不会按无样处理，也不会再排取样"

    def _action_标记报告读取失败(self, row, data, remark, actor):
        if row.get("status") not in ("已取样待回报", "复检已取样"):
            return None, "只有已实际取样、等待实验室结果的记录才能标记报告读取失败"
        row["status"] = "报告读取失败"
        row["报告读取状态"] = "读取失败"
        row["abnormal"] = True
        row["pending"] = True
        return row, "已标记报告读取失败；重试读取报告即可，不登记无样"

    def _action_撤回记录(self, row, data, remark, actor):
        if row.get("status") == "已闭环":
            return None, "已闭环的抽检单不能撤回"
        row["status"] = "已撤回"
        row["pending"] = False
        row["abnormal"] = True
        return row, "抽检单已撤回"


class HandoverService(BaseModuleService):
    MODULE = "handover"
    ENTITY = "复检交班回执"
    LIST_FIELDS = [
        "回执编号", "原抽检编号", "抽检批次", "本轮复检编号", "复检轮次",
        "空样事实编号", "交班班次", "接班人", "处理方式", "原领单状态",
        "到场时间", "门岗实到证明", "报告对象", "处理结果", "备注",
    ]
    REQUIRED_FIELDS = ["回执编号", "原抽检编号"]
    STATUS_ORDER = [
        "待接班", "已接班", "已在场待核验", "已派复检",
        "已收回领单", "已验收实到样", "已闭环", "已撤回",
    ]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = ["撤回"]
    ACTIONS = ["接班确认", "转验收实到样", "确认收回原领单", "再派复检取样", "交班闭环", "撤回"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        return None, ["复检交班回执由空样复检登记自动生成，不能手工新建"]

    def run_action(self, entry_id: int, action: str, **kwargs: Any):
        with store.edit(self.MODULE, "sampling", "gate", "schedule_todo"):
            return self._run_action(entry_id, action, **kwargs)

    def _run_action(
        self,
        entry_id: int,
        action: str,
        *,
        values: dict[str, Any] | None = None,
        remark: str | None = None,
        actor: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        row = store.find(self.MODULE, entry_id)
        if row is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTIONS:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        sample = _sampling_row(str(row.get("原抽检编号") or ""))
        handler = getattr(self, f"_action_{action}", None)
        if handler is None:
            return None, f"动作「{action}」尚未实现"
        return handler(row, sample, values or {}, remark or "", actor or "")

    def _action_接班确认(self, row, sample, data, remark, actor):
        if row.get("status") not in ("待接班", "已在场待核验"):
            return None, f"回执状态为{row.get('status')}，不能重复接班确认"
        successor = str(data.get("接班人") or row.get("接班人") or "")
        if not successor:
            return None, "缺少接班人"
        row["接班人"] = successor
        row["接班时间"] = data.get("接班时间") or _now()
        if data.get("报告对象"):
            row["报告对象"] = data["报告对象"]
        if row.get("门岗实到证明") or row.get("到场时间"):
            row["status"] = "已在场待核验"
            row["处理方式"] = "在场样品核验"
        else:
            row["status"] = "已接班"
        row["pending"] = True
        _mark_todo_status(row["回执编号"], row.get("交班班次", ""), "已接班")
        _refresh_todo_receipt(row)
        recommendation = _recommendation(row, sample)
        return row, (
            f"已接班，{recommendation}；处理结果报给{row.get('报告对象') or successor}"
        )

    def _action_转验收实到样(self, row, sample, data, remark, actor):
        if row.get("status") not in ("待接班", "已接班", "已在场待核验"):
            return None, f"回执状态为{row.get('status')}，不能转验收实到样"
        original = str(data.get("原领单编号") or "").strip()
        if original != row.get("原抽检编号"):
            return None, f"须凭原领单编号 {row.get('原抽检编号')} 验收实到样"
        if sample is None:
            return None, "原抽检单不存在，无法验收实到样"
        if sample.get("实际取样") == "是" or sample.get("status") in ("已取样待回报", "复检已取样"):
            return None, (
                f"原抽检单 {row.get('原抽检编号')} 已实际取样并报告结果，"
                "须凭原编号回收，不能再按到场样验收"
            )
        gate = _gate_for_sample(row["原抽检编号"])
        if not (row.get("门岗实到证明") or gate):
            return None, "门岗尚未提交实到证明，不能验收实到样"
        if gate and gate.get("抽检批次") and gate.get("抽检批次") != row.get("抽检批次"):
            return None, "门岗实到批次与复检回执批次不一致，拒绝验收"
        arrival = row.get("到场时间") or (gate or {}).get("到场时间") or ""
        sample["实际取样"] = "是"
        sample["取样来源"] = "门岗实到样"
        sample["取样编号"] = sample.get("取样编号") or f"GATE-{row['原抽检编号']}"
        sample["取样时间"] = sample.get("取样时间") or arrival or _now()
        sample["到场时间"] = arrival
        sample["领单状态"] = "已转验收实到样"
        sample["空样标记"] = ""
        sample["报告读取状态"] = "待实验室回报"
        sample["status"] = "已取样待回报"
        sample["pending"] = True
        sample["abnormal"] = False
        if gate:
            gate["status"] = "已核验"
            gate["pending"] = False
        row["原领单状态"] = "已转验收实到样"
        row["处理方式"] = "在场样品核验"
        row["处理结果"] = "原领单持有人把同一待办改为验收实到样，样品待实验室回报"
        row["status"] = "已验收实到样"
        row["pending"] = False
        _close_todos(row["回执编号"], row["处理结果"])
        return row, (
            f"已凭原领单 {row['原抽检编号']} 验收门岗实到样；"
            "实验室回报前不再排取样"
        )

    def _action_确认收回原领单(self, row, sample, data, remark, actor):
        if row.get("status") in ("已闭环", "已撤回"):
            return None, f"回执状态为{row.get('status')}，不能确认收回"
        original = str(data.get("原领单编号") or "").strip()
        if original != row.get("原抽检编号"):
            return None, f"须提供原领单编号 {row.get('原抽检编号')}，凭原编号回收结果"
        sampled = bool(
            sample
            and (sample.get("实际取样") == "是" or sample.get("status") in ("已取样待回报", "复检已取样"))
        )
        row["原领单状态"] = "已凭原编号回收结果" if sampled else "已确认收回"
        row["status"] = "已收回领单"
        row["pending"] = not sampled
        if sample is not None:
            sample["领单状态"] = "已确认收回"
            if sampled:
                sample["pending"] = True
        if sampled:
            row["处理方式"] = "凭原编号回收结果"
            row["处理结果"] = f"凭原编号 {row['原抽检编号']} 回收实际取样结果，停止再派复检"
            _close_todos(row["回执编号"], row["处理结果"])
            return row, "原领单已凭原编号回收结果；不再向该抽检单派取样"
        row["处理方式"] = "再取样"
        row["处理结果"] = "原领单已收回且确认为空，可再派复检"
        _mark_todo_status(row["回执编号"], row.get("交班班次", ""), "已接班")
        return row, "原领单已确认收回且未取样；可继续再派复检"

    def _action_再派复检取样(self, row, sample, data, remark, actor):
        if row.get("status") == "已派复检":
            return row, f"复检 {row.get('本轮复检编号')} 已派发，本轮不重复派单"
        if row.get("status") in ("已闭环", "已撤回"):
            return None, f"回执状态为{row.get('status')}，不能派复检"
        sample = _sampling_row(str(row.get("原抽检编号") or ""))
        if sample is None:
            return None, "原抽检单不存在，不能派复检"
        if sample.get("实际取样") == "是" or sample.get("status") in (
            "已取样待回报", "复检已取样", "报告读取失败",
        ):
            return None, (
                f"抽检单 {row.get('原抽检编号')} 已有实际样品，"
                "须凭原编号回收结果，不能再派取样"
            )
        if row.get("门岗实到证明") or row.get("到场时间") or _gate_for_sample(row["原抽检编号"]):
            return None, (
                f"门岗已实到 {row.get('原抽检编号')} 的样品，应改做在场样品核验，"
                "不能再派取样"
            )
        if row.get("status") not in ("已接班", "已收回领单"):
            return None, f"回执状态为{row.get('status')}，请先接班或确认收回原领单"
        if row.get("原领单状态") == "待确认收回":
            return None, (
                f"原领单 {row.get('原抽检编号')} 尚待确认收回，不能同时再派取样，"
                "以免同一批次派两次"
            )
        if row.get("原领单状态") != "已确认收回":
            return None, "原领单尚未确认收回为空，不能派复检"
        row["处理方式"] = "再取样"
        row["status"] = "已派复检"
        row["pending"] = False
        row["处理结果"] = f"按原批次 {row.get('抽检批次')} 再派复检 {row.get('本轮复检编号')}"
        sample["status"] = "待复检"
        sample["领单状态"] = "已派复检"
        sample["空样标记"] = "需再抽检"
        sample["pending"] = True
        _close_todos(row["回执编号"], row["处理结果"])
        return row, (
            f"已按原批次派复检 {row.get('本轮复检编号')}；同一回执重试不会再次派单"
        )

    def _action_交班闭环(self, row, sample, data, remark, actor):
        if row.get("status") in ("待接班", "已在场待核验"):
            return None, "尚未接班或到场样未核验，不能闭环"
        if row.get("status") in ("已闭环", "已撤回"):
            return row, f"回执已处于{row.get('status')}状态"
        result = str(data.get("处理结果") or remark or "").strip()
        if not result:
            return None, "缺少处理结果"
        row["处理结果"] = result
        row["status"] = "已闭环"
        row["pending"] = False
        _close_todos(row["回执编号"], result)
        return row, "复检交班已闭环"

    def _action_撤回(self, row, sample, data, remark, actor):
        if row.get("status") == "已闭环":
            return None, "已闭环回执不能撤回"
        row["status"] = "已撤回"
        row["pending"] = False
        row["abnormal"] = True
        _close_todos(row["回执编号"], "回执撤回")
        return row, "复检交班回执已撤回"


class GateService(BaseModuleService):
    MODULE = "gate"
    ENTITY = "门岗实到样"
    LIST_FIELDS = [
        "到场编号", "关联抽检编号", "抽检批次", "到场时间", "实到证明",
        "登记人", "样品数量", "关联回执编号", "备注",
    ]
    REQUIRED_FIELDS = ["关联抽检编号", "到场时间", "实到证明", "登记人"]
    STATUS_ORDER = ["已到场", "已核验", "已退回"]
    ACTION_RULES = {}
    ACTIONS = ["验收实到样", "退回"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE, "sampling", "handover", "schedule_todo"):
            return self._create_entry(values)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        sample_no = str(values["关联抽检编号"]).strip()
        sample = _sampling_row(sample_no)
        if sample is None:
            return None, [f"关联抽检编号 {sample_no} 不存在，不能登记到场"]
        arrival = str(values["到场时间"]).strip()
        proof = str(values["实到证明"]).strip()
        batch = str(values.get("抽检批次") or sample.get("抽检批次") or "").strip()
        if batch != sample.get("抽检批次"):
            return None, [
                f"到场样品批次 {batch} 与抽检单批次 {sample.get('抽检批次')} 不一致，"
                "不能记入另一个批次"
            ]
        rows = store.rows(self.MODULE)
        duplicate = next(
            (row for row in rows
             if row.get("关联抽检编号") == sample_no
             and row.get("status") in ("已到场", "已核验")),
            None,
        )
        if duplicate:
            if duplicate.get("到场时间") == arrival and duplicate.get("实到证明") == proof:
                return duplicate, []
            return None, [
                f"抽检单 {sample_no} 已有到场登记（{duplicate.get('到场编号')}），"
                "同一批次不能重复补报"
            ]
        if sample.get("status") in ("已闭环", "已撤回"):
            return None, [f"抽检单状态为{sample.get('status')}，不能登记门岗到场"]
        if sample.get("实际取样") == "是" or sample.get("status") in ("已取样待回报", "复检已取样"):
            return None, [
                f"抽检单 {sample_no} 已实际取样，须凭原编号回收结果，不能再记入场样"
            ]
        receipt = _current_handover(sample_no)
        if receipt and receipt.get("处理方式") == "凭原编号回收结果":
            return None, ["该抽检单已凭原编号回收实际取样结果，不能再记入到场样"]
        entry = {
            "id": _next_id(rows),
            "到场编号": str(values.get("到场编号") or f"DM-{sample_no}-{arrival}"),
            "关联抽检编号": sample_no,
            "抽检批次": batch,
            "到场时间": arrival,
            "实到证明": proof,
            "登记人": values["登记人"],
            "样品数量": values.get("样品数量") or "1",
            "关联回执编号": (receipt or {}).get("回执编号", ""),
            "备注": values.get("备注") or "",
            "status": "已到场",
            "pending": True,
            "abnormal": True,
        }
        rows.append(entry)
        if sample.get("status") not in ("已取样待回报", "复检已取样", "已闭环", "已撤回"):
            sample["status"] = "已到场待核验"
            sample["pending"] = True
        sample["到场时间"] = sample.get("到场时间") or arrival
        if receipt:
            receipt["到场时间"] = receipt.get("到场时间") or arrival
            receipt["门岗实到证明"] = proof
            receipt["原领单状态"] = receipt.get("原领单状态") or "待确认收回"
            receipt["处理方式"] = "在场样品核验"
            if receipt.get("status") in ("待接班", "已接班"):
                receipt["status"] = "已在场待核验"
            receipt["pending"] = True
            _mark_todo_status(receipt["回执编号"], receipt.get("交班班次", ""), "待核验")
            _refresh_todo_receipt(receipt)
        return entry, []

    def run_action(self, entry_id: int, action: str, **kwargs: Any):
        with store.edit(self.MODULE, "sampling", "handover", "schedule_todo"):
            return self._run_action(entry_id, action, **kwargs)

    def _run_action(
        self,
        entry_id: int,
        action: str,
        *,
        values: dict[str, Any] | None = None,
        remark: str | None = None,
        actor: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        row = store.find(self.MODULE, entry_id)
        if row is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTIONS:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        sample = _sampling_row(str(row.get("关联抽检编号") or ""))
        if action == "退回":
            row["status"] = "已退回"
            row["pending"] = False
            row["abnormal"] = True
            return row, "门岗到场登记已退回"
        if row.get("status") != "已到场":
            return None, f"到场登记状态为{row.get('status')}，不能验收"
        if sample is None:
            return None, "关联抽检单不存在"
        if sample.get("实际取样") == "是" or sample.get("status") in ("已取样待回报", "复检已取样"):
            return None, (
                f"原抽检单 {sample.get('抽检编号')} 已报告实际取样结果，"
                "到场样不得重复记入"
            )
        if row.get("抽检批次") != sample.get("抽检批次"):
            return None, "到场批次与抽检单批次不一致，不能验收"
        receipt = _current_handover(str(row.get("关联抽检编号")))
        sample["实际取样"] = "是"
        sample["取样来源"] = "门岗实到样"
        sample["取样编号"] = sample.get("取样编号") or f"GATE-{sample['抽检编号']}"
        sample["取样时间"] = row.get("到场时间") or _now()
        sample["到场时间"] = row.get("到场时间") or sample.get("到场时间")
        sample["领单状态"] = "已转验收实到样"
        sample["空样标记"] = ""
        sample["报告读取状态"] = "待实验室回报"
        sample["status"] = "已取样待回报"
        sample["pending"] = True
        sample["abnormal"] = False
        row["status"] = "已核验"
        row["pending"] = False
        if receipt:
            receipt["原领单状态"] = "已转验收实到样"
            receipt["处理方式"] = "在场样品核验"
            receipt["处理结果"] = "门岗实到样已验收，样品待实验室回报"
            receipt["status"] = "已验收实到样"
            receipt["pending"] = False
            _close_todos(receipt["回执编号"], receipt["处理结果"])
            return row, f"实到样已验收，关联复检回执 {receipt['回执编号']} 已闭环"
        return row, "实到样已验收，样品待实验室回报；不再排取样"


class ScheduleTodoService(BaseModuleService):
    MODULE = "schedule_todo"
    ENTITY = "排班待办"
    LIST_FIELDS = [
        "待办编号", "值班日期", "班次", "值班人员", "关联抽检编号",
        "关联回执编号", "本轮复检编号", "到场时间", "事项", "报告对象",
        "处理结果", "备注",
    ]
    REQUIRED_FIELDS = ["待办编号", "关联回执编号"]
    STATUS_ORDER = ["待接班", "已接班", "待核验", "已闭环", "已撤回"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = ["撤回"]
    ACTIONS = ["对照回执办理", "闭环", "撤回"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        return None, ["排班待办由空样复检回执自动同步，不能手工新建"]

    def run_action(self, entry_id: int, action: str, **kwargs: Any):
        with store.edit(self.MODULE, "handover"):
            return self._run_action(entry_id, action, **kwargs)

    def _run_action(
        self,
        entry_id: int,
        action: str,
        *,
        values: dict[str, Any] | None = None,
        remark: str | None = None,
        actor: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        row = store.find(self.MODULE, entry_id)
        if row is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTIONS:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        data = values or {}
        receipt = next(
            (item for item in store.rows("handover")
             if item.get("回执编号") == row.get("关联回执编号")),
            None,
        )
        if action == "撤回":
            if receipt and receipt.get("status") == "已闭环":
                return None, "关联回执已闭环，待办不能撤回"
            row["status"] = "已撤回"
            row["pending"] = False
            return row, "排班待办已撤回"
        if receipt is None:
            return None, f"关联复检回执 {row.get('关联回执编号')} 不存在，无法按回执办理"
        if action == "对照回执办理":
            if receipt.get("status") == "待接班":
                return None, "复检回执尚未接班确认，请先在接班页确认"
            result = str(data.get("处理结果") or "").strip()
            if not result:
                result = f"已核对回执 {receipt['回执编号']}，{receipt.get('处理方式') or '再取样'}"
            row["处理结果"] = result
            if receipt.get("status") in ("已派复检", "已收回领单", "已验收实到样", "已闭环"):
                row["status"] = "已闭环"
                row["pending"] = False
            elif receipt.get("处理方式") == "在场样品核验" or receipt.get("门岗实到证明"):
                row["status"] = "待核验"
                row["pending"] = True
            else:
                row["status"] = "已接班"
                row["pending"] = True
            return row, f"已按回执 {receipt['回执编号']} 办理：{row['status']}"
        # 闭环
        if receipt.get("status") not in ("已派复检", "已收回领单", "已验收实到样", "已闭环"):
            return None, f"回执 {receipt['回执编号']} 尚未处理完成，不能闭环"
        result = str(data.get("处理结果") or remark or row.get("处理结果") or "").strip()
        if not result:
            return None, "缺少处理结果"
        row["status"] = "已闭环"
        row["pending"] = False
        row["处理结果"] = result
        return row, "排班待办已按复检回执闭环"
