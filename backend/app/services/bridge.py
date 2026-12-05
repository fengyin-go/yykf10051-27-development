"""桥面检测领域服务：基础字段/状态/动作来自业务配置；分幅放行能力委托给编排服务。

桥面分幅放行（按西桥面 / 中间引导区 / 东幅分别办理、窗口引导资源分配、
按实际签收流转到已移交并同步完工验收清单）的完整规则见
``app.services.bridge_release``。这里保留桥面模块的通用资源契约，
并把分幅放行的编排方法以别名形式挂到 BridgeService 上，便于
``SERVICES["bridge"]`` 一条入口完成整个验收剧本。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.bridge_release import BridgeReleaseService, release_service


class BridgeService(BaseModuleService):
    MODULE = "bridge"
    ENTITY = "桥面"
    OPERATION_TERM = "桥面确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["桥面编号", "桥面铺装", "伸缩缝状态", "检测日期", "负责人", "附注"]
    REQUIRED_FIELDS = ["桥面编号", "桥面铺装", "伸缩缝状态"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"桥面确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def __init__(self) -> None:
        # 分幅放行编排器（与 /api/bridge-release 路由共用同一单例）
        self.release: BridgeReleaseService = release_service

    # ---- 分幅放行能力的薄委托（方法名给出多组自然别名） ----
    def register_finding(self, values: dict[str, Any]) -> dict[str, Any]:
        """登记幅面×检查范围的检测结论（通过 / 不通过 / 待复查）。"""
        return self.release.register_finding(values)

    def record_inspection(self, values: dict[str, Any]) -> dict[str, Any]:
        return self.release.register_finding(values)

    def register_application(self, values: dict[str, Any]) -> dict[str, Any]:
        """登记同一份分幅移交申请；重复登记幂等返回同一笔候选。"""
        return self.release.register_application(values)

    def apply_handover(self, values: dict[str, Any]) -> dict[str, Any]:
        return self.release.register_application(values)

    def submit_partial_handover(self, values: dict[str, Any]) -> dict[str, Any]:
        """对可通范围提交一次局部移交，按窗口引导容量在分段间分配。"""
        return self.release.submit_partial_handover(values)

    def partial_release(self, values: dict[str, Any]) -> dict[str, Any]:
        return self.release.submit_partial_handover(values)

    def process_window(self, values: dict[str, Any]) -> dict[str, Any]:
        """在下一窗口办理转到下轮的余下合格区。"""
        return self.release.process_window(values)

    def sign_order(self, order_id: int, values: dict[str, Any] | None = None) -> dict[str, Any]:
        """签字人按分幅移交单核对并实际签收，成立有效移交单并解除该幅限制。"""
        return self.release.sign_order(order_id, values)

    def acceptance_overview(self) -> dict[str, Any]:
        """完工验收交接视图：先得有效移交的分段、转下轮的分段、仍限行的幅面。"""
        return self.release.acceptance_overview()

    def release_state(self) -> dict[str, Any]:
        return self.release.state_overview()

    def trace_handover(self, **kwargs: Any) -> dict[str, Any]:
        """旧签字与实际放行范围单独回查。"""
        return self.release.trace(**kwargs)
