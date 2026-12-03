#!/usr/bin/env python3
"""dev_eq17 / CLK8 / CLK9 校准联动场景驱动（纯标准库，走真实 HTTP 接口）。

执行任务书规定的完整办理链路：
  1. 登记 dev_eq17、同站备用 dev_eq18（独立确认 CLK10）；
  2. 登记本班仍可用的 CLK8（走 执行校准→确认结果）与待核复测 CLK9；
  3. dev_eq17 用 CLK8 投用登记，取得原受理号 SL-...-CLK8-...（回执未到）；
  4. CLK9 接单成为已接单未签发草单；先用原受理号尝试继续采样（应放行）；
  5. 重复标记运行，证明不抹去校准/检验；
  6. 正式签发 CLK9（标记不合格），再尝试新一轮采样（应拦截）；
  7. 重开校准列表/设备详情/联动台账核对：原投用可查、秦精度接下复检、
     备用设备 CLK10 独立有效但不能替代。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("BASE", "http://127.0.0.1:8000").rstrip("/")
ACCEPTANCE = "SL-DEV_EQ17-CLK8-20261203-01"
ITEM = "pH电极示值误差"

checks: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> bool:
    checks.append((name, bool(cond), detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    return bool(cond)


def call(method: str, path: str, body=None):
    url = BASE + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"_raw": raw}


def wait_health():
    for _ in range(30):
        try:
            st, data = call("GET", "/api/health")
            if st == 200 and data.get("ok"):
                print(f"backend healthy: {data}")
                return
        except Exception:
            pass
        time.sleep(1)
    raise SystemExit("backend not reachable")


def list_module(module: str, **params):
    params.setdefault("size", 200)
    q = urllib.parse.urlencode(params)
    st, data = call("GET", f"/api/{module}?{q}")
    if st != 200:
        raise RuntimeError(f"list {module} failed: {st} {data}")
    return data["items"]


def find_row(module: str, field: str, value: str):
    key = str(value).strip().casefold()
    for row in list_module(module):
        if str(row.get(field, "")).strip().casefold() == key:
            return row
    return None


def create(module: str, values: dict):
    st, data = call("POST", f"/api/{module}", {"values": values})
    if st != 200 or not data.get("ok"):
        raise RuntimeError(f"create {module} {values.get('设备编号') or values.get('校准编号')} failed: {st} {data}")
    return data["entry"]


def action(module: str, row_id: int, act: str, values=None, operator=None, remark=None):
    body: dict = {"action": act}
    if values is not None:
        body["values"] = values
    if operator is not None:
        body["operator"] = operator
    if remark is not None:
        body["remark"] = remark
    st, data = call("POST", f"/api/{module}/{row_id}/actions", body)
    return st, data


def ensure_device(device_id: str, dtype: str, note: str, owner="贺部署"):
    row = find_row("equipment_deploy", "设备编号", device_id)
    if row is None:
        row = create("equipment_deploy", {
            "设备编号": device_id, "设备类型": dtype, "部署站点": "湾口监测站H17",
            "部署深度": "3.2m", "回收日期": "2027-12-03", "负责人": owner,
            "设备状态": "待部署", "备注说明": note,
        })
        print(f"  registered equipment {device_id} id={row['id']}")
    if row.get("status") == "待部署":
        st, data = action("equipment_deploy", row["id"], "确认部署")
        check(f"{device_id} 确认部署", data.get("ok"), data.get("message", ""))
        row = find_row("equipment_deploy", "设备编号", device_id)
    if row.get("status") == "已部署":
        st, data = action("equipment_deploy", row["id"], "标记运行")
        check(f"{device_id} 标记运行（固定联动）", data.get("ok"), data.get("message", ""))
        row = find_row("equipment_deploy", "设备编号", device_id)
    return row


def ensure_cal(cal_no: str, values: dict, *, to_confirmed=False, accept_draft=False):
    row = find_row("data_calibration", "校准编号", cal_no)
    if row is None:
        row = create("data_calibration", values)
        print(f"  registered calibration {cal_no} id={row['id']} status={row['status']}")
    if to_confirmed:
        if row.get("status") == "待校准":
            st, data = action("data_calibration", row["id"], "执行校准")
            check(f"{cal_no} 执行校准", data.get("ok"), data.get("message", ""))
            row = find_row("data_calibration", "校准编号", cal_no)
        if row.get("status") == "已校准":
            st, data = action("data_calibration", row["id"], "确认结果")
            check(f"{cal_no} 确认结果→已确认", data.get("ok"), data.get("message", ""))
            row = find_row("data_calibration", "校准编号", cal_no)
    if accept_draft and row.get("status") == "待校准":
        st, data = action("data_calibration", row["id"], "接单复测", operator="沈校准")
        check(f"{cal_no} 校准台接单（复测草单未签发）", data.get("ok"), data.get("message", ""))
        row = find_row("data_calibration", "校准编号", cal_no)
    return row


def main():
    wait_health()

    # ── 1. 设备与校准登记 ──────────────────────────────────────
    print("\n== 1. 登记 dev_eq17 与同站备用 dev_eq18 ==")
    eq17 = ensure_device(
        "dev_eq17", "水质多参数仪（pH/溶解氧）",
        "本次联动主设备：CLK8 本班有效；CLK9 同项目不合格复测",
    )
    eq18 = ensure_device(
        "dev_eq18", "水质多参数仪（同站备用）",
        "同站备用设备，持有独立确认校准 CLK10，不能代替 dev_eq17 的校准依据",
    )
    check("dev_eq17 处于运行中", eq17.get("status") == "运行中", f"status={eq17.get('status')}")
    check("dev_eq18 处于运行中", eq18.get("status") == "运行中", f"status={eq18.get('status')}")

    print("\n== 2. 登记 CLK8（本班有效）/ CLK10（备用独立确认）/ CLK9（待核复测） ==")
    clk8 = ensure_cal("CLK8", {
        "校准编号": "CLK8", "仪器编号": "dev_eq17", "校准项目": ITEM,
        "标准值": "7.00pH", "实测值": "7.02pH",
        "偏差分析": "+0.02pH，在允许限 ±0.10pH 内",
        "校准人": "秦精度", "校准日期": "2026-12-03",
        "有效期至": "2026-12-03 23:59:59", "有效班次": "2026-12-03 白班（本班）",
        "复测类型": "例行校准（本班有效）", "关联受理号": "",
        "备注说明": "dev_eq17 原校准 CLK8，本班例行有效期内；部署员已凭它实际发出投用",
    }, to_confirmed=True)
    check("CLK8 已确认且本班有效", clk8.get("status") == "已确认",
          f"status={clk8.get('status')} valid_until={clk8.get('有效期至')}")

    clk10 = ensure_cal("CLK10", {
        "校准编号": "CLK10", "仪器编号": "dev_eq18", "校准项目": ITEM,
        "标准值": "7.00pH", "实测值": "7.01pH",
        "偏差分析": "+0.01pH，在允许限 ±0.10pH 内",
        "校准人": "秦精度", "校准日期": "2026-12-03",
        "有效期至": "2026-12-03 23:59:59", "有效班次": "2026-12-03 白班",
        "复测类型": "备用设备独立校准", "关联受理号": "",
        "备注说明": "同站备用 dev_eq18 的独立已确认校准，不能代替 dev_eq17",
    }, to_confirmed=True)
    check("CLK10 为 dev_eq18 独立已确认", clk10.get("status") == "已确认" and clk10.get("仪器编号") == "dev_eq18")

    clk9 = ensure_cal("CLK9", {
        "校准编号": "CLK9", "仪器编号": "dev_eq17", "校准项目": ITEM,
        "标准值": "7.00pH", "实测值": "7.31pH",
        "偏差分析": "+0.31pH，超出允许限 ±0.10pH，复测不合格",
        "校准人": "沈校准", "校准日期": "2026-12-03",
        "有效期至": "2026-12-03 23:59:59", "有效班次": "2026-12-03 本班复测",
        "复测类型": "不合格复测草单", "关联受理号": ACCEPTANCE,
        "备注说明": "CLK9 同项目不合格复测草单；校准员沈校准提交，校准台已接单，尚未签发",
    })
    check("CLK9 已登记为待核复测（待校准）", clk9.get("status") == "待校准", f"status={clk9.get('status')}")

    # ── 3. dev_eq17 用 CLK8 发出投用 ─────────────────────────
    print("\n== 3. dev_eq17 凭 CLK8 投用登记（原受理号，回执未到） ==")
    commission = find_row("equipment_commission", "受理号", ACCEPTANCE)
    if commission is None:
        st, data = action("equipment_deploy", eq17["id"], "投用登记", values={
            "校准编号": "CLK8", "受理号": ACCEPTANCE, "部署员": "贺部署",
            "备注说明": "部署员贺部署凭本班仍在有效期内的 CLK8 实际发出投用；回执未到",
        })
        check("投用登记成功（状态+校准依据同事务落库）", data.get("ok"), data.get("message", ""))
        commission = find_row("equipment_commission", "受理号", ACCEPTANCE)
    check("投用联动记录存在且回执未到",
          commission is not None and commission.get("回执状态") == "回执未到"
          and commission.get("投用状态") == "已发出投用",
          json.dumps({k: commission.get(k) for k in ("受理号", "回执状态", "投用状态", "校准编号")} if commission else None, ensure_ascii=False))
    check("投用记录同时保存 CLK8 校准依据与来源",
          commission is not None and "CLK8" in str(commission.get("校准依据", ""))
          and "贺部署" in str(commission.get("部署员", "")) and commission.get("来源"))
    eq17 = find_row("equipment_deploy", "设备编号", "dev_eq17")
    check("设备行去规范化依据与受理号已落库",
          eq17.get("当前校准依据编号") == "CLK8" and eq17.get("当前投用受理号") == ACCEPTANCE)

    # ── 4. CLK9 接单；先用原受理号尝试继续 ─────────────────────
    print("\n== 4. CLK9 已接单未签发；凭原受理号尝试继续采样 ==")
    clk9 = find_row("data_calibration", "校准编号", "CLK9")
    if clk9.get("status") == "待校准":
        st, data = action("data_calibration", clk9["id"], "接单复测", operator="沈校准")
        check("CLK9 接单成功", data.get("ok"), data.get("message", ""))
        clk9 = find_row("data_calibration", "校准编号", "CLK9")
    check("CLK9 处于已校准草单且未正式签发",
          clk9.get("status") == "已校准" and not clk9.get("正式签发"),
          f"status={clk9.get('status')} issued={clk9.get('正式签发')} 接单={clk9.get('接单状态')}")

    st, qual = call("GET", f"/api/linkage/qualification?acceptance_no={urllib.parse.quote(ACCEPTANCE)}")
    check("签发前按原受理号核对：资格有效，依据 CLK8，无阻断",
          st == 200 and qual["current"]["eligible"] is True
          and (qual["current"]["basis"] or {}).get("校准编号") == "CLK8"
          and qual["current"]["blocking"] is None,
          qual["current"].get("reason", "") if st == 200 else str(qual))

    st, data = action("equipment_deploy", eq17["id"], "继续采样", values={
        "受理号": ACCEPTANCE, "操作人": "周巡检", "轮次": "原受理号继续采样",
    }, operator="周巡检")
    check("先用原受理号继续采样 → 放行", data.get("ok") is True, data.get("message", ""))

    # ── 5. 重复标记运行不得抹去检验 ────────────────────────────
    print("\n== 5. 重复标记运行，校验 CLK8/CLK9/联动记录不被改写 ==")
    for i in (1, 2):
        st, data = action("equipment_deploy", eq17["id"], "标记运行")
        check(f"第 {i} 次重复标记运行成功且不触发校准回写", data.get("ok"), data.get("message", ""))
    clk8_after = find_row("data_calibration", "校准编号", "CLK8")
    clk9_after = find_row("data_calibration", "校准编号", "CLK9")
    comm_after = find_row("equipment_commission", "受理号", ACCEPTANCE)
    eq17_after = find_row("equipment_deploy", "设备编号", "dev_eq17")
    check("CLK8 仍为已确认、实测/有效期未被抹去",
          clk8_after.get("status") == "已确认" and clk8_after.get("实测值") == "7.02pH")
    check("CLK9 不合格实测 7.31pH 与草单状态保留",
          clk9_after.get("实测值") == "7.31pH" and clk9_after.get("status") == "已校准")
    check("原投用联动记录仍在、回执仍未到", comm_after.get("回执状态") == "回执未到")
    check("重复运行只追加 run_events（>=3 条）", len(eq17_after.get("run_events", [])) >= 3,
          f"run_events={len(eq17_after.get('run_events', []))}")

    # 回归：种子设备 EQUI-0002 的待校准记录不得再被标记运行联动改写
    eq2 = find_row("equipment_deploy", "设备编号", "EQUI-0002")
    cal3 = next(r for r in list_module("data_calibration") if r.get("id") == 3)
    if eq2 and cal3.get("status") == "待校准":
        st, data = action("equipment_deploy", eq2["id"], "标记运行")
        cal3b = next(r for r in list_module("data_calibration") if r.get("id") == 3)
        check("回归：标记 EQUI-0002 运行不再把其待校准记录改成已校准",
              data.get("ok") and cal3b.get("status") == "待校准",
              f"cal3 status={cal3b.get('status')}")

    # ── 6. 正式签发 CLK9，再尝试新一轮采样 ─────────────────────
    print("\n== 6. 签定 CLK9（标记不合格=正式签发），尝试另一轮新采样 ==")
    clk9 = find_row("data_calibration", "校准编号", "CLK9")
    if clk9.get("status") != "不合格":
        st, data = action("data_calibration", clk9["id"], "标记不合格",
                          remark="签定 CLK9 同项目不合格复测，正式签发")
        check("CLK9 正式签发为不合格", data.get("ok"), data.get("message", ""))
    clk9_signed = find_row("data_calibration", "校准编号", "CLK9")
    check("CLK9 落库：不合格 + 正式签发 + 签发时间/人 + 不合格实测来源",
          clk9_signed.get("status") == "不合格" and clk9_signed.get("正式签发") is True
          and bool(clk9_signed.get("签发时间")) and clk9_signed.get("实测值") == "7.31pH",
          f"签发人={clk9_signed.get('签发人')} 时间={clk9_signed.get('签发时间')}")
    comm_signed = find_row("equipment_commission", "受理号", ACCEPTANCE)
    check("签发结论已写回投用联动台账（复测关联 CLK9 + 事件）",
          comm_signed.get("复测关联") == "CLK9"
          and any(e.get("type") == "不合格签发" for e in comm_signed.get("events", [])))

    st, qual = call("GET", f"/api/linkage/qualification?equipment_id=dev_eq17&item={urllib.parse.quote(ITEM)}")
    check("签发后资格判定：新一轮采样被阻断，阻断依据 CLK9",
          st == 200 and qual["current"]["eligible"] is False
          and (qual["current"]["blocking"] or {}).get("校准编号") == "CLK9",
          qual["current"].get("reason", "") if st == 200 else str(qual))
    check("设备维度资格投影仍带回最新原投用联动记录",
          qual.get("latest_commission") is not None
          and qual["latest_commission"].get("受理号") == ACCEPTANCE
          and qual["latest_commission"].get("校准编号") == "CLK8")

    st, qual_acc = call("GET", f"/api/linkage/qualification?acceptance_no={urllib.parse.quote(ACCEPTANCE)}")
    check("签发后按原受理号核对：原投用记录仍可查（不被删除/覆盖），CLK8 依据与回执保留",
          st == 200 and qual_acc.get("acceptance") is not None
          and qual_acc["acceptance"].get("受理号") == ACCEPTANCE
          and qual_acc["acceptance"].get("校准编号") == "CLK8"
          and qual_acc["acceptance"].get("回执状态") == "回执未到",
          json.dumps(qual_acc.get("acceptance"), ensure_ascii=False)[:300] if st == 200 else str(qual_acc))

    st, data = action("equipment_deploy", eq17["id"], "新开采样", values={
        "校准项目": ITEM, "操作人": "周巡检", "轮次": "CLK9签发后新一轮采样",
    }, operator="周巡检")
    check("签发后另一轮新采样 → 拦截（ok=False 且点明 CLK9）",
          data.get("ok") is False and "CLK9" in data.get("message", ""), data.get("message", ""))

    # 联动接口同样闸门（独立 HTTP 路径）
    st, data = call("POST", "/api/linkage/sampling-attempt", {
        "equipment_id": "dev_eq17", "item": ITEM, "purpose": "new_round",
        "operator": "周巡检", "round_label": "联动接口新一轮尝试",
    })
    check("联动采样接口同样拦截并留痕", st == 200 and data.get("ok") is False
          and data.get("entry", {}).get("status") == "已拦截")

    # ── 7. 重开列表/详情/台账，接办复检，核对备用设备 ───────────
    print("\n== 7. 重新打开校准列表与设备详情，接办核验并核对备用设备 ==")
    cals = list_module("data_calibration")
    clk9_list = next(r for r in cals if r.get("校准编号") == "CLK9")
    clk8_list = next(r for r in cals if r.get("校准编号") == "CLK8")
    check("校准列表同时显示 CLK8(已确认) 与 CLK9(不合格已签发)",
          clk8_list.get("status") == "已确认" and clk9_list.get("status") == "不合格")
    check("校准列表联动标签指向原受理号与接办状态",
          clk9_list.get("_link_acceptance") == ACCEPTANCE
          and clk9_list.get("_link_issue_state") == "正式不合格已签发",
          f"accept={clk9_list.get('_link_acceptance')} issue={clk9_list.get('_link_issue_state')} owner={clk9_list.get('_link_recheck_owner')}")

    if not clk9_list.get("复检接办人"):
        st, data = action("data_calibration", clk9_list["id"], "接办核验",
                          operator="秦精度", values={"接办人": "秦精度"})
        check("数据校准页按投用联动记录接办核验", data.get("ok"), data.get("message", ""))
    else:
        check("接办核验已完成（幂等复用）", clk9_list.get("复检接办人") == "秦精度",
              f"owner={clk9_list.get('复检接办人')}")

    clk9_final = next(r for r in list_module("data_calibration") if r.get("校准编号") == "CLK9")
    comm_final = find_row("equipment_commission", "受理号", ACCEPTANCE)
    check("CLK9 复检接办人为秦精度并落库",
          clk9_final.get("复检接办人") == "秦精度" and clk9_final.get("接办状态") == "已接办核验")
    check("投用联动台账同步记录谁接下复检（秦精度）",
          comm_final.get("复检接办人") == "秦精度" and comm_final.get("接办状态") == "已接办"
          and any(e.get("type") == "复检接办" for e in comm_final.get("events", [])))

    eq_list = list_module("equipment_deploy")
    eq17_list = next(r for r in eq_list if r.get("设备编号") == "dev_eq17")
    check("设备工作台行资格口径与详情一致：当前停新采样、阻断 CLK9、原受理号保留",
          eq17_list.get("_qualification_eligible") is False
          and eq17_list.get("_qualification_blocking") == "CLK9"
          and eq17_list.get("_link_原受理号") == ACCEPTANCE
          and eq17_list.get("_link_复检接办") == "秦精度",
          f"elig={eq17_list.get('_qualification_eligible')} block={eq17_list.get('_qualification_blocking')}")

    st, detail = call("GET", f"/api/equipment_deploy/{eq17['id']}")
    check("设备详情页 200 且含统一资格投影/联动记录/备用设备",
          st == 200 and detail.get("qualification", {}).get("current", {}).get("blocking", {}).get("校准编号") == "CLK9"
          and len(detail.get("commission_links", [])) == 1
          and len(detail.get("station_backups", [])) == 1)
    backup = (detail.get("station_backups") or [{}])[0]
    check("同站备用 dev_eq18/CLK10 独立确认且自身可用，但 can_substitute=False",
          backup.get("equipment_id") == "dev_eq18"
          and (backup.get("independent_calibration") or {}).get("校准编号") == "CLK10"
          and backup.get("qualification_eligible") is True
          and backup.get("can_substitute") is False)

    st, qual18 = call("GET", "/api/linkage/qualification?equipment_id=dev_eq18&item=" + urllib.parse.quote(ITEM))
    check("备用设备自身资格仍有效（CLK10），不受 dev_eq17 的 CLK9 影响",
          st == 200 and qual18["current"]["eligible"] is True
          and (qual18["current"]["basis"] or {}).get("校准编号") == "CLK10"
          and qual18["current"]["blocking"] is None)

    attempts = list_module("sampling_attempt")
    released = [a for a in attempts if a.get("核验结果") == "放行"]
    blocked = [a for a in attempts if a.get("核验结果") == "拦截"]
    check("采样尝试留痕：至少 1 次凭原受理号/CLK8 放行",
          any(a.get("受理号") == ACCEPTANCE and a.get("校准编号") == "CLK8" for a in released),
          f"released={[(a.get('尝试号'), a.get('校准编号')) for a in released]}")
    check("采样尝试留痕：签发后新一轮被拦截且依据 CLK9",
          any(a.get("设备编号") == "dev_eq17" and "CLK9" in str(a.get("拦截依据", "")) for a in blocked),
          f"blocked={[(a.get('尝试号'), a.get('拦截依据')) for a in blocked]}")

    worklist = call("GET", "/api/linkage/verification-worklist")[1]
    wl9 = next((w for w in worklist["items"] if w.get("校准编号") == "CLK9"), None)
    check("校准页接办清单包含 CLK9 且显示秦精度已接办",
          wl9 is not None and wl9.get("复检接办人") == "秦精度" and wl9.get("正式签发") is True)

    # ── 汇总 ────────────────────────────────────────────────────
    print("\n" + "=" * 64)
    failed = [name for name, ok, _ in checks if not ok]
    print(f"TOTAL {len(checks)}  PASS {len(checks) - len(failed)}  FAIL {len(failed)}")
    if failed:
        print("FAILED:")
        for name, ok, detail in checks:
            if not ok:
                print("  -", name, "|", detail)
        sys.exit(1)
    print("ALL SCENARIO CHECKS PASSED")


if __name__ == "__main__":
    main()
