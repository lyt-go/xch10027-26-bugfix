"""设备部署领域服务：链接各监测模块和数据校准，承载设备投用联动。

修复要点：
- 「标记运行」只更新设备自身状态/运行事件，**不再回写或覆盖校准记录**
  （旧实现跨模块修改的是事务外反序列化副本，从未落库，导致工作台显示已办、
  校准列表却卡在待校准；重复标记还可能掩盖检验状态）。
- 设备列表/详情的「投用资格」统一由 ``CalibrationLinkage.evaluate`` 按
  同设备编号+同校准项目的正式校准结论实时计算，列表与详情同一口径。
- 「投用登记」动作把设备状态与校准依据（CLK8 等）在同一事务写入
  设备投用联动台账；「继续采样/新开采样」动作走采样资格闸门并逐次留痕。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import CrossModule
from app.services.linkage import CalibrationLinkage, LinkageError
from app.store import store


class EquipmentDeployService(BaseModuleService):
    MODULE = "equipment_deploy"
    ENTITY = "设备记录"
    OPERATION_TERM = "确认部署"
    ACTION_HOLD = None
    LIST_FIELDS = ["设备编号", "设备类型", "部署站点", "部署深度", "回收日期", "负责人", "设备状态", "备注说明"]
    REQUIRED_FIELDS = ["设备编号", "设备类型", "部署站点"]
    STATUS_ORDER = ["待部署", "已部署", "运行中", "已回收"]
    ACTION_RULES = {"确认部署": "已部署", "标记运行": "运行中", "回收设备": "已回收"}
    NEGATIVE_ACTIONS = []

    # ── 列表/详情：统一附加上报口径一致的投用资格与联动记录 ──

    def _attach_linkage(self, item: dict[str, Any]) -> dict[str, Any]:
        equipment_id = item.get("设备编号", "")
        verdict = CalibrationLinkage.evaluate(store, equipment_id=equipment_id)
        current = verdict["current"]
        basis = current.get("basis") or {}
        blocking = current.get("blocking") or {}

        item["_qualification_eligible"] = current["eligible"]
        item["_qualification_reason"] = current["reason"]
        item["_qualification_basis"] = basis.get("校准编号", "")
        item["_qualification_blocking"] = blocking.get("校准编号", "")
        # 以下 _link_ 前缀字段会被工作台「跨模块链接」列直接渲染
        item["_link_投用资格"] = current["decision"]
        item["_link_校准依据"] = basis.get("校准编号") or "无有效依据"
        if blocking.get("校准编号"):
            item["_link_不合格签发"] = blocking["校准编号"]

        links = [
            r for r in store.rows("equipment_commission")
            if r.get("设备编号") == equipment_id
        ]
        item["_link_投用联动"] = len(links)
        if links:
            latest_link = sorted(links, key=lambda r: int(r.get("id", 0) or 0))[-1]
            item["_latest_acceptance_no"] = latest_link.get("受理号", "")
            item["_link_原受理号"] = latest_link.get("受理号", "")
            item["_link_回执状态"] = latest_link.get("回执状态", "")
            item["_link_复检接办"] = latest_link.get("复检接办人") or "待接办"

        # 详情页使用的完整投影（列表接口也会带上，体积可控）
        item["qualification"] = verdict
        item["commission_links"] = links
        item["station_backups"] = verdict.get("station_backups", [])
        return item

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(filters=filters, keyword=keyword, status=status, page=page, size=size)
        for item in items:
            station = item.get("部署站点", "")
            equipment_id = item.get("设备编号", "")
            calibrations = [r for r in store.rows("data_calibration")
                            if r.get("仪器编号") == equipment_id]
            quality = CrossModule.water_quality_by_station(store, station)
            nutrient = CrossModule.nutrients_by_station(store, station)
            item["_link_calibration"] = len(calibrations)
            item["_link_quality"] = len(quality)
            item["_link_nutrient"] = len(nutrient)
            self._attach_linkage(item)
        return items, total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        return self._attach_linkage(entry)

    def cross_module_snapshot(self) -> dict:
        return CrossModule.equipment_calibration_status(store)

    # ── 动作分派：保留通用状态动作，新增联动动作 ──

    def run_action(self, entry_id: int, action: str, payload: Any | None = None):
        if action in ("投用登记", "继续采样", "新开采样"):
            with store.edit(self.MODULE):
                return self._linkage_action(entry_id, action, payload)
        return super().run_action(entry_id, action, payload)

    @staticmethod
    def _payload_values(payload: Any) -> dict[str, Any]:
        values = getattr(payload, "values", None)
        if isinstance(values, dict):
            return values
        if isinstance(payload, dict):
            return payload
        return {}

    def _linkage_action(self, entry_id: int, action: str, payload: Any):
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        values = self._payload_values(payload)
        operator = str(
            getattr(payload, "operator", None)
            or values.get("操作人")
            or values.get("部署员")
            or ""
        ).strip()

        if action == "投用登记":
            return self._action_register_commission(entry, values, operator)

        purpose = "continue_original" if action == "继续采样" else "new_round"
        result = CalibrationLinkage.record_sampling_attempt(
            store,
            equipment_id=entry.get("设备编号", ""),
            item=values.get("校准项目") or None,
            acceptance_no=values.get("受理号") or values.get("acceptance_no") or None,
            purpose=purpose,
            operator=operator or entry.get("负责人", ""),
            round_label=values.get("轮次"),
            source=f"设备部署工作台动作「{action}」",
        )
        if result["ok"]:
            return entry, result["message"]
        # 业务闸门拦截：不改变设备状态，但拦截记录已在同一流程留痕。
        return None, result["message"]

    def _action_register_commission(self, entry: dict[str, Any], values: dict[str, Any], operator: str):
        cal_no = str(values.get("校准编号") or values.get("calibration_no") or "").strip()
        cal_id = values.get("校准记录id") or values.get("calibration_id")
        cal = None
        for row in store.rows("data_calibration"):
            if cal_id not in (None, "") and str(row.get("id")) == str(cal_id):
                cal = row
                break
            if cal_no and str(row.get("校准编号") or "").strip() == cal_no:
                cal = row
                break
        if cal is None:
            return None, (
                f"未找到校准依据「{cal_no or cal_id or '未指定'}」：投用登记必须指定本设备"
                "同仪器、同项目且已确认在有效期内的 CLK 校准编号"
            )
        try:
            record = CalibrationLinkage.register_commission(
                store,
                equipment=entry,
                cal=cal,
                acceptance_no=str(values.get("受理号") or "").strip(),
                deployer=operator or str(values.get("部署员") or entry.get("负责人", "")),
                deployed_at=str(values.get("投用时间") or "").strip(),
                remark=str(values.get("备注说明") or ""),
            )
        except LinkageError as exc:
            return None, str(exc)
        return entry, (
            f"投用联动已登记：受理号 {record['受理号']}，校准依据 {record['校准编号']} "
            f"与设备 {entry.get('设备编号')} 的投用状态已同时落库；回执未到，可在设备详情/联动记录中随时核对。"
        )

    # ── 通用状态流转钩子：只同步设备自身字段与运行事件，绝不改校准 ──

    def _on_status_change(self, entry_id: int, action: str, target: str) -> None:
        entry = store.find(self.MODULE, entry_id)
        if not entry:
            return
        # LIST_FIELDS 中的「设备状态」是工作台列与详情共用的展示字段，保持与状态机一致。
        entry["设备状态"] = target
        if target == "运行中":
            entry.setdefault("run_events", []).append({
                "at": CalibrationLinkage.fmt_now(),
                "action": action,
                "target": target,
                "note": "标记运行仅更新设备运行状态；校准状态与检验留痕由数据校准联动维护，不被本次操作改写或抹去。",
            })
