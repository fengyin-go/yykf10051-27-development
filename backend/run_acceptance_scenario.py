#!/usr/bin/env python3
"""桥面分幅放行——验收剧本的可执行走查（不依赖 pytest / 网络）。

用法：
    cd backend
    .venv/bin/python run_acceptance_scenario.py

脚本使用独立临时数据库，按任务描述的顺序逐步办理并断言关键业务红线，
可作为人工/验收方的端到端走查记录。正式断言见 tests/test_bridge_release.py。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

# 必须在导入 app.store 之前指定独立数据库，避免污染开发库
_DB = Path(tempfile.gettempdir()) / "wb-bridge-acceptance-scenario.sqlite3"
if _DB.exists():
    _DB.unlink()
os.environ["WORKBENCH_DB"] = str(_DB)

from app.store import store  # noqa: E402
from app.services.bridge_release import release_service as R  # noqa: E402

store.reset_path(_DB)

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


# 1) 登记检测结论：西区通过、中区通过、东侧伸缩缝不通过；东幅仍限行 ----------
r_west = R.register_finding(
    {"section": "西桥面", "scope": "西桥面铺装、西幅伸缩缝（隔挡后复查）", "conclusion": "通过", "inspector": "检测员甲"}
)
r_mid = R.register_finding(
    {"section": "中间引导区", "scope": "中间引导区新设隔挡段复查", "conclusion": "通过", "inspector": "检测员甲"}
)
r_east = R.register_finding(
    {"section": "东幅", "scope": "东半幅伸缩缝", "conclusion": "不通过", "inspector": "检测员乙", "remark": "未检完"}
)
check("三条检测结论登记成功", r_west["ok"] and r_mid["ok"] and r_east["ok"])

acc = R.acceptance_overview()
states = {s["section_code"]: s for s in acc["sections"]}
check("东幅结论不通过且仍限行/禁止入口",
      states["EAST"]["traffic_status"] == "限行" and states["EAST"]["entry_permission"] == "禁止进入",
      json.dumps(states["EAST"], ensure_ascii=False))
check("西、中区复查合格但尚未放行",
      states["WEST"]["eligible"] and states["MID"]["eligible"]
      and states["WEST"]["entry_permission"] == "禁止进入"
      and states["MID"]["entry_permission"] == "禁止进入")

# 2) 重复登记同一份西幅移交申请，只生成一笔候选 --------------------------------
app_no = "HY-WEST-20261205-01"
a1 = R.register_application(
    {"application_no": app_no, "section": "西桥面", "window_id": "WIN-20261205-NIGHT", "applicant": "检测班长"}
)
a2 = R.register_application(
    {"application_no": app_no, "section": "西桥面", "window_id": "WIN-20261205-NIGHT", "applicant": "检测班长"}
)
west_orders = [o for o in store.rows("handover") if o["section_code"] == "WEST"]
check("首次登记生成候选", a1["ok"] and a1["created"] and a1["order"]["status"] == "候选", a1.get("message", ""))
check("重复登记幂等返回同一候选",
      a2["ok"] and a2["replayed"] and not a2["created"] and a2["order"]["id"] == a1["order"]["id"])
check("西幅候选始终只有一笔", len(west_orders) == 1, f"实际 {len(west_orders)} 笔")

# 3) 对可通范围提交一次局部移交：当日唯一引导资源只够一个分段 ---------------
p = R.submit_partial_handover({
    "submission_no": "PARTIAL-20261205-01",
    "window_id": "WIN-20261205-NIGHT",
    "sections": ["西桥面", "中间引导区"],
    "actor": "值班长",
})
check("局部移交受理成功", p["ok"], p.get("message", ""))
check("本窗口只有一个分段取得引导资源",
      len(p["allocated"]) == 1 and p["window"]["used_slots"] == 1 and p["window"]["free_slots"] == 0,
      p.get("message", ""))
check("西桥面凭更早候选先得资源进入待签收",
      len(p["allocated"]) == 1 and p["allocated"][0]["section_code"] == "WEST"
      and p["allocated"][0]["status"] == "待签收")
check("中间引导区转到下一窗口",
      len(p["deferred"]) == 1 and p["deferred"][0]["section_code"] == "MID"
      and p["deferred"][0]["status"] == "转下轮"
      and p["deferred"][0]["next_window_id"] == "WIN-20261206-NIGHT")

p_replay = R.submit_partial_handover({
    "submission_no": "PARTIAL-20261205-01",
    "window_id": "WIN-20261205-NIGHT",
    "sections": ["西桥面", "中间引导区"],
})
check("同一批次重投返回原分配且不重复占资源",
      p_replay["replayed"]
      and [o["id"] for o in p_replay["allocated"]] == [p["allocated"][0]["id"]]
      and p_replay["window"]["used_slots"] == 1)
check("移交单总数仍为两笔（西+中）", len(store.rows("handover")) == 2,
      f"实际 {len(store.rows('handover'))}")

# 4) 签字人按分幅移交单核对并签收西幅；红线核验 ------------------------------
west_id = p["allocated"][0]["id"]
s = R.sign_order(west_id, {"signer": "李验收", "signer_role": "完工验收签字人"})
check("西幅签收成为有效移交单", s["ok"] and s["order"]["status"] == "已移交" and s["signature"]["signer"] == "李验收",
      s.get("message", ""))
check("西幅放行范围只含西幅实际通过范围",
      s["order"]["released_scopes"] == ["西桥面铺装、西幅伸缩缝（隔挡后复查）"])

s2 = R.sign_order(west_id, {"signer": "李验收"})
check("同一张西幅移交单重复签收不产生第二张有效单/第二份签字",
      s2["ok"] and s2["replayed"] and len(R.list_signatures()) == 1
      and len([o for o in store.rows("handover") if o["status"] == "已移交"]) == 1)

east_app = R.register_application({"application_no": "HY-EAST-01", "section": "东幅",
                                   "window_id": "WIN-20261205-NIGHT"})
check("东幅伸缩缝不通过时不能登记移交（西幅签字不能带动东侧）", not east_app["ok"], east_app.get("message", ""))

west_again = R.register_application({"application_no": "HY-WEST-NEW-02", "section": "西桥面",
                                    "window_id": "WIN-20261205-NIGHT"})
check("已交西幅换新申请号也不得重发移交单", not west_again["ok"], west_again.get("message", ""))

acc = R.acceptance_overview()
check("验收视图可查哪段先得有效移交（西桥面）",
      acc["summary"]["first_effective_order"]["section_code"] == "WEST")
check("验收视图可查哪处转到下轮（中间引导区）",
      [d["section_code"] for d in acc["summary"]["deferred_sections"]] == ["MID"])
states = {s["section_code"]: s for s in acc["sections"]}
check("西幅已放行且入口允许", states["WEST"]["entry_permission"] == "允许进入")
check("东幅限制仍在、入口禁止", states["EAST"]["traffic_status"] == "限行"
      and states["EAST"]["entry_permission"] == "禁止进入")
check("完工验收交接清单已同步西幅条目",
      len(acc["checklist"]) == 1 and acc["checklist"][0]["section_code"] == "WEST"
      and acc["checklist"][0]["status"] == "已确认")

# 5) 下一窗口办理余下合格区（中区），验收核对入口权限 -------------------------
pw = R.process_window({"window_id": "WIN-20261206-NIGHT", "actor": "验收值班长"})
check("下一窗口领取递延的中间引导区",
      pw["ok"] and [o["section_code"] for o in pw["allocated"]] == ["MID"], pw.get("message", ""))
mid_id = pw["allocated"][0]["id"]
sm = R.sign_order(mid_id, {"signer": "王验收"})
check("中区签收成功", sm["ok"] and sm["order"]["status"] == "已移交", sm.get("message", ""))

acc = R.acceptance_overview()
states = {s["section_code"]: s for s in acc["sections"]}
perm = {code: st["entry_permission"] for code, st in states.items()}
check("最终入口权限：西/中允许、东禁止",
      perm == {"WEST": "允许进入", "MID": "允许进入", "EAST": "禁止进入"}, json.dumps(perm, ensure_ascii=False))
check("有效移交单共两张且按签收先后西先中后",
      [o["section_code"] for o in acc["effective_handovers"]] == ["WEST", "MID"])
check("交接清单共两条且均同步", len(acc["checklist"]) == 2)

check("已交区（西/中）再次申请均被拒绝",
      not R.register_application({"application_no": "HY-WEST-X", "section": "西桥面",
                                   "window_id": "WIN-20261206-NIGHT"})["ok"]
      and not R.register_application({"application_no": "HY-MID-X", "section": "中间引导区",
                                        "window_id": "WIN-20261206-NIGHT"})["ok"])

trace_west = R.trace(section_code="西桥面")
check("旧签字可按幅面单独回查（西幅仅 1 份）", len(trace_west["signatures"]) == 1
      and trace_west["signatures"][0]["signer"] == "李验收")
check("实际放行范围可按幅面单独回查", len(trace_west["release_scopes"]) == 1
      and trace_west["release_scopes"][0]["scope"].startswith("西桥面"))
check("全部签字记录 2 份、放行范围记录 2 条",
      len(R.list_signatures()) == 2 and len(R.list_release_scopes()) == 2)
trace_mid = R.trace(order_id=mid_id)
check("可按移交单回查中区签字与范围",
      len(trace_mid["signatures"]) == 1 and trace_mid["signatures"][0]["signer"] == "王验收"
      and len(trace_mid["release_scopes"]) == 1)

print("\n" + ("=" * 60))
if failures:
    print(f"验收剧本存在 {len(failures)} 个失败断言：{failures}")
    raise SystemExit(1)
print("桥面分幅放行验收剧本全部断言通过 ✅")
