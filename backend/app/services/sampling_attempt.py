"""采样资格核验记录服务：每次「继续原受理号 / 新一轮采样」的闸门留痕。

放行与拦截都落库，记录受理号、校准依据、轮次、操作人、结论与完整资格快照，
保证重复操作不能抹去检验，也让巡检人可从设备投用联动记录核对资格。
"""
from __future__ import annotations

from app.services.base import BaseModuleService


class SamplingAttemptService(BaseModuleService):
    MODULE = "sampling_attempt"
    ENTITY = "采样资格核验记录"
    OPERATION_TERM = "核验采样资格"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "尝试号", "受理号", "设备编号", "校准编号", "校准项目", "轮次",
        "操作人", "尝试时间", "核验结果", "资格结论", "放行依据", "拦截依据", "来源",
    ]
    REQUIRED_FIELDS = ["设备编号", "轮次"]
    STATUS_ORDER = ["已放行", "已拦截"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []
