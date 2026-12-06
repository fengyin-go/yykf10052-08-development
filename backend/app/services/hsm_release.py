"""加密机有效解除（`hsm_releases`）：每一轮设备异常的解除依据。

按（设备编号, 检修轮次）唯一记录一次解除，保存当时采用的验收读数与验收时间。
重复提交恢复不会新增记录，因此同一轮异常只有一次有效解除，可长期追溯。
"""
from __future__ import annotations

from app.services.base import BaseModuleService


class HsmReleaseService(BaseModuleService):
    MODULE = "hsm_releases"
    ENTITY = "解除记录"
    OPERATION_TERM = "解除核对"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "解除编号", "设备编号", "检修轮次", "采用验收读数", "验收时间", "解除时间",
    ]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["已解除"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []
