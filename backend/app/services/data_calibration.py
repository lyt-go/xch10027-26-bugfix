"""数据校准领域服务：校准记录的状态流转与设备投用联动接办核验。

校准状态只能由本模块动作流转；「标记不合格」（或「签发复测」）即正式签发，
会把签发信息与不合格实测来源写回设备投用联动台账，驱动采样资格闸门。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import CrossModule
from app.services.linkage import CalibrationLinkage
from app.store import store


class DataCalibrationService(BaseModuleService):
    MODULE = "data_calibration"
    ENTITY = "校准记录"
    OPERATION_TERM = "执行校准"
    ACTION_HOLD = None
    # 校准编号（CLK8/CLK9）、有效期与复测来源字段随登记/动作一起落库，
    # 使校准列表、设备详情与联动台账使用同一套依据。
    LIST_FIELDS = [
        "校准编号", "仪器编号", "校准项目", "标准值", "实测值", "偏差分析",
        "校准人", "校准日期", "有效期至", "有效班次", "复测类型", "关联受理号",
        "备注说明",
    ]
    REQUIRED_FIELDS = ["仪器编号", "校准项目", "标准值"]
    STATUS_ORDER = ["待校准", "已校准", "已确认", "不合格"]
    ACTION_RULES = {
        "执行校准": "已校准",
        "接单复测": "已校准",
        "确认结果": "已确认",
        "标记不合格": "不合格",
        "签发复测": "不合格",
    }
    NEGATIVE_ACTIONS = ["标记不合格", "签发复测"]

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(filters=filters, keyword=keyword, status=status, page=page, size=size)
        commissions = store.rows("equipment_commission")
        for item in items:
            equipment_id = item.get("仪器编号", "")
            equipment = [r for r in store.rows("equipment_deploy")
                         if r.get("设备编号") == equipment_id]
            item["_link_equipment"] = len(equipment)
            item["_equipment_status"] = equipment[0].get("status", "未部署") if equipment else "未部署"

            cal_id = item.get("id")
            cal_no = str(item.get("校准编号") or "").strip()
            acceptance_no = str(item.get("关联受理号") or "").strip()
            links = [
                r for r in commissions
                if str(r.get("校准记录id")) == str(cal_id)
                or (cal_no and str(r.get("校准编号") or "").strip() == cal_no)
                or (acceptance_no and str(r.get("受理号") or "").strip() == acceptance_no)
            ]
            if links:
                link = sorted(links, key=lambda r: int(r.get("id", 0) or 0))[-1]
                item["_link_acceptance"] = link.get("受理号", "")
                item["_link_commission"] = len(links)
                item["_link_recheck_owner"] = (
                    item.get("复检接办人") or link.get("复检接办人") or "待接办"
                )
                item["_link_receipt"] = link.get("回执状态", "")
            if item.get("status") == "不合格":
                item["_link_issue_state"] = "正式不合格已签发"
            elif item.get("复测类型"):
                item["_link_issue_state"] = "复测草单未签发"
        return items, total

    def cross_module_snapshot(self) -> dict:
        return CrossModule.equipment_calibration_status(store)

    # ── 数据校准页：按设备投用联动记录接办复检核验 ──

    def run_action(self, entry_id: int, action: str, payload: Any | None = None):
        if action == "接办核验":
            with store.edit(self.MODULE):
                return self._accept_verification(entry_id, payload)
        return super().run_action(entry_id, action, payload)

    def _accept_verification(self, entry_id: int, payload: Any):
        cal = store.find(self.MODULE, entry_id)
        if cal is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        values = getattr(payload, "values", None)
        if not isinstance(values, dict):
            values = payload if isinstance(payload, dict) else {}
        person = str(
            getattr(payload, "operator", None)
            or values.get("接办人")
            or values.get("复检接办人")
            or cal.get("复检接办人")
            or ""
        ).strip()

        if not CalibrationLinkage.is_formal_rejection(cal):
            return None, (
                f"{CalibrationLinkage.cal_label(cal)} 尚未正式签发为不合格，"
                "只能对已签发的同项目复测按设备投用联动记录接办核验"
            )
        if not str(cal.get("关联受理号") or "").strip() and not str(cal.get("复测类型") or "").strip():
            return None, "该校准记录缺少设备投用联动来源（关联受理号/复测类型），无法接办核验"

        owner = CalibrationLinkage.accept_retest_verification(store, cal, person)
        acceptance_no = cal.get("关联受理号", "")
        return cal, (
            f"复检核验已由 {owner} 接办：依据设备投用联动记录 {acceptance_no or '（校准来源）'} "
            f"核对 {CalibrationLinkage.cal_label(cal)}（{cal.get('校准项目', '')}），"
            "接办人与时间已同步写入校准记录和投用联动台账。"
        )

    # ── 状态流转钩子：签发留痕 + 联动写回；接单记录草单状态 ──

    def _on_status_change(self, entry_id: int, action: str, target: str) -> None:
        cal = store.find(self.MODULE, entry_id)
        if cal is None:
            return
        now = CalibrationLinkage.fmt_now()
        if target == "不合格":
            # 「标记不合格」/「签发复测」即正式签发：不合格实测与签发来源都留在本记录。
            cal["正式签发"] = True
            cal["签发时间"] = cal.get("签发时间") or now
            cal["签发人"] = cal.get("签发人") or cal.get("校准人") or "校准员"
            cal["签发动作"] = action
            CalibrationLinkage.sync_issuance_to_commission(
                store, cal, actor=str(cal.get("签发人") or "校准员")
            )
        elif action == "接单复测" and cal.get("复测类型"):
            # 已接单的不合格复测草单：有实测、未签发，不改变原有效校准的资格。
            cal["已接单"] = True
            cal["接单时间"] = cal.get("接单时间") or now
            cal["接单状态"] = "已接单（复测草单，尚未签发）"
