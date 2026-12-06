"""加密机检修读数（`hsm_readings`）：每一轮设备异常的读数与验收依据。

读数由加密机的“登记读数”动作生成，只在检修轮次里出现。验收状态只有三种：
待验收、已验收、验收退回；一份读数只能被验收一次。验收通过后，加密机把
“采用验收读数”固化下来，签名通道接班只引用这一份已完成的验收依据。

“恢复”动作不会重新打开已解除的一轮，因此同一检修轮次只会有一条有效解除
（见 `hsm_releases`）。
"""
from __future__ import annotations

from app.services.base import BaseModuleService


class HsmReadingService(BaseModuleService):
    MODULE = "hsm_readings"
    ENTITY = "检修读数"
    OPERATION_TERM = "读数核对"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "设备编号", "检修轮次", "读数", "登记人", "验收状态", "验收人",
        "验收时间", "验收说明",
    ]
    REQUIRED_FIELDS = []
    STATUS_ORDER = ["待验收", "已验收", "验收退回"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []
