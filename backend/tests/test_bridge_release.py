"""桥面分幅放行（分幅移交）验收剧本测试。

覆盖任务描述的完整链路与红线：
- 西区/中区复查通过、东侧伸缩缝不通过，东幅保持限行；
- 同一份西幅移交申请重复登记只生成一笔候选；
- 一次局部移交覆盖两处可通范围，夜间窗口唯一引导资源只给一个分段，
  另一个转到下轮；批次重投不重复分配；
- 按分幅移交单实际签收才成为有效移交单，签收范围仅限该幅实际通过范围；
  西幅签字不能解除东幅限制；同单重复签收不产生第二张有效单；
- 完工验收可查「哪段先得有效移交 / 哪处转下轮」，并同步交接清单；
- 下一窗口办理余下合格区，验收核对入口权限；已交区不得重发移交单；
  旧签字与实际放行范围可分别回查。
"""
from __future__ import annotations

import json

import pytest

from app.store import store
from app.services import SERVICES
from app.services.bridge_release import (
    STATUS_HANDED,
    STATUS_READY,
    STATUS_DEFERRED,
    release_service,
)


@pytest.fixture
def isolated_store(tmp_path):
    """每个测试使用独立 sqlite 文件，结束后恢复默认仓库路径。"""
    original_path = store.path
    db_path = tmp_path / "bridge-release-test.sqlite3"
    store.reset_path(db_path)
    yield store
    store.reset_path(original_path)


WEST_APP_NO = "HY-WEST-20261205-01"
WINDOW_1 = "WIN-20261205-NIGHT"
WINDOW_2 = "WIN-20261206-NIGHT"


def run_full_script(api) -> dict:
    """按验收剧本走完全程；api 为 BridgeReleaseService 或 HTTP 包装器。"""
    # 1) 检测结论登记
    assert api.register_finding(
        {"section": "西桥面", "scope": "西桥面铺装、西幅伸缩缝（隔挡后复查）", "conclusion": "通过"}
    )["ok"]
    assert api.register_finding(
        {"section": "中间引导区", "scope": "中间引导区新设隔挡段复查", "conclusion": "通过"}
    )["ok"]
    east = api.register_finding(
        {"section": "东幅", "scope": "东半幅伸缩缝", "conclusion": "不通过", "remark": "未检完"}
    )
    assert east["ok"]

    overview = api.acceptance_overview()
    states = {s["section_code"]: s for s in overview["sections"]}
    assert states["EAST"]["traffic_status"] == "限行"
    assert states["EAST"]["entry_permission"] == "禁止进入"
    assert states["WEST"]["eligible"] and states["MID"]["eligible"]

    # 2) 同一份西幅移交申请重复登记 → 一笔候选
    first = api.register_application(
        {"application_no": WEST_APP_NO, "section": "西桥面", "window_id": WINDOW_1, "applicant": "检测班长"}
    )
    second = api.register_application(
        {"application_no": WEST_APP_NO, "section": "西桥面", "window_id": WINDOW_1, "applicant": "检测班长"}
    )
    assert first["ok"] and first["created"]
    assert second["ok"] and second["replayed"] and not second["created"]
    assert first["order"]["id"] == second["order"]["id"]
    west_rows = [o for o in store.rows("handover") if o["section_code"] == "WEST"]
    assert len(west_rows) == 1

    # 3) 一次局部移交：唯一引导资源只分配一个分段
    partial = api.submit_partial_handover({
        "submission_no": "PARTIAL-20261205-01",
        "window_id": WINDOW_1,
        "sections": ["西桥面", "中间引导区"],
        "actor": "值班长",
    })
    assert partial["ok"]
    assert len(partial["allocated"]) == 1
    assert partial["allocated"][0]["section_code"] == "WEST"
    assert partial["allocated"][0]["status"] == STATUS_READY
    assert len(partial["deferred"]) == 1
    assert partial["deferred"][0]["section_code"] == "MID"
    assert partial["deferred"][0]["status"] == STATUS_DEFERRED
    assert partial["deferred"][0]["next_window_id"] == WINDOW_2
    assert partial["window"]["used_slots"] == 1

    replay = api.submit_partial_handover({
        "submission_no": "PARTIAL-20261205-01",
        "window_id": WINDOW_1,
        "sections": ["西桥面", "中间引导区"],
    })
    assert replay["replayed"]
    assert [o["id"] for o in replay["allocated"]] == [partial["allocated"][0]["id"]]
    assert len(store.rows("handover")) == 2

    west_id = partial["allocated"][0]["id"]
    mid_deferred_id = partial["deferred"][0]["id"]

    # 4) 签字签收西幅；重复签收幂等；东幅不能搭车
    signed = api.sign_order(west_id, {"signer": "李验收"})
    assert signed["ok"] and signed["order"]["status"] == STATUS_HANDED
    assert signed["order"]["released_scopes"] == ["西桥面铺装、西幅伸缩缝（隔挡后复查）"]
    resign = api.sign_order(west_id, {"signer": "李验收"})
    assert resign["ok"] and resign["replayed"]

    assert not api.register_application(
        {"application_no": "HY-EAST-01", "section": "东幅", "window_id": WINDOW_1}
    )["ok"]
    assert not api.register_application(
        {"application_no": "HY-WEST-NEW", "section": "西桥面", "window_id": WINDOW_1}
    )["ok"]

    overview = api.acceptance_overview()
    assert overview["summary"]["first_effective_order"]["section_code"] == "WEST"
    assert [d["section_code"] for d in overview["summary"]["deferred_sections"]] == ["MID"]
    states = {s["section_code"]: s for s in overview["sections"]}
    assert states["WEST"]["entry_permission"] == "允许进入"
    assert states["EAST"]["entry_permission"] == "禁止进入"
    assert len(overview["checklist"]) == 1
    assert overview["checklist"][0]["section_code"] == "WEST"

    # 5) 下一窗口办理余下合格区（中区）并签收
    nxt = api.process_window({"window_id": WINDOW_2, "actor": "验收值班长"})
    assert nxt["ok"] and [o["section_code"] for o in nxt["allocated"]] == ["MID"]
    mid_id = nxt["allocated"][0]["id"]
    assert mid_id == mid_deferred_id  # 沿用同一张递延移交单，不另建
    mid_signed = api.sign_order(mid_id, {"signer": "王验收"})
    assert mid_signed["ok"] and mid_signed["order"]["status"] == STATUS_HANDED

    overview = api.acceptance_overview()
    perms = {s["section_code"]: s["entry_permission"] for s in overview["sections"]}
    assert perms == {"WEST": "允许进入", "MID": "允许进入", "EAST": "禁止进入"}
    assert [o["section_code"] for o in overview["effective_handovers"]] == ["WEST", "MID"]
    assert len(overview["checklist"]) == 2

    # 已交区不得重发
    assert not api.register_application(
        {"application_no": "HY-WEST-X", "section": "西桥面", "window_id": WINDOW_2}
    )["ok"]
    assert not api.register_application(
        {"application_no": "HY-MID-X", "section": "中间引导区", "window_id": WINDOW_2}
    )["ok"]

    return {"west_id": west_id, "mid_id": mid_id}


class TestBridgeReleaseScenario:
    def test_full_acceptance_script_via_service(self, isolated_store):
        ids = run_full_script(release_service)

        # 签字与放行范围独立回查
        west_trace = release_service.trace(section_code="西桥面")
        assert len(west_trace["signatures"]) == 1
        assert west_trace["signatures"][0]["signer"] == "李验收"
        assert len(west_trace["release_scopes"]) == 1
        assert west_trace["release_scopes"][0]["scope"].startswith("西桥面")

        mid_trace = release_service.trace(order_id=ids["mid_id"])
        assert len(mid_trace["signatures"]) == 1
        assert mid_trace["signatures"][0]["signer"] == "王验收"
        assert len(mid_trace["release_scopes"]) == 1

        assert len(release_service.list_signatures()) == 2
        assert len(release_service.list_release_scopes()) == 2
        # 每张有效单对应唯一签字号；中区沿用第一窗口生成的递延单编号（不另发新单）
        sig_nos = {s["signature_no"] for s in release_service.list_signatures()}
        assert sig_nos == {"SIGN-HF-20261205-WEST-001", "SIGN-HF-20261205-MID-002"}

    def test_bridge_service_delegates_same_workflow(self, isolated_store):
        bridge = SERVICES["bridge"]
        assert bridge.release is release_service
        ids = run_full_script(bridge)
        # 别名方法可用
        assert bridge.trace_handover(section_code="东幅")["signatures"] == []
        overview = bridge.acceptance_overview()
        assert overview["summary"]["effective_handover_count"] == 2
        assert ids["west_id"] > 0

    def test_cross_section_signature_cannot_release_east(self, isolated_store):
        """核心红线：西幅已签，东幅伸缩缝不通过时东幅仍限行，且无法为东幅签单。"""
        release_service.register_finding(
            {"section": "西桥面", "scope": "西桥面全范围", "conclusion": "通过"}
        )
        release_service.register_finding(
            {"section": "东幅", "scope": "东半幅伸缩缝", "conclusion": "不通过"}
        )
        app = release_service.register_application(
            {"application_no": "A-W", "section": "西桥面", "window_id": WINDOW_1}
        )
        # 直接把西幅单推进到待签收（模拟资源分配），再签收
        partial = release_service.submit_partial_handover({
            "submission_no": "P1", "window_id": WINDOW_1, "sections": ["西桥面"]
        })
        west_id = partial["allocated"][0]["id"]
        signed = release_service.sign_order(west_id, {"signer": "张签字"})
        assert signed["ok"]

        east = release_service.sections_view()
        east_state = next(s for s in east if s["section_code"] == "EAST")
        west_state = next(s for s in east if s["section_code"] == "WEST")
        assert west_state["entry_permission"] == "允许进入"
        assert east_state["entry_permission"] == "禁止进入"
        assert "东半幅伸缩缝" in east_state["reason"]

        # 即使伪造一个东幅待签收单（绕过登记），签收也必须被范围核验拦截
        with store.edit_many(["handover"]):
            orders = store.rows("handover")
            orders.append({
                "id": 999, "order_no": "HF-FAKE-EAST", "status": STATUS_READY,
                "section_code": "EAST", "section_name": "东幅",
                "candidate_seq": 99, "released_scopes": [], "events": [], "rounds": [],
            })
        blocked = release_service.sign_order(999, {"signer": "坏人"})
        assert not blocked["ok"]
        assert "东半幅伸缩缝" in blocked["message"]
        # 拦截后没有产生任何东幅签字 / 放行记录
        assert release_service.list_signatures(section_code="EAST") == []
        assert release_service.list_release_scopes(section_code="EAST") == []

    def test_window_capacity_is_one_and_deferred_can_be_reprocessed(self, isolated_store):
        release_service.register_finding({"section": "西桥面", "conclusion": "通过"})
        release_service.register_finding({"section": "中间引导区", "conclusion": "通过"})
        p1 = release_service.submit_partial_handover({
            "submission_no": "P1", "window_id": WINDOW_1, "sections": ["西桥面", "中间引导区"]
        })
        assert len(p1["allocated"]) == 1
        # 窗口资源已用尽：再次提交其他合格范围也只能递延
        p2 = release_service.submit_partial_handover({
            "submission_no": "P2", "window_id": WINDOW_1, "sections": ["中间引导区"]
        })
        # MID 已有在途递延单，复用；容量为 0 → 仍为转下轮
        assert p2["allocated"] == []
        assert p2["deferred"][0]["section_code"] == "MID"
        # 新批次再次带上已取得资源、待签收的西幅：不得重复分配或打回状态
        p3 = release_service.submit_partial_handover({
            "submission_no": "P3", "window_id": WINDOW_1, "sections": ["西桥面"]
        })
        assert p3["allocated"] == [] and p3["deferred"] == []
        assert [o["section_code"] for o in p3.get("already_allocated", [])] == ["WEST"]
        west_order = release_service.get_order(p1["allocated"][0]["id"])
        assert west_order["status"] == STATUS_READY and west_order["guidance_allocated"] is True
        # 下一窗口处理
        nxt = release_service.process_window({"window_id": WINDOW_2})
        assert len(nxt["allocated"]) == 1 and nxt["allocated"][0]["section_code"] == "MID"
        # 重复处理空队列是幂等 no-op
        again = release_service.process_window({"window_id": WINDOW_2})
        assert again["ok"] and again["allocated"] == []


class TestHandoverHttpApi:
    """通过 FastAPI 路由走同一剧本（需要 httpx，未安装时跳过）。"""

    @pytest.fixture
    def client(self, isolated_store):
        pytest.importorskip("httpx")
        from fastapi.testclient import TestClient
        from app.main import app
        with TestClient(app) as client:
            yield client

    def _post(self, client, path, body):
        resp = client.post(path, json=body)
        assert resp.status_code == 200, resp.text
        return resp.json()

    def test_http_scenario_and_generic_handover_routes(self, client):
        # 结论登记
        for section, scope, conclusion in [
            ("西桥面", "西桥面范围", "通过"),
            ("中间引导区", "中区范围", "通过"),
            ("东幅", "东半幅伸缩缝", "不通过"),
        ]:
            r = self._post(client, "/api/bridge-release/findings",
                           {"section": section, "scope": scope, "conclusion": conclusion})
            assert r["ok"]

        # 别名路由：通用 POST /api/handover 兼容 {values}
        r = self._post(client, "/api/handover", {
            "values": {"application_no": WEST_APP_NO, "section": "西桥面", "window_id": WINDOW_1},
            "remark": "HTTP登记",
        })
        assert r["ok"] and r["entry"]["order_no"] == "HF-20261205-WEST-001"
        r = self._post(client, "/api/handover/applications",
                       {"application_no": WEST_APP_NO, "section": "西桥面", "window_id": WINDOW_1})
        assert r["replayed"]

        p = self._post(client, "/api/bridge-release/partial-handover", {
            "submission_no": "P-HTTP-1", "window_id": WINDOW_1,
            "sections": ["西桥面", "中间引导区"],
        })
        assert len(p["allocated"]) == 1 and p["allocated"][0]["section_code"] == "WEST"
        west_id = p["allocated"][0]["id"]
        mid_id = p["deferred"][0]["id"]

        # 通用资源动作路由：POST /api/handover/{id}/actions，remark 作为签字人
        resp = client.post(f"/api/handover/{west_id}/actions",
                          json={"action": "签收移交", "remark": "HTTP签字人"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] and body["entry"]["status"] == STATUS_HANDED
        # 重复动作幂等
        resp = client.post(f"/api/handover/{west_id}/actions",
                           json={"action": "签收移交", "remark": "HTTP签字人"})
        assert resp.json()["ok"]

        # 验收视图与路由优先级（/api/handover/overview 不能被动态路由吞掉）
        ov = client.get("/api/handover/overview")
        assert ov.status_code == 200
        assert ov.json()["summary"]["first_effective_order"]["section_code"] == "WEST"
        state = client.get("/api/bridge-release/state").json()
        assert state["ok"] and len(state["sections"]) == 3

        # 下一窗口 + 专用签收
        nxt = self._post(client, "/api/bridge-release/process-window", {"window_id": WINDOW_2})
        assert nxt["allocated"][0]["id"] == mid_id
        signed = self._post(client, f"/api/bridge-release/orders/{mid_id}/sign", {"signer": "王验收"})
        assert signed["ok"]

        ov = client.get("/api/bridge-release/acceptance").json()
        perms = {s["section_code"]: s["entry_permission"] for s in ov["sections"]}
        assert perms == {"WEST": "允许进入", "MID": "允许进入", "EAST": "禁止进入"}

        # 回查接口
        tr = client.get("/api/bridge-release/trace", params={"section": "西桥面"}).json()
        assert len(tr["signatures"]) == 1 and tr["signatures"][0]["signer"] == "HTTP签字人"
        sigs = client.get("/api/bridge-release/signatures").json()
        assert sigs["total"] == 2
        rel = client.get("/api/bridge-release/release-scopes").json()
        assert rel["total"] == 2

        # 通用 handover 列表/详情/导出契约仍然可用
        listing = client.get("/api/handover", params={"size": 50}).json()
        assert listing["total"] == 2
        detail = client.get(f"/api/handover/{west_id}").json()
        assert detail["order_no"] == "HF-20261205-WEST-001"
        exported = client.get("/api/handover/export")
        assert exported.status_code == 200
        assert "移交单号" in exported.text and "HF-20261205-WEST-001" in exported.text

    def test_unknown_order_returns_404(self, client):
        resp = client.get("/api/bridge-release/orders/99999")
        assert resp.status_code == 404


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
