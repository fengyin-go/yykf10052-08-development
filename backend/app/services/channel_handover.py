"""签名通道待审清单（`channel_handover`）：接班签认生成的待审班次。

每条记录固化本次当班采用的检修轮次、验收读数、验收时间与验收人，
作为后续复核和重启后追溯的原验收依据。
"""
from __future__ import annotations

from app.services.base import BaseModuleService


class ChannelHandoverService(BaseModuleService):
    MODULE = "channel_handover"
    ENTITY = "待审班次"
    OPERATION_TERM = "班次核对"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "班次", "通道编号", "设备编号", "检修轮次", "验收读数", "验收时间",
        "验收人", "接班人", "签认状态", "说明",
    ]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["待审", "已审", "已撤回"]
    ACTION_RULES = {"班次核对": "已审", "撤回记录": "已撤回"}
    COMPLETED_STATUSES = ("已审",)
    NEGATIVE_ACTIONS = ["撤回记录"]
