"""设备投用 ↔ 校准联动接口：资格核对、联动台账、接办核验清单、采样尝试闸门。

这些两阶段路径必须在通用资源路由 ``GET /api/{module}/{entry_id}``（entry_id 为 int）
之前注册，否则会被动态路由抢先匹配成 422。
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.schemas import ActionResult
from app.services.linkage import CalibrationLinkage
from app.store import store

router = APIRouter(prefix="/api/linkage", tags=["设备校准联动"])


class SamplingAttemptRequest(BaseModel):
    equipment_id: str | None = None
    item: str | None = None
    acceptance_no: str | None = None
    # continue_original = 凭原受理号继续在办作业；new_round = 另开新一轮采样
    purpose: str = "new_round"
    operator: str | None = None
    round_label: str | None = None
    source: str | None = None


@router.get("/qualification")
def qualification(
    equipment_id: str | None = None,
    item: str | None = None,
    acceptance_no: str | None = None,
) -> dict:
    """巡检人/设备操作员核对某设备（可带原受理号）当前采样资格的统一口径。"""
    return CalibrationLinkage.evaluate(
        store,
        equipment_id=equipment_id or None,
        item=item or None,
        acceptance_no=acceptance_no or None,
    )


@router.get("/commission-links")
def commission_links(equipment_id: str | None = None) -> dict:
    """设备投用联动记录（受理号、CLK 校准依据、回执、复检接办人、来源）。"""
    return CalibrationLinkage.commission_links(store, equipment_id=equipment_id or None)


@router.get("/verification-worklist")
def verification_worklist() -> dict:
    """数据校准页「按设备投用联动记录接办核验」的工作清单。"""
    return CalibrationLinkage.verification_worklist(store)


@router.post("/sampling-attempt", response_model=ActionResult)
def sampling_attempt(body: SamplingAttemptRequest) -> ActionResult:
    """采样尝试闸门：放行/拦截都写入 sampling_attempt 留痕。"""
    result = CalibrationLinkage.record_sampling_attempt(
        store,
        equipment_id=body.equipment_id or "",
        item=body.item,
        acceptance_no=body.acceptance_no,
        purpose=body.purpose,
        operator=body.operator or "",
        round_label=body.round_label,
        source=body.source or "联动资格接口",
    )
    return ActionResult(ok=result["ok"], message=result["message"], entry=result["attempt"])
