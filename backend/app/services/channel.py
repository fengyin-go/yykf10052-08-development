"""签名通道领域服务：接班签认、待审清单与当班记录追溯。

签名通道的接班接口凭「通道接班签认」启办当班：

1. 接班动作在同一写入事务里读取加密机状态（`store.edit` 会先取写锁再读快照）。
   设备必须处于“已验收/已恢复”，并且验收依据（`采用验收读数`）已完成验收阶段。
   未通过验收、或有新读数尚未核验时，接班只显示“待验收/待重新核验”，
   不会新增当班通道。
2. 校验通过后，把本次接班采用的检修轮次与验收依据固化到待审班次清单
   （`channel_handover`），同时写回通道记录。两处写入在同一事务里，
   并发补报读数与接班签认不会让未验证的读数混入已获确认的一轮。
3. 已办班次详情保留原验收读数（连同已完成的当班签认），重启后仍可追溯。

状态：

    草稿 -> 待确认 -> 已确认 -> 已撤回
    接班签认成功后进入「已接班」，并生成一条待审班次。
"""

from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.hsm import HsmService
from app.store import store

HANDOVER_MODULE = "channel_handover"

STATE_SIGNED = "已接班"
STATE_WAITING = "待接班"
STATE_READY = "可接班"
STATE_WAIT_ACCEPT = "待验收"
STATE_WAIT_CHECK = "待重新核验"


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


class ChannelService(BaseModuleService):
    MODULE = "channel"
    ENTITY = "通道"
    OPERATION_TERM = "通道确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "通道编号", "通道类型", "当前负载", "最大并发", "负责人", "附注",
        "关联加密机", "检修轮次", "采用验收读数", "当班班次", "接班状态",
    ]
    REQUIRED_FIELDS = ["通道编号", "通道类型", "当前负载"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "通道确认": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "接班": STATE_SIGNED,
        "接班签认": STATE_SIGNED,
    }
    NEGATIVE_ACTIONS = ["撤回记录"]
    HANDLED_ACTIONS = {"接班", "接班签认", "接班核验", "核验"}

    def _create_entry(self, values):
        entry, missing = super()._create_entry(values)
        if entry is not None:
            entry["接班状态"] = entry.get("接班状态") or STATE_WAITING
            entry["检修轮次"] = entry.get("检修轮次") or 0
            entry["采用验收读数"] = entry.get("采用验收读数") or ""
            entry["当班班次"] = entry.get("当班班次") or ""
            entry["关联加密机"] = entry.get("关联加密机") or ""
        return entry, missing

    def run_action(self, entry_id, action, values=None):
        # 接班签认与待审清单必须同事务写入；核验动作也读同一份加密机快照。
        with store.edit(self.MODULE, HANDOVER_MODULE, "hsm", "hsm_readings"):
            return self._run_action(entry_id, action, values or {})

    def _run_action(self, entry_id, action, values=None):
        if action not in self.HANDLED_ACTIONS:
            return super()._run_action(entry_id, action, values)
        check = action in ("接班核验", "核验")
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        values = values or {}
        equipment_code = str(
            values.get("关联加密机") or entry.get("关联加密机", "") or ""
        ).strip()
        if not equipment_code:
            return None, f"{self.ENTITY}未关联加密机，不能接班"
        entry["关联加密机"] = equipment_code
        equipment = HsmService.equipments(equipment_code)
        if equipment is None:
            return None, f"关联加密机 {equipment_code} 不存在或已归档"

        accepted = HsmService.accepted_reading(equipment_code)
        if accepted is None:
            return self._block(entry, equipment)
        if check:
            return self._check_ok(entry, accepted)
        return self._sign_on(entry, equipment, accepted)

    # ------------------------------------------------------------------ 校验
    def _block(self, entry, equipment):
        """验收未完成时的接班结果：明确等待验收/重新核验，不生成当班记录。"""
        state = equipment.get("检修状态", "运行中")
        pending = HsmService.pending_readings(equipment.get("设备编号", ""))
        if pending:
            entry["接班状态"] = STATE_WAIT_CHECK
            reason = (
                f"{equipment.get('设备编号')}已有新读数 {pending[-1].get('读数')} 未验收，"
                "需重新核验后才能接班"
            )
        else:
            entry["接班状态"] = STATE_WAIT_ACCEPT
            reason = (
                f"{equipment.get('设备编号')}当前为{state}，验收完成前不能新增当班通道"
            )
        entry["检修轮次"] = int(equipment.get("检修轮次", 0))
        entry["采用验收读数"] = ""
        entry["当班班次"] = ""
        entry["status"] = "待确认"
        entry["pending"] = True
        entry["abnormal"] = True
        return entry, f"{self.ENTITY}接班{entry['接班状态']}：{reason}"

    def _check_ok(self, entry, accepted):
        # 核验只读：显示可采用的验收轮次与读数，不启办当班、不改通道状态。
        entry["接班状态"] = STATE_READY
        entry["检修轮次"] = accepted["检修轮次"]
        entry["采用验收读数"] = accepted["读数"]
        return (
            entry,
            f"{self.ENTITY}可以接班：采用第{accepted['检修轮次']}轮验收读数 {accepted['读数']}",
        )

    def _sign_on(self, entry, equipment, accepted):
        handovers = store.rows(HANDOVER_MODULE)
        cycle = accepted["检修轮次"]
        # 同一通道同一检修轮次只办一次当班，重复接班签认幂等返回既有班次。
        existing = next(
            (row for row in handovers
             if row.get("通道编号") == entry.get("通道编号")
             and int(row.get("检修轮次", 0)) == cycle
             and row.get("状态") in ("待审", "已审")
             and row.get("签认状态") == STATE_SIGNED),
            None,
        )
        if existing is not None:
            self._apply_accepted(entry, accepted)
            entry["当班班次"] = existing["班次"]
            entry["采用验收读数"] = existing["验收读数"]
            return entry, (
                f"{self.ENTITY}已接班，沿用当班班次 {existing['班次']}"
                f"（读数 {existing['验收读数']}）"
            )

        shift = f"{entry.get('通道编号', 'CH')}-{equipment.get('设备编号', '')}-{cycle}"
        handover = {
            "id": _next_id(handovers),
            "班次": shift,
            "通道编号": entry.get("通道编号", ""),
            "设备编号": equipment.get("设备编号", ""),
            "检修轮次": cycle,
            "验收读数": accepted["读数"],
            "验收时间": accepted["验收时间"],
            "验收人": accepted["验收人"],
            "接班人": entry.get("负责人", ""),
            "状态": "待审",
            "签认状态": STATE_SIGNED,
            "status": "待审",
            "pending": True,
            "abnormal": False,
            "说明": (
                f"凭通道接班签认启办当班，采用第{cycle}轮验收读数 {accepted['读数']}"
            ),
        }
        handovers.append(handover)
        self._apply_accepted(entry, accepted)
        entry["当班班次"] = shift
        return entry, (
            f"{self.ENTITY}接班签认成功，已生成待审班次 {shift}"
            f"（第{cycle}轮验收读数 {accepted['读数']}）"
        )

    @staticmethod
    def _apply_accepted(entry, accepted):
        entry["接班状态"] = STATE_SIGNED
        entry["检修轮次"] = accepted["检修轮次"]
        entry["采用验收读数"] = accepted["读数"]
        entry["验收依据"] = (
            f"第{accepted['检修轮次']}轮 / 读数 {accepted['读数']} / "
            f"{accepted['验收时间']} / {accepted['验收人']}"
        )
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False

    # ------------------------------------------------------------------ 查询
    @classmethod
    def pending_handovers(cls, channel: str = "") -> list[dict[str, Any]]:
        rows = store.rows(HANDOVER_MODULE)
        rows = [row for row in rows if row.get("状态") == "待审"]
        if channel:
            rows = [row for row in rows if row.get("通道编号") == channel]
        return rows

    @classmethod
    def shift_detail(cls, channel: str, shift: str | None = None) -> dict[str, Any] | None:
        """已办班次详情：采用检修轮次、原验收依据与签认记录（重启后仍可查）。"""
        rows = store.rows(HANDOVER_MODULE)
        candidates = [row for row in rows if row.get("通道编号") == channel]
        if shift:
            candidates = [row for row in candidates if row.get("班次") == shift]
        if not candidates:
            return None
        record = sorted(candidates, key=lambda row: int(row.get("id", 0)))[-1]
        readings = store.rows("hsm_readings")
        accepted_reading = next(
            (row for row in readings
             if row.get("设备编号") == record.get("设备编号")
             and int(row.get("检修轮次", 0)) == int(record.get("检修轮次", 0))
             and row.get("读数") == record.get("验收读数")
             and row.get("验收状态") == "已验收"),
            None,
        )
        return {
            **record,
            "原验收读数": record.get("验收读数", ""),
            "原验收依据": accepted_reading,
            "采用检修轮次": record.get("检修轮次", 0),
        }
