"""设备投用联动记录服务：部署员凭校准依据发出投用的受理台账。

每条记录把「投用状态」与「校准依据（CLK 编号 + 记录 id + 有效期）」同时落库，
并保留受理号、部署员、回执状态、不合格复测关联与复检接办人，
供设备工作台详情与数据校准页接办核验共同读取。
"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.linkage import CalibrationLinkage
from app.store import store


class EquipmentCommissionService(BaseModuleService):
    MODULE = "equipment_commission"
    ENTITY = "设备投用联动记录"
    OPERATION_TERM = "登记投用"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "受理号", "设备编号", "校准编号", "校准项目", "部署站点", "部署员",
        "投用时间", "回执状态", "投用状态", "校准依据", "复测关联",
        "复检接办人", "接办状态", "来源", "备注说明",
    ]
    REQUIRED_FIELDS = ["受理号", "设备编号", "校准编号"]
    STATUS_ORDER = ["待回执", "已回执"]
    ACTION_RULES = {"确认回执": "已回执"}
    NEGATIVE_ACTIONS = []

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(filters=filters, keyword=keyword, status=status, page=page, size=size)
        for item in items:
            item["_link_设备编号"] = item.get("设备编号", "")
            item["_link_校准编号"] = item.get("校准编号", "")
            item["_link_回执"] = item.get("回执状态", "")
        return items, total

    def _on_status_change(self, entry_id: int, action: str, target: str) -> None:
        entry = store.find(self.MODULE, entry_id)
        if entry and target == "已回执":
            entry["回执状态"] = "回执已到"
            entry["回执时间"] = entry.get("回执时间") or CalibrationLinkage.fmt_now()
            entry.setdefault("events", []).append({
                "at": entry["回执时间"], "type": "回执到达",
                "actor": entry.get("部署员", ""),
                "detail": f"受理号 {entry.get('受理号')} 的投用回执已到达",
            })
