"""分幅移交单模块：复用统一资源路由的查询/导出契约，写操作委托给编排服务。

复杂的幂等、窗口资源分配、范围核验与验收同步都在
``app.services.bridge_release.BridgeReleaseService`` 中实现；
本类只负责把通用 ``/api/handover`` 资源接口适配到该领域服务。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.bridge_release import release_service


class HandoverService(BaseModuleService):
    MODULE = "handover"
    ENTITY = "分幅移交单"
    OPERATION_TERM = "分幅移交签收"
    ACTION_HOLD = None
    # 与移交单行内的中文展示字段保持一致，列表筛选 / CSV 导出按这些列工作
    LIST_FIELDS = ["移交单号", "幅面", "夜间窗口", "申请编号", "签字人", "放行范围", "负责人", "附注"]
    REQUIRED_FIELDS = ["申请编号", "幅面"]
    STATUS_ORDER = ["候选", "待签收", "转下轮", "已移交"]
    # 签收走自定义 run_action（需要签字人并做范围核验），其余动作不在通用层开放
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    def __init__(self) -> None:
        self.release = release_service

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        result = self.release.register_application(values)
        if result.get("ok"):
            return result["order"], []
        return None, [str(result.get("message") or "分幅移交申请登记失败")]

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "签收移交":
            result = self.release.sign_order(entry_id, {"signer": remark or "移交签字人"})
            if result.get("ok"):
                return result["order"], result["message"]
            return None, result.get("message", "签收失败")
        return super().run_action(entry_id, action, remark)

    def domain_snapshot(self) -> dict[str, Any]:
        snap = super().domain_snapshot()
        overview = self.release.acceptance_overview()
        snap["effective"] = overview["summary"]["effective_handover_count"]
        snap["deferred"] = overview["summary"]["deferred_count"]
        snap["restricted"] = overview["summary"]["restricted_count"]
        return snap
