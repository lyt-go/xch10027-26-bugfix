"""设备投用 ↔ 数据校准联动领域引擎。

修复点与业务规则（dev_eq17 / CLK8 / CLK9 场景）：

1. 联动范围只认「同一台仪器（设备编号 == 仪器编号）+ 同一校准项目」，
   同站备用设备即使持有独立的已确认校准，也不能代替本设备的校准依据。
2. 校准状态只能由数据校准动作流转；设备「标记运行」不再回写校准状态，
   重复标记运行只追加运行事件，不能抹去任何检验/签发留痕。
3. 采样资格以校准结论的**正式签发**为准：已接单但未签发的不合格复测草单
   不中止本班仍有效的原校准（CLK8）；正式不合格（CLK9 签发）一旦落库，
   同仪器同项目不得再开新一轮采样。
4. 原投用联动记录（受理号、CLK8 依据、部署员、回执状态、来源）与不合格
   实测记录都长期保留，原投用回执始终可查；拦截/放行的采样尝试逐次留痕。

所有跨模块写回都经由 ``Store.mutate_rows``，与触发动作处于同一事务。
所有数据访问函数都显式接收 ``store``，与 CrossModule 风格一致、便于演练。
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any

EQUIP_MODULE = "equipment_deploy"
CAL_MODULE = "data_calibration"
COMMISSION_MODULE = "equipment_commission"
SAMPLING_MODULE = "sampling_attempt"


class LinkageError(ValueError):
    """联动校验不通过（依据不属于本设备/本项目、状态不满足等）。"""


# ── 时间与字段工具 ──────────────────────────────────────────────

def business_now() -> datetime:
    """业务时钟：默认取系统时间，可用 WORKBENCH_NOW 做确定性演练。"""
    override = os.environ.get("WORKBENCH_NOW")
    if override:
        try:
            return datetime.fromisoformat(override.replace("Z", ""))
        except ValueError:
            pass
    return datetime.now()


def fmt_now(now: datetime | None = None) -> str:
    return (now or business_now()).strftime("%Y-%m-%d %H:%M:%S")


def parse_datetime(value: Any) -> datetime | None:
    """宽容解析日期/日期时间；纯日期按当天 23:59:59（班次结束）处理。"""
    if value in (None, ""):
        return None
    text = str(value).strip().replace("/", "-")
    if not text:
        return None
    try:
        if len(text) == 10:
            return datetime.strptime(text, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        return datetime.fromisoformat(text)
    except ValueError:
        try:
            return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None


def norm(value: Any) -> str:
    return str(value or "").strip()


def cal_label(cal: dict[str, Any] | None) -> str:
    if not cal:
        return ""
    return norm(cal.get("校准编号")) or f"校准记录#{cal.get('id')}"


# ── 规则判定（不依赖 store） ───────────────────────────────────

def scope_matches(cal: dict[str, Any], equipment_id: str, item: str | None = None) -> bool:
    """联动作用域：仪器编号必须完全相同；校准项目精确匹配（允许补充说明包含）。"""
    if norm(cal.get("仪器编号")) != norm(equipment_id):
        return False
    target = norm(item)
    if not target:
        return True
    actual = norm(cal.get("校准项目"))
    if actual == target:
        return True
    return bool(actual and (target in actual or actual in target))


def is_formal_rejection(cal: dict[str, Any]) -> bool:
    """「不合格」是校准状态机的终态否定动作（标记不合格/签发复测即正式签发）。"""
    return norm(cal.get("status")) == "不合格"


def calibration_usable(cal: dict[str, Any], now: datetime | None = None) -> bool:
    """可作为采样依据：已确认、在有效期窗口内。"""
    now = now or business_now()
    if norm(cal.get("status")) != "已确认":
        return False
    end = parse_datetime(cal.get("有效期至"))
    if end is not None and now > end:
        return False
    start = parse_datetime(cal.get("有效期自"))
    if start is not None and now < start:
        return False
    return True


def cal_ref(cal: dict[str, Any]) -> dict[str, Any]:
    return {
        "calibration_id": cal.get("id"),
        "校准编号": cal_label(cal),
        "仪器编号": cal.get("仪器编号", ""),
        "校准项目": cal.get("校准项目", ""),
        "标准值": cal.get("标准值", ""),
        "实测值": cal.get("实测值", ""),
        "偏差分析": cal.get("偏差分析", ""),
        "校准人": cal.get("校准人", ""),
        "校准日期": cal.get("校准日期", ""),
        "有效期至": cal.get("有效期至", ""),
        "status": cal.get("status", ""),
        "正式签发": bool(cal.get("正式签发") or is_formal_rejection(cal)),
        "签发时间": cal.get("签发时间", ""),
    }


def _latest(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rows:
        return None
    return sorted(rows, key=lambda r: (int(r.get("id", 0) or 0), norm(r.get("校准日期"))))[-1]


# ── 记录查找 ────────────────────────────────────────────────────

def find_equipment(
    store, *, equipment_id: str | None = None, equipment_row_id: int | None = None
) -> dict[str, Any] | None:
    rows = store.rows(EQUIP_MODULE)
    if equipment_row_id is not None:
        for row in rows:
            if row.get("id") == equipment_row_id:
                return row
    if equipment_id:
        key = norm(equipment_id).casefold()
        for row in rows:
            if norm(row.get("设备编号")).casefold() == key:
                return row
    return None


def find_commission(store, acceptance_no: str | None) -> dict[str, Any] | None:
    key = norm(acceptance_no).casefold()
    if not key:
        return None
    for row in store.rows(COMMISSION_MODULE):
        if norm(row.get("受理号")).casefold() == key:
            return row
    return None


def scope_calibrations(store, equipment_id: str, item: str | None = None) -> list[dict[str, Any]]:
    return [
        cal for cal in store.rows(CAL_MODULE)
        if scope_matches(cal, equipment_id, item)
    ]


def best_basis(store, equipment_id: str, item: str | None, now: datetime | None = None):
    return _latest([c for c in scope_calibrations(store, equipment_id, item) if calibration_usable(c, now)])


def latest_rejection(store, equipment_id: str, item: str | None = None):
    return _latest([c for c in scope_calibrations(store, equipment_id, item) if is_formal_rejection(c)])


def station_backups(store, equipment: dict[str, Any] | None, now: datetime | None = None) -> list[dict[str, Any]]:
    """同站其他设备及其独立校准；显式标注不可替代本设备依据。"""
    now = now or business_now()
    station = norm(equipment.get("部署站点")) if equipment else ""
    self_id = norm(equipment.get("设备编号")) if equipment else ""
    result: list[dict[str, Any]] = []
    if not station:
        return result
    for peer in store.rows(EQUIP_MODULE):
        if norm(peer.get("部署站点")) != station or norm(peer.get("设备编号")) == self_id:
            continue
        peer_id = norm(peer.get("设备编号"))
        peer_cals = [c for c in store.rows(CAL_MODULE) if norm(c.get("仪器编号")) == peer_id]
        basis = _latest([c for c in peer_cals if calibration_usable(c, now)])
        rejection = latest_rejection(store, peer_id)
        statuses: dict[str, int] = {}
        for cal in peer_cals:
            st = norm(cal.get("status")) or "未知"
            statuses[st] = statuses.get(st, 0) + 1
        result.append({
            "equipment_row_id": peer.get("id"),
            "equipment_id": peer_id,
            "设备类型": peer.get("设备类型", ""),
            "station": station,
            "status": peer.get("status", ""),
            "负责人": peer.get("负责人", ""),
            "independent_calibration": cal_ref(basis) if basis else None,
            "calibration_statuses": statuses,
            "has_formal_rejection": rejection is not None,
            "qualification_eligible": basis is not None and rejection is None,
            "substitute_for": self_id,
            "can_substitute": False,
            "note": "同站备用设备，校准为独立确认；联动按设备编号+校准项目隔离，不能代替本设备依据。",
        })
    return result


# ── 资格总判定（列表/详情/巡检核对共用同一口径） ─────────────────

def evaluate(
    store,
    *,
    equipment_id: str | None = None,
    item: str | None = None,
    acceptance_no: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or business_now()
    acceptance = find_commission(store, acceptance_no)
    if acceptance is not None:
        equipment_id = equipment_id or acceptance.get("设备编号")
        item = item or acceptance.get("校准项目")

    equipment = find_equipment(store, equipment_id=equipment_id) if equipment_id else None
    if equipment is not None:
        equipment_id = norm(equipment.get("设备编号"))

    # 未显式给受理号时，附带该设备最新一条投用联动记录，供设备详情/工作台核对原投用。
    latest_commission = acceptance
    if latest_commission is None and equipment_id:
        links = [r for r in store.rows(COMMISSION_MODULE)
                 if norm(r.get("设备编号")).casefold() == norm(equipment_id).casefold()]
        latest_commission = _latest(links)

    # 未指定项目时，取该设备最近一条校准项目（通常即本次联动项目）。
    if not item and equipment_id:
        mine = [c for c in store.rows(CAL_MODULE) if norm(c.get("仪器编号")) == norm(equipment_id)]
        latest_cal = _latest(mine)
        if latest_cal:
            item = norm(latest_cal.get("校准项目"))

    basis = best_basis(store, equipment_id or "", item, now) if equipment_id else None
    blocking = latest_rejection(store, equipment_id or "", item) if equipment_id else None
    eligible = blocking is None and basis is not None

    if blocking is not None:
        reason = (
            f"同仪器 {equipment_id}、同项目「{item}」的复测 {cal_label(blocking)} "
            f"已正式签发为不合格（签发时间 {blocking.get('签发时间') or blocking.get('校准日期') or '—'}），"
            "按联动规则不得再开新采样；原投用受理记录仍保留可查。"
        )
    elif basis is None:
        backups = station_backups(store, equipment, now)
        backup_hint = ""
        usable_backup = next((b for b in backups if b.get("independent_calibration")), None)
        if usable_backup:
            backup_hint = (
                f" 同站备用设备 {usable_backup['equipment_id']} 虽有独立确认的 "
                f"{usable_backup['independent_calibration']['校准编号']}，但不能替代本设备依据。"
            )
        reason = f"设备 {equipment_id or '—'} 缺少同仪器同项目且在有效期内的已确认校准依据。{backup_hint}"
    else:
        reason = (
            f"{cal_label(basis)} 已确认且在本班有效期内"
            f"（有效期至 {basis.get('有效期至') or '未注明'}），"
            f"可作为「{item}」采样的校准依据。"
        )

    equipment_view = None
    if equipment is not None:
        equipment_view = {
            "equipment_row_id": equipment.get("id"),
            "equipment_id": equipment_id,
            "设备类型": equipment.get("设备类型", ""),
            "status": equipment.get("status", ""),
            "部署站点": equipment.get("部署站点", ""),
            "负责人": equipment.get("负责人", ""),
            "当前投用受理号": equipment.get("当前投用受理号", ""),
            "当前校准依据编号": equipment.get("当前校准依据编号", ""),
        }
    elif equipment_id:
        equipment_view = {"equipment_row_id": None, "equipment_id": equipment_id}

    return {
        "checked_at": fmt_now(now),
        "business_date": now.strftime("%Y-%m-%d"),
        "scope_rule": "仅匹配相同设备编号（同一仪器）且相同校准项目；同站备用设备的已确认校准不能替代。",
        "equipment": equipment_view,
        "item": item or "",
        "current": {
            "eligible": eligible,
            "decision": "可采样" if eligible else "禁止新开采样",
            "reason": reason,
            "basis": cal_ref(basis) if basis else None,
            "blocking": cal_ref(blocking) if blocking else None,
        },
        # 原投用联动记录原样返回：回执未到/办理中也始终可查，不被后续签发抹除。
        # acceptance 为本次显式核对的受理号记录；latest_commission 为设备最新联动记录。
        "acceptance": acceptance,
        "original_commission": acceptance or latest_commission,
        "latest_commission": latest_commission,
        "station_backups": station_backups(store, equipment, now),
    }


# ── 投用联动登记（状态 + 校准依据同时落库） ─────────────────────

def register_commission(
    store,
    *,
    equipment: dict[str, Any],
    cal: dict[str, Any],
    acceptance_no: str = "",
    deployer: str = "",
    deployed_at: str = "",
    remark: str = "",
    source: str = "",
) -> dict[str, Any]:
    equipment_id = norm(equipment.get("设备编号"))
    if norm(cal.get("仪器编号")) != equipment_id:
        raise LinkageError(
            f"校准依据 {cal_label(cal)} 属于仪器 {cal.get('仪器编号')}，"
            f"与设备 {equipment_id} 不是同号仪器，联动只处理相同仪器及本次校准项目"
        )
    item = norm(cal.get("校准项目"))
    if norm(cal.get("status")) != "已确认":
        raise LinkageError(
            f"校准 {cal_label(cal)} 当前状态为「{cal.get('status')}」，"
            "只有已确认且在有效期内的校准才能作为投用依据"
        )
    now = business_now()
    if not calibration_usable(cal, now):
        raise LinkageError(
            f"校准 {cal_label(cal)} 已超出有效期（有效期至 {cal.get('有效期至') or '未注明'}），"
            "不能作为本班投用依据"
        )
    blocking = latest_rejection(store, equipment_id, item)
    if blocking is not None:
        raise LinkageError(
            f"同仪器同项目存在已正式签发的不合格复测 {cal_label(blocking)}，"
            "不能再凭旧校准发出投用"
        )

    rows = store.rows(COMMISSION_MODULE)
    next_id = max((int(r.get("id", 0) or 0) for r in rows), default=0) + 1
    no = norm(acceptance_no) or f"SL-{equipment_id}-{now.strftime('%Y%m%d%H%M%S')}"
    if find_commission(store, no) is not None:
        raise LinkageError(f"受理号 {no} 已存在，请勿重复登记投用联动")

    actor = deployer or norm(equipment.get("负责人")) or "部署员"
    at = deployed_at or fmt_now(now)
    basis_text = (
        f"{cal_label(cal)}（校准记录id={cal.get('id')}，项目「{item}」，"
        f"已确认，实测 {cal.get('实测值', '')}，有效期至 {cal.get('有效期至') or '未注明'}）"
    )
    record: dict[str, Any] = {
        "id": next_id,
        "status": "待回执",
        "pending": True,
        "abnormal": False,
        "受理号": no,
        "设备编号": equipment_id,
        "设备记录id": equipment.get("id"),
        "校准编号": norm(cal.get("校准编号")),
        "校准记录id": cal.get("id"),
        "校准项目": item,
        "部署站点": equipment.get("部署站点", ""),
        "部署员": actor,
        "投用时间": at,
        "回执状态": "回执未到",
        "回执时间": "",
        "投用状态": "已发出投用",
        "校准依据": basis_text,
        "校准依据_ref": {"module": CAL_MODULE, "id": cal.get("id"), "校准编号": norm(cal.get("校准编号"))},
        "资格快照": {"eligible": True, "basis": cal_ref(cal), "checked_at": fmt_now(now)},
        "复测关联": "",
        "复检接办人": "",
        "接办时间": "",
        "接办状态": "未接办",
        "来源": source or "设备部署工作台「投用登记」联动写回",
        "来源类型": "设备投用联动记录",
        "备注说明": remark or f"部署员 {actor} 凭本班仍在有效期内的 {cal_label(cal)} 实际发出投用；回执尚未到达，原投用受理记录保留可查。",
        "events": [
            {"at": at, "type": "投用发出", "actor": actor,
             "detail": f"受理号 {no}；校准依据 {cal_label(cal)}；设备状态与校准依据同时落库"}
        ],
    }

    store.mutate_rows(COMMISSION_MODULE, lambda rs: rs.append(record))

    # 设备工作台/详情共用的去规范化依据：状态与校准依据在同一事务内同时落库。
    equipment["当前投用受理号"] = no
    equipment["当前校准依据编号"] = norm(cal.get("校准编号"))
    equipment["当前校准依据id"] = cal.get("id")
    equipment["投用资格"] = f"可用：{cal_label(cal)}"
    equipment.setdefault("linkage_events", []).append(
        {"at": at, "type": "投用登记", "acceptance_no": no,
         "calibration": cal_label(cal), "actor": actor}
    )
    return record


# ── CLK9 签发 → 联动台账写回 ──────────────────────────────────

def sync_issuance_to_commission(store, cal: dict[str, Any], *, actor: str = "") -> dict[str, Any] | None:
    """校准正式签发不合格时，把结论与来源写回对应的设备投用联动记录。"""
    no = norm(cal.get("关联受理号"))
    if not no or find_commission(store, no) is None:
        return None
    now = fmt_now()
    cal_no = cal_label(cal)
    person = actor or norm(cal.get("校准人")) or "校准员"

    def _mutate(rows: list[dict[str, Any]]) -> None:
        for row in rows:
            if norm(row.get("受理号")).casefold() != no.casefold():
                continue
            row["复测关联"] = cal_no
            row["复测结论"] = f"{cal_no} 同项目不合格复测已正式签发：实测 {cal.get('实测值', '')}"
            row.setdefault("events", []).append({
                "at": now, "type": "不合格签发", "actor": person,
                "detail": f"{cal_no}（{cal.get('校准项目', '')}）判定不合格并签发；"
                          "同仪器同项目停止新开采样，原投用回执仍可查",
            })

    store.mutate_rows(COMMISSION_MODULE, _mutate)
    return {"acceptance_no": no, "calibration": cal_no, "issued_at": now}


# ── 数据校准页按投用联动记录接办复检核验 ─────────────────────────

def accept_retest_verification(store, cal: dict[str, Any], person: str = "") -> str:
    person = norm(person) or norm(cal.get("复检接办人")) or norm(cal.get("校准人")) or "校准核验岗"
    now = fmt_now()
    cal["复检接办人"] = person
    cal["接办时间"] = now
    cal["接办状态"] = "已接办核验"
    cal["复检接办说明"] = f"{person} 按设备投用联动记录接办 {cal_label(cal)} 复检核验"

    no = norm(cal.get("关联受理号"))
    if no:
        def _mutate(rows: list[dict[str, Any]]) -> None:
            for row in rows:
                if norm(row.get("受理号")).casefold() != no.casefold():
                    continue
                row["复检接办人"] = person
                row["接办时间"] = now
                row["接办状态"] = "已接办"
                row.setdefault("events", []).append({
                    "at": now, "type": "复检接办", "actor": person,
                    "detail": f"数据校准页按投用联动 {no} 接办 {cal_label(cal)} 复检核验",
                })

        store.mutate_rows(COMMISSION_MODULE, _mutate)
    return person


# ── 采样尝试闸门（继续原受理号 / 新一轮），逐次留痕 ──────────────

def record_sampling_attempt(
    store,
    *,
    equipment_id: str = "",
    item: str | None = None,
    acceptance_no: str | None = None,
    purpose: str = "new_round",
    operator: str = "",
    round_label: str | None = None,
    source: str = "",
) -> dict[str, Any]:
    verdict = evaluate(
        store,
        equipment_id=norm(equipment_id) or None,
        item=norm(item) or None,
        acceptance_no=norm(acceptance_no) or None,
    )
    current = verdict["current"]
    allowed = bool(current["eligible"])
    now = business_now()

    rows = store.rows(SAMPLING_MODULE)
    next_id = max((int(r.get("id", 0) or 0) for r in rows), default=0) + 1
    attempt_no = f"SC-{now.strftime('%Y%m%d%H%M%S')}-{next_id:03d}"
    acceptance = verdict.get("acceptance") or {}
    basis = current.get("basis") or {}
    blocking = current.get("blocking") or {}
    default_round = {
        "continue_original": "原受理号继续采样",
        "new_round": "签发后新一轮采样",
    }.get(purpose, purpose)
    round_name = round_label or default_round
    eid = (verdict.get("equipment") or {}).get("equipment_id") or norm(equipment_id)

    record: dict[str, Any] = {
        "id": next_id,
        "status": "已放行" if allowed else "已拦截",
        "pending": False,
        "abnormal": not allowed,
        "尝试号": attempt_no,
        "受理号": norm(acceptance_no) or acceptance.get("受理号", ""),
        "设备编号": eid,
        "校准编号": basis.get("校准编号") or acceptance.get("校准编号", ""),
        "校准项目": verdict.get("item") or norm(item),
        "轮次": round_name,
        "采样目的": purpose,
        "操作人": norm(operator) or "设备操作员",
        "尝试时间": fmt_now(now),
        "核验结果": "放行" if allowed else "拦截",
        "资格结论": current["reason"],
        "放行依据": (
            f"{basis.get('校准编号')}（{basis.get('status')}，有效期至 {basis.get('有效期至') or '未注明'}）"
            if basis else ""
        ),
        "拦截依据": (
            f"{blocking.get('校准编号') or blocking.get('calibration_id')} 已正式签发不合格"
            f"（{blocking.get('签发时间') or blocking.get('校准日期') or '—'}）"
            if blocking else ""
        ),
        "来源": source or "设备投用联动记录 → 采样资格核验",
        "verdict_snapshot": verdict,
    }
    store.mutate_rows(SAMPLING_MODULE, lambda rs: rs.append(record))

    if allowed:
        message = (
            f"采样资格核验通过：{eid} 凭 {record['校准编号']}（{record['校准项目']}）"
            f"放行「{round_name}」，原受理号 {record['受理号'] or '—'} 与校准依据均已留痕。"
        )
    else:
        message = f"采样资格核验未通过，已拦截「{round_name}」：{current['reason']}"
    return {"ok": allowed, "message": message, "attempt": record, "verdict": verdict}


def commission_links(store, equipment_id: str | None = None) -> dict[str, Any]:
    rows = store.rows(COMMISSION_MODULE)
    if equipment_id:
        key = norm(equipment_id).casefold()
        rows = [r for r in rows if norm(r.get("设备编号")).casefold() == key]
    rows = sorted(rows, key=lambda r: int(r.get("id", 0) or 0))
    return {"items": rows, "total": len(rows)}


def verification_worklist(store) -> dict[str, Any]:
    """数据校准页接办核验清单：所有带投用联动来源的复测校准。"""
    links = {
        norm(r.get("受理号")).casefold(): r
        for r in store.rows(COMMISSION_MODULE)
    }
    items: list[dict[str, Any]] = []
    for cal in store.rows(CAL_MODULE):
        no = norm(cal.get("关联受理号"))
        is_retest = "复测" in norm(cal.get("复测类型")) or bool(no)
        if not is_retest:
            continue
        link = links.get(no.casefold()) if no else None
        owner = norm(cal.get("复检接办人")) or (norm(link.get("复检接办人")) if link else "")
        items.append({
            "calibration_id": cal.get("id"),
            "校准编号": cal_label(cal),
            "仪器编号": cal.get("仪器编号", ""),
            "校准项目": cal.get("校准项目", ""),
            "status": cal.get("status", ""),
            "正式签发": is_formal_rejection(cal),
            "复测类型": cal.get("复测类型", ""),
            "实测值": cal.get("实测值", ""),
            "偏差分析": cal.get("偏差分析", ""),
            "校准人": cal.get("校准人", ""),
            "校准日期": cal.get("校准日期", ""),
            "关联受理号": no or (link.get("受理号") if link else ""),
            "commission": link,
            "复检接办人": owner or "待接办",
            "接办状态": cal.get("接办状态") or (link.get("接办状态") if link else "未接办"),
        })
    return {"items": items, "total": len(items)}


class CalibrationLinkage:
    """供服务/路由调用的门面，保持与 CrossModule 一致的静态调用风格。"""

    business_now = staticmethod(business_now)
    fmt_now = staticmethod(fmt_now)
    parse_datetime = staticmethod(parse_datetime)
    norm = staticmethod(norm)
    cal_label = staticmethod(cal_label)
    scope_matches = staticmethod(scope_matches)
    is_formal_rejection = staticmethod(is_formal_rejection)
    calibration_usable = staticmethod(calibration_usable)
    cal_ref = staticmethod(cal_ref)
    find_equipment = staticmethod(find_equipment)
    find_commission = staticmethod(find_commission)
    scope_calibrations = staticmethod(scope_calibrations)
    best_basis = staticmethod(best_basis)
    latest_rejection = staticmethod(latest_rejection)
    station_backups = staticmethod(station_backups)
    evaluate = staticmethod(evaluate)
    register_commission = staticmethod(register_commission)
    sync_issuance_to_commission = staticmethod(sync_issuance_to_commission)
    accept_retest_verification = staticmethod(accept_retest_verification)
    record_sampling_attempt = staticmethod(record_sampling_attempt)
    commission_links = staticmethod(commission_links)
    verification_worklist = staticmethod(verification_worklist)
    LinkageError = LinkageError
