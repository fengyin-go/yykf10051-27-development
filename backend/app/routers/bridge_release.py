"""桥面分幅放行接口：把分幅办理编排暴露为 REST 资源。

路由在资源路由之前注册，因此 ``/api/bridge-release/*`` 与
``/api/handover/*`` 的字面路径会优先于通用的 ``/api/{module}/{entry_id}``
动态路由匹配。业务判断全部在 ``BridgeReleaseService``，路由只做参数收口。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, HTTPException

from app.services.bridge_release import release_service
from app.store import store

router = APIRouter(tags=["桥面分幅放行"])


def _body(payload: dict[str, Any] | None) -> dict[str, Any]:
    return payload or {}


# ---------------------------------------------------------------------------
# 聚合查询
# ---------------------------------------------------------------------------
@router.get("/api/bridge-release/state")
def release_state() -> dict[str, Any]:
    """办理台首屏：幅面状态、结论、窗口资源、移交单、签字与放行范围聚合。"""
    return release_service.state_overview()


@router.get("/api/bridge-release/sections")
def list_sections() -> dict[str, Any]:
    """各幅面复查状态、通行限制与入口权限。"""
    return {"ok": True, "items": release_service.sections_view()}


@router.get("/api/bridge-release/findings")
def list_findings(section: str | None = Query(default=None)) -> dict[str, Any]:
    rows = release_service.findings_for(section) if section else list(store.rows("bridge_finding"))
    return {"ok": True, "items": rows, "total": len(rows)}


@router.get("/api/bridge-release/windows")
def list_windows() -> dict[str, Any]:
    return {"ok": True, "items": release_service.windows_view()}


@router.get("/api/bridge-release/orders")
def list_orders(
    section: str | None = Query(default=None),
    window: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> dict[str, Any]:
    items = release_service.list_orders(section_code=section, window_id=window, status=status)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/api/bridge-release/orders/{order_id}")
def get_order(order_id: int) -> dict[str, Any]:
    order = release_service.get_order(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail=f"分幅移交单 {order_id} 不存在")
    return {"ok": True, "order": order}


@router.get("/api/bridge-release/signatures")
def list_signatures(section: str | None = Query(default=None)) -> dict[str, Any]:
    items = release_service.list_signatures(section_code=section)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/api/bridge-release/release-scopes")
def list_release_scopes(
    section: str | None = Query(default=None),
    order_id: int | None = Query(default=None),
) -> dict[str, Any]:
    items = release_service.list_release_scopes(section_code=section, order_id=order_id)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/api/bridge-release/trace")
def trace(
    section: str | None = Query(default=None),
    order_id: int | None = Query(default=None),
) -> dict[str, Any]:
    """按幅面或移交单单独回查旧签字与实际放行范围。"""
    return release_service.trace(section_code=section, order_id=order_id)


@router.get("/api/bridge-release/acceptance")
def acceptance() -> dict[str, Any]:
    """完工验收交接视图：有效移交先后、转下轮分段、仍限行幅面与交接清单。"""
    return release_service.acceptance_overview()


# ---------------------------------------------------------------------------
# 办理动作
# ---------------------------------------------------------------------------
@router.post("/api/bridge-release/findings")
def register_finding(payload: dict[str, Any]) -> dict[str, Any]:
    """登记某幅面某检查范围的检测结论（通过 / 不通过 / 待复查）。"""
    return release_service.register_finding(_body(payload))


@router.post("/api/bridge-release/findings/batch")
def register_findings_batch(payload: dict[str, Any]) -> dict[str, Any]:
    return release_service.register_findings_batch(_body(payload))


@router.post("/api/bridge-release/applications")
def register_application(payload: dict[str, Any]) -> dict[str, Any]:
    """登记同一份西幅等移交申请；重复登记只生成一笔候选。"""
    return release_service.register_application(_body(payload))


@router.post("/api/bridge-release/partial-handover")
def submit_partial_handover(payload: dict[str, Any]) -> dict[str, Any]:
    """对可通范围提交一次局部移交，当日唯一引导资源只分配给一个分段。"""
    return release_service.submit_partial_handover(_body(payload))


@router.post("/api/bridge-release/process-window")
def process_window(payload: dict[str, Any]) -> dict[str, Any]:
    """在下一窗口办理转到下轮的余下合格区。"""
    return release_service.process_window(_body(payload))


@router.post("/api/bridge-release/orders/{order_id}/sign")
def sign_order(order_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """签字人按分幅移交单核对实际通过范围后签收，状态流转为已移交。"""
    return release_service.sign_order(order_id, _body(payload))


# ---------------------------------------------------------------------------
# /api/handover 别名：与通用资源模块同名，便于按「分幅移交单」语义调用
# ---------------------------------------------------------------------------
@router.post("/api/handover")
def handover_create(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """通用登记入口的富版本：兼容 {values: {...}} 与扁平请求体。"""
    body = _body(payload)
    values = body.get("values") if isinstance(body.get("values"), dict) else body
    if body.get("remark") and not values.get("remark"):
        values = {**values, "remark": body["remark"]}
    result = release_service.register_application(values)
    return {
        "ok": bool(result.get("ok")),
        "message": result.get("message", ""),
        "entry": result.get("order"),
        "replayed": result.get("replayed", False),
    }


@router.post("/api/handover/applications")
def handover_register_application(payload: dict[str, Any]) -> dict[str, Any]:
    return release_service.register_application(_body(payload))


@router.post("/api/handover/partial")
def handover_partial(payload: dict[str, Any]) -> dict[str, Any]:
    return release_service.submit_partial_handover(_body(payload))


@router.post("/api/handover/process-window")
def handover_process_window(payload: dict[str, Any]) -> dict[str, Any]:
    return release_service.process_window(_body(payload))


@router.post("/api/handover/orders/{order_id}/sign")
def handover_sign(order_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return release_service.sign_order(order_id, _body(payload))


@router.get("/api/handover/overview")
def handover_overview() -> dict[str, Any]:
    return release_service.acceptance_overview()


@router.get("/api/handover/trace")
def handover_trace(
    section: str | None = Query(default=None),
    order_id: int | None = Query(default=None),
) -> dict[str, Any]:
    return release_service.trace(section_code=section, order_id=order_id)
