#!/usr/bin/env python3
"""只读终态核对：模拟任务最后「重新打开校准列表和设备详情页继续办理」的核对项。"""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request

BACK = "http://127.0.0.1:8000"
FRONT = "http://127.0.0.1:5173"
ACC = "SL-DEV_EQ17-CLK8-20261203-01"
ITEM = "pH电极示值误差"

fails = []


def get(base, path):
    with urllib.request.urlopen(f"{base}{path}", timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def check(name, cond, detail=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not cond:
        fails.append(name)


def items(path, base=BACK):
    return get(base, path).get("items", [])


# 0. 服务与路由顺序修复
check("后端健康", get(BACK, "/api/health")["ok"] is True)
check("专用路由优先于通用 int 路由（analysis/dashboard 200）",
      get(BACK, "/api/analysis/dashboard")["system"].startswith("海洋"))
proxy_links = get(FRONT, "/api/linkage/commission-links")
check("前端 5173 代理 /api 联动台账可用", proxy_links["total"] == 1)

# 1. 校准列表重新打开
cals = items("/api/data_calibration?size=200")
clk8 = next((c for c in cals if c.get("校准编号") == "CLK8"), None)
clk9 = next((c for c in cals if c.get("校准编号") == "CLK9"), None)
clk10 = next((c for c in cals if c.get("校准编号") == "CLK10"), None)
check("校准列表含本班仍可用 CLK8（已确认）", clk8 and clk8["status"] == "已确认" and clk8["有效期至"].startswith("2026-12-03"))
check("校准列表含 CLK9 正式不合格签发，实测来源 7.31pH",
      clk9 and clk9["status"] == "不合格" and clk9.get("正式签发") is True and clk9["实测值"] == "7.31pH")
check("CLK9 复检接办人=秦精度", clk9 and clk9.get("复检接办人") == "秦精度" and clk9.get("接办状态") == "已接办核验")
check("备用 dev_eq18 有独立确认 CLK10", clk10 and clk10["status"] == "已确认" and clk10["仪器编号"] == "dev_eq18")
check("校准列表联动标签：CLK9→原受理号/已签发/秦精度",
      clk9 and clk9.get("_link_acceptance") == ACC and clk9.get("_link_issue_state") == "正式不合格已签发"
      and clk9.get("_link_recheck_owner") == "秦精度")

# 2. 设备工作台列表口径
eqs = items("/api/equipment_deploy?size=200")
eq17 = next(e for e in eqs if e["设备编号"] == "dev_eq17")
eq18 = next(e for e in eqs if e["设备编号"] == "dev_eq18")
check("工作台 dev_eq17 状态运行中", eq17["status"] == "运行中")
check("工作台资格口径：当前禁止新开采样、阻断 CLK9",
      eq17["_qualification_eligible"] is False and eq17["_qualification_blocking"] == "CLK9"
      and eq17["_link_投用资格"] == "禁止新开采样")
check("工作台行保留原受理号与复检接办人",
      eq17["_link_原受理号"] == ACC and eq17["_link_复检接办"] == "秦精度"
      and eq17.get("当前校准依据编号") == "CLK8")
check("重复标记运行事件留痕 3 次且未改校准", len(eq17.get("run_events", [])) == 3)
check("工作台 dev_eq18 自身资格有效（CLK10）",
      eq18["_qualification_eligible"] is True and eq18["_qualification_basis"] == "CLK10")

# 3. 设备详情页
detail = get(BACK, f"/api/equipment_deploy/{eq17['id']}")
cur = detail["qualification"]["current"]
check("设备详情资格与列表同口径（阻断 CLK9）",
      cur["eligible"] is False and cur["blocking"]["校准编号"] == "CLK9"
      and cur["basis"]["校准编号"] == "CLK8")
check("设备详情含 1 条投用联动记录且字段完整",
      len(detail.get("commission_links", [])) == 1
      and detail["commission_links"][0]["受理号"] == ACC
      and detail["commission_links"][0]["校准依据"].startswith("CLK8"))
baks = detail.get("station_backups", [])
check("设备详情列出同站备用 dev_eq18/CLK10 且 can_substitute=False",
      len(baks) == 1 and baks[0]["equipment_id"] == "dev_eq18"
      and baks[0]["independent_calibration"]["校准编号"] == "CLK10"
      and baks[0]["qualification_eligible"] is True and baks[0]["can_substitute"] is False)

# 4. 原投用回执仍可查（按受理号）
qa = get(BACK, f"/api/linkage/qualification?acceptance_no={ACC}")
acc = qa["acceptance"]
check("原投用记录按受理号可查：回执未到、状态已发出投用、CLK8 依据、来源保留",
      acc is not None and acc["回执状态"] == "回执未到" and acc["投用状态"] == "已发出投用"
      and acc["校准编号"] == "CLK8" and bool(acc.get("来源")) and acc["部署员"] == "贺部署")
check("原投用台账事件链完整：投用发出→不合格签发→复检接办",
      [e["type"] for e in acc["events"]] == ["投用发出", "不合格签发", "复检接办"])
check("签发后按原受理号的当前闸门仍阻断新采样", qa["current"]["eligible"] is False)

# 5. 备用设备资格独立
q18 = get(BACK, f"/api/linkage/qualification?equipment_id=dev_eq18&item={urllib.parse.quote(ITEM)}")
check("dev_eq18 资格有效且依据 CLK10、无阻断、不被 CLK9 影响",
      q18["current"]["eligible"] is True and q18["current"]["basis"]["校准编号"] == "CLK10"
      and q18["current"]["blocking"] is None)

# 6. 接办清单
wl = get(BACK, "/api/linkage/verification-worklist")["items"]
w9 = next(w for w in wl if w["校准编号"] == "CLK9")
check("数据校准页接办清单：CLK9 已签发并由秦精度接办",
      w9["正式签发"] is True and w9["复检接办人"] == "秦精度" and w9["关联受理号"] == ACC)

# 7. 采样尝试留痕
attempts = items("/api/sampling_attempt?size=200")
rel = [a for a in attempts if a["核验结果"] == "放行"]
blk = [a for a in attempts if a["核验结果"] == "拦截"]
check("留痕：原受理号+CLK8 的继续尝试已放行",
      any(a["受理号"] == ACC and a["校准编号"] == "CLK8" and a["设备编号"] == "dev_eq17" for a in rel))
check("留痕：签发后新一轮尝试被拦截且记录 CLK9 依据",
      any(a["设备编号"] == "dev_eq17" and "CLK9" in a.get("拦截依据", "") for a in blk))

# 8. 回归：种子待校准记录未被标记运行联动改写
cal3 = next(c for c in cals if c.get("id") == 3)
check("回归保护：EQUI-0002 的 ADCP 待校准记录仍为待校准", cal3["status"] == "待校准")

print("\n" + "=" * 60)
if fails:
    print(f"VERIFY FAILED: {len(fails)} -> {fails}")
    sys.exit(1)
print("READ-ONLY FINAL VERIFICATION PASSED")
