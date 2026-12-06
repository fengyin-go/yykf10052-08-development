"""加密机状态领域服务：检修流转、验收读数与解除判定。

动作链：

    运行中 -> 停接（停接待检修，轮次 +1）
          -> 登记读数（待验收）
          -> 验收通过（已验收，固化“采用验收读数”）
              -> 恢复（已恢复，本轮异常有效解除，生成一条解除记录）
          -> 验收退回（验收退回，需重新登记读数）
    已验收/已恢复期间补报新的异常读数 -> 视为新一轮检修（检修轮次 +1）
          -> 待验收（旧的有效解除保留，但新读数不得被接班引用）

- 检修状态只能依照已完成的验收阶段推进：未通过验收不能恢复，签名通道也不能
  据此新增当班通道。
- 同一轮设备异常只能有一次有效解除：`hsm_releases` 按（设备编号, 检修轮次）
  唯一记录，重复提交恢复是幂等返回，不会生成第二条解除。
- 读数与验收依据落在 `hsm_readings` 子记录，重启后仍可追溯“曾使用哪一次读数”。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

STATE_OPERATING = "运行中"
STATE_SUSPENDED = "停接待检修"
STATE_READING = "待验收"
STATE_ACCEPTED = "已验收"
STATE_RESTORED = "已恢复"
STATE_REJECTED = "验收退回"

READINGS_MODULE = "hsm_readings"
RELEASES_MODULE = "hsm_releases"

EVENT_LOG_FIELD = "检修履历"
LATEST_READING_FIELD = "最新读数"
ACCEPTED_READING_FIELD = "采用验收读数"
ACCEPTED_AT_FIELD = "验收时间"
ACCEPTED_BY_FIELD = "验收人"
CYCLE_FIELD = "检修轮次"


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class HsmService(BaseModuleService):
    MODULE = "hsm"
    ENTITY = "加密机"
    OPERATION_TERM = "状态确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "设备编号", "运行状态", "密钥槽数", "温度读数", "负责人", "附注",
        "检修状态", LATEST_READING_FIELD, ACCEPTED_READING_FIELD,
        ACCEPTED_AT_FIELD, CYCLE_FIELD,
    ]
    REQUIRED_FIELDS = ["设备编号", "运行状态", "密钥槽数"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "状态确认": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "停接": STATE_SUSPENDED,
        "转检修": STATE_SUSPENDED,
        "开始检修": STATE_SUSPENDED,
        "登记读数": STATE_READING,
        "补报读数": STATE_READING,
        "验收": STATE_ACCEPTED,
        "验收通过": STATE_ACCEPTED,
        "验收退回": STATE_REJECTED,
        "恢复": STATE_RESTORED,
        "提交恢复": STATE_RESTORED,
    }
    NEGATIVE_ACTIONS = ["撤回记录", "停接"]
    HANDLED_ACTIONS = {
        "停接", "转检修", "开始检修",
        "登记读数", "补报读数",
        "验收", "验收通过", "验收退回",
        "恢复", "提交恢复",
    }

    def _create_entry(self, values):
        entry, missing = super()._create_entry(values)
        if entry is not None:
            # 新登记的加密机默认运行中；检修状态必须通过“停接”进入。
            entry["检修状态"] = entry.get("检修状态") or STATE_OPERATING
            entry[EVENT_LOG_FIELD] = entry.get(EVENT_LOG_FIELD) or []
            entry[CYCLE_FIELD] = entry.get(CYCLE_FIELD) or 0
            entry[LATEST_READING_FIELD] = entry.get(LATEST_READING_FIELD) or ""
            entry[ACCEPTED_READING_FIELD] = entry.get(ACCEPTED_READING_FIELD) or ""
            entry[ACCEPTED_AT_FIELD] = entry.get(ACCEPTED_AT_FIELD) or ""
            entry[ACCEPTED_BY_FIELD] = entry.get(ACCEPTED_BY_FIELD) or ""
            entry["有效解除"] = entry.get("有效解除") or ""
        return entry, missing

    def run_action(self, entry_id, action, values=None):
        # 检修动作会同时写读数与解除记录，必须在同一事务里读最新快照再校验。
        with store.edit(self.MODULE, READINGS_MODULE, RELEASES_MODULE):
            return self._run_action(entry_id, action, values or {})

    def _run_action(self, entry_id, action, values=None):
        if action not in self.HANDLED_ACTIONS:
            return super()._run_action(entry_id, action, values)
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        handler = {
            "停接": self._suspend,
            "转检修": self._suspend,
            "开始检修": self._suspend,
            "登记读数": self._register_reading,
            "补报读数": self._register_reading,
            "验收": self._accept,
            "验收通过": self._accept,
            "验收退回": self._reject,
            "恢复": self._restore,
            "提交恢复": self._restore,
        }[action]
        return handler(entry, action, values or {})

    def _suspend(self, entry, action, values):
        state = entry.get("检修状态", STATE_OPERATING)
        if state not in (STATE_OPERATING, STATE_RESTORED, STATE_ACCEPTED):
            return None, f"{self.ENTITY}当前为{state}，不能重复停接"
        self._start_round(entry, f"第{int(entry.get(CYCLE_FIELD, 0)) + 1}轮检修开始")
        return entry, f"{self.ENTITY}已停接，进入{entry['检修状态']}（第{entry[CYCLE_FIELD]}轮）"

    def _register_reading(self, entry, action, values):
        state = entry.get("检修状态", STATE_OPERATING)
        if state in (STATE_ACCEPTED, STATE_RESTORED):
            # 恢复后又出现异常读数：属于新一轮设备异常，旧解除保留但新读数待验收。
            self._start_round(entry, "补报异常读数，开启新一轮检修")
        elif state not in (STATE_SUSPENDED, STATE_READING, STATE_REJECTED):
            return None, f"{self.ENTITY}当前为{state}，只有检修轮次才能登记读数"

        reading = str(values.get("读数") or values.get("温度读数") or "").strip()
        if not reading:
            return None, "缺少读数，无法登记"
        cycle = int(entry.get(CYCLE_FIELD, 0))
        readings = store.rows(READINGS_MODULE)
        record = {
            "id": _next_id(readings),
            "设备编号": entry.get("设备编号", ""),
            "检修轮次": cycle,
            "读数": reading,
            "登记人": str(values.get("登记人") or entry.get("检修人") or entry.get("负责人", "") or "检修员"),
            "验收状态": "待验收",
            "验收人": "",
            "验收时间": "",
            "验收说明": "",
            "status": "待验收",
            "pending": True,
            "abnormal": True,
        }
        readings.append(record)
        entry[LATEST_READING_FIELD] = reading
        entry["温度读数"] = reading
        entry["检修状态"] = STATE_READING
        entry[ACCEPTED_READING_FIELD] = ""
        entry[ACCEPTED_AT_FIELD] = ""
        entry[ACCEPTED_BY_FIELD] = ""
        entry["current_reading_id"] = record["id"]
        entry["status"] = "待确认"
        entry["pending"] = True
        entry["abnormal"] = True
        self._log(entry, "登记读数", f"第{cycle}轮读数 {reading}")
        return entry, f"{self.ENTITY}已登记第{cycle}轮读数 {reading}，等待验收"

    def _accept(self, entry, action, values):
        if entry.get("检修状态") != STATE_READING:
            return None, f"{self.ENTITY}当前为{entry.get('检修状态', STATE_OPERATING)}，没有待验收读数"
        readings = store.rows(READINGS_MODULE)
        record = next(
            (row for row in readings
             if row["id"] == entry.get("current_reading_id")
             and row["验收状态"] == "待验收"),
            None,
        )
        if record is None:
            return None, "没有待验收的读数记录"
        record["验收状态"] = "已验收"
        record["验收人"] = str(
            values.get("验收人") or entry.get("验收人") or entry.get("负责人") or "验收员")
        record["验收时间"] = str(values.get("验收时间") or "") or _now()
        record["验收说明"] = str(values.get("验收说明") or "读数复核通过")
        record["status"] = "已验收"
        record["pending"] = False
        record["abnormal"] = False
        entry["检修状态"] = STATE_ACCEPTED
        entry["current_reading_id"] = record["id"]
        entry[ACCEPTED_READING_FIELD] = record["读数"]
        entry[ACCEPTED_AT_FIELD] = record["验收时间"]
        entry[ACCEPTED_BY_FIELD] = record["验收人"]
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        self._log(entry, "验收通过", f"采用读数 {record['读数']}")
        return entry, f"{self.ENTITY}第{record['检修轮次']}轮验收通过，采用读数 {record['读数']}"

    def _reject(self, entry, action, values):
        if entry.get("检修状态") != STATE_READING:
            return None, f"{self.ENTITY}当前为{entry.get('检修状态', STATE_OPERATING)}，没有待验收读数"
        readings = store.rows(READINGS_MODULE)
        record = next(
            (row for row in readings if row["id"] == entry.get("current_reading_id")), None)
        if record is not None:
            record["验收状态"] = "验收退回"
            record["验收人"] = str(values.get("验收人") or "验收员")
            record["验收时间"] = str(values.get("验收时间") or "") or _now()
            record["验收说明"] = str(values.get("验收说明") or "读数不满足验收条件")
            record["status"] = "验收退回"
            record["pending"] = False
            record["abnormal"] = True
        entry["检修状态"] = STATE_REJECTED
        entry["status"] = "待确认"
        entry["pending"] = True
        entry["abnormal"] = True
        self._log(entry, "验收退回", str(record["验收说明"] if record else "读数退回"))
        return entry, f"{self.ENTITY}验收退回，需重新登记读数"

    def _restore(self, entry, action, values):
        """恢复 = 解除本轮异常。已验收才允许；同一轮只产生一次有效解除。"""
        state = entry.get("检修状态", STATE_OPERATING)
        if state in (STATE_SUSPENDED, STATE_READING, STATE_REJECTED):
            return None, f"{self.ENTITY}当前为{state}，未通过验收不能恢复"
        cycle = int(entry.get(CYCLE_FIELD, 0))
        releases = store.rows(RELEASES_MODULE)
        existing = next(
            (row for row in releases
             if row.get("设备编号") == entry.get("设备编号")
             and int(row.get("检修轮次", 0)) == cycle),
            None,
        )
        if existing is not None:
            entry["检修状态"] = STATE_RESTORED
            entry["有效解除"] = existing["解除编号"]
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["abnormal"] = False
            return entry, (
                f"{self.ENTITY}第{cycle}轮已解除异常（{existing['解除编号']}），"
                "重复恢复不重复生效"
            )
        if state != STATE_ACCEPTED:
            return None, f"{self.ENTITY}当前为{state}，没有可解除的检修异常"

        release_id = f"REL-{entry.get('设备编号', '')}-{cycle}"
        releases.append({
            "id": _next_id(releases),
            "解除编号": release_id,
            "设备编号": entry.get("设备编号", ""),
            "检修轮次": cycle,
            "采用验收读数": entry.get(ACCEPTED_READING_FIELD, ""),
            "验收时间": entry.get(ACCEPTED_AT_FIELD, ""),
            "解除时间": _now(),
            "status": "已解除",
            "pending": False,
            "abnormal": False,
        })
        entry["检修状态"] = STATE_RESTORED
        entry["有效解除"] = release_id
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        self._log(entry, "恢复", f"使用读数 {entry.get(ACCEPTED_READING_FIELD, '')} 解除异常")
        return entry, (
            f"{self.ENTITY}已恢复，第{cycle}轮异常有效解除"
            f"（{release_id}，读数 {entry.get(ACCEPTED_READING_FIELD, '')}）"
        )

    # ------------------------------------------------------------------ 工具
    def _start_round(self, entry, reason):
        entry[CYCLE_FIELD] = int(entry.get(CYCLE_FIELD, 0)) + 1
        entry["检修状态"] = STATE_SUSPENDED
        entry[ACCEPTED_READING_FIELD] = ""
        entry[ACCEPTED_AT_FIELD] = ""
        entry[ACCEPTED_BY_FIELD] = ""
        entry["有效解除"] = ""
        entry["current_reading_id"] = None
        entry["status"] = "待确认"
        entry["pending"] = True
        entry["abnormal"] = True
        self._log(entry, "停接", reason)

    @staticmethod
    def _log(entry, action, detail):
        entry.setdefault(EVENT_LOG_FIELD, []).append({
            "轮次": entry.get(CYCLE_FIELD, 0),
            "动作": action,
            "说明": detail,
            "时间": _now(),
        })
        entry["最近动作"] = action

    # ------------------------------------------------------------------ 查询
    @classmethod
    def equipments(cls, code: str) -> dict[str, Any] | None:
        return next(
            (row for row in store.rows(cls.MODULE) if row.get("设备编号") == code), None)

    @classmethod
    def accepted_reading(cls, code: str) -> dict[str, Any] | None:
        """返回已完成验收阶段的依据；只认“采用验收读数”，不看未验收的最新读数。"""
        entry = cls.equipments(code)
        if not entry or entry.get("检修状态") not in (STATE_ACCEPTED, STATE_RESTORED):
            return None
        reading = str(entry.get(ACCEPTED_READING_FIELD, "") or "").strip()
        if not reading:
            return None
        return {
            "设备编号": code,
            "检修轮次": int(entry.get(CYCLE_FIELD, 0)),
            "读数": reading,
            "验收时间": entry.get(ACCEPTED_AT_FIELD, ""),
            "验收人": entry.get(ACCEPTED_BY_FIELD, ""),
            "最新读数": entry.get(LATEST_READING_FIELD, ""),
            "检修状态": entry.get("检修状态"),
        }

    @classmethod
    def pending_readings(cls, code: str) -> list[dict[str, Any]]:
        return [
            row for row in store.rows(READINGS_MODULE)
            if row.get("设备编号") == code and row.get("验收状态") == "待验收"
        ]

    def domain_snapshot(self):
        snapshot = super().domain_snapshot()
        readings = store.rows(READINGS_MODULE)
        snapshot["readings"] = len(readings)
        snapshot["accepted"] = sum(
            1 for row in readings if row.get("验收状态") == "已验收")
        snapshot["releases"] = len(store.rows(RELEASES_MODULE))
        return snapshot
