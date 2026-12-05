"""桥面分幅放行领域服务。

业务背景
--------
桥面检测原先没有「按幅面分别放行」的办理能力。本服务把夜间窗口内的
可交还幅面（西桥面 / 中间引导区 / 东幅）拆成独立的检测结论、移交申请、
分幅移交单、现场引导资源、签字记录和实际放行范围，并把有效移交同步到
完工验收交接清单。

不可破坏的业务红线
------------------
1. 只有复查结论全部「通过」的幅面才能进入移交；任一检查范围「不通过 /
   待复查」都会让该幅保持限行。
2. 已签移交只覆盖该幅**实际通过**的检查范围；西幅签字不能解除东半幅
   伸缩缝未检完造成的东侧限制。
3. 同一份移交申请重复登记只产生一笔候选；同一张移交单重复签收/重投
   不会生成第二张有效移交单；已移交幅面不得再重发移交单。
4. 一个夜间窗口的现场引导资源容量为 1：一次局部移交覆盖多处可通范围时，
   只有优先级最靠前的一个分段取得资源进入待签收，其余转到下一窗口。
5. 签字记录与放行范围分别落集，可按幅面 / 移交单单独回查。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Iterable

from app.store import store

# ---- 存储模块（每张表对应 store 中的一个 JSON 记录集合） ----
SECTIONS = "bridge_section"
FINDINGS = "bridge_finding"
WINDOWS = "guidance_window"
ORDERS = "handover"
SIGNATURES = "handover_signature"
RELEASE_SCOPES = "release_scope"
SUBMISSIONS = "release_submission"
ACCEPT = "accept"

# ---- 检测结论 ----
PASS = "通过"
FAIL = "不通过"
PENDING = "待复查"
_CONCLUSION_ALIASES: dict[str, str] = {
    "通过": PASS,
    "合格": PASS,
    "已通过": PASS,
    "pass": PASS,
    "passed": PASS,
    "ok": PASS,
    "正常": PASS,
    "不通过": FAIL,
    "不合格": FAIL,
    "未通过": FAIL,
    "fail": FAIL,
    "failed": FAIL,
    "ng": FAIL,
    "异常": FAIL,
    "待复查": PENDING,
    "复查中": PENDING,
    "检查中": PENDING,
    "待检": PENDING,
    "pending": PENDING,
    "in_progress": PENDING,
}

# ---- 分幅移交单状态：候选 → 待签收（取得引导资源）→ 已移交（实际签收） ----
STATUS_CANDIDATE = "候选"
STATUS_READY = "待签收"
STATUS_DEFERRED = "转下轮"
STATUS_HANDED = "已移交"
ORDER_STATUSES = [STATUS_CANDIDATE, STATUS_READY, STATUS_DEFERRED, STATUS_HANDED]

# 幅面别名，方便剧本/接口用「西区」「东幅」「中间引导区」等自然称呼定位
_SECTION_ALIASES: dict[str, tuple[str, ...]] = {
    "WEST": ("WEST", "西", "西区", "西幅", "西桥面", "西半幅", "西侧", "西桥面西区"),
    "MID": ("MID", "中", "中区", "中间", "中间区", "引导区", "中间引导", "中间引导区"),
    "EAST": ("EAST", "东", "东区", "东幅", "东半幅", "东侧", "东桥面", "东半幅伸缩缝"),
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1


def _brief_order(order: dict[str, Any]) -> dict[str, Any]:
    """移交单的对外精简视图（保留回查所需的全部关键字段）。"""
    return {
        "id": order.get("id"),
        "order_no": order.get("order_no"),
        "application_no": order.get("application_no"),
        "section_code": order.get("section_code"),
        "section_name": order.get("section_name"),
        "window_id": order.get("window_id"),
        "window_name": order.get("window_name"),
        "window_date": order.get("window_date"),
        "status": order.get("status"),
        "candidate_seq": order.get("candidate_seq"),
        "guidance_allocated": bool(order.get("guidance_allocated")),
        "allocated_window_id": order.get("allocated_window_id"),
        "allocated_at": order.get("allocated_at"),
        "next_window_id": order.get("next_window_id"),
        "passed_scopes": order.get("passed_scopes", []),
        "released_scopes": order.get("released_scopes", []),
        "signer": order.get("signer"),
        "signed_at": order.get("signed_at"),
        "signature_id": order.get("signature_id"),
        "signature_no": order.get("signature_no"),
        "applicant": order.get("applicant"),
        "created_at": order.get("created_at"),
        "updated_at": order.get("updated_at"),
        "rounds": order.get("rounds", []),
        "events": order.get("events", []),
        "replay_count": order.get("replay_count", 0),
    }


class BridgeReleaseService:
    """桥面分幅放行编排：结论登记、申请候选、窗口资源分配、签收与验收同步。"""

    # ------------------------------------------------------------------
    # 基础解析
    # ------------------------------------------------------------------
    def _norm_conclusion(self, raw: Any) -> str | None:
        if raw is None:
            return None
        text = str(raw).strip()
        if not text:
            return None
        return _CONCLUSION_ALIASES.get(text, _CONCLUSION_ALIASES.get(text.casefold()))

    def _find_section_row(self, key: str) -> dict[str, Any] | None:
        key = (key or "").strip()
        if not key:
            return None
        sections = store.rows(SECTIONS)
        # 1) 主键 / 编号 / 名称精确匹配
        for row in sections:
            if key in {
                str(row.get("section_code", "")),
                str(row.get("幅面编号", "")),
                str(row.get("幅面名称", "")),
            }:
                return row
        # 2) 别名精确匹配
        upper = key.upper()
        for code, aliases in _SECTION_ALIASES.items():
            if upper == code or key in aliases:
                return next((r for r in sections if r.get("section_code") == code), None)
        # 3) 别名/名称包含匹配（如「西桥面伸缩缝」定位到 WEST）
        for code, aliases in _SECTION_ALIASES.items():
            for alias in aliases:
                if len(alias) >= 2 and (alias in key or key in alias):
                    row = next((r for r in sections if r.get("section_code") == code), None)
                    if row is not None:
                        return row
        # 4) 名称模糊包含
        for row in sections:
            name = str(row.get("幅面名称", ""))
            if name and (key in name or name in key):
                return row
        return None

    def _resolve_section(self, values: dict[str, Any]) -> dict[str, Any] | None:
        key = (
            values.get("section_code")
            or values.get("section")
            or values.get("section_name")
            or values.get("幅面")
            or values.get("幅面名称")
            or values.get("segment")
            or values.get("target_section")
        )
        if isinstance(key, (list, tuple)):
            key = key[0] if key else ""
        return self._find_section_row(str(key or ""))

    def _resolve_window(self, values: dict[str, Any]) -> dict[str, Any] | None:
        key = (
            values.get("window_id")
            or values.get("window")
            or values.get("window_no")
            or values.get("夜间窗口")
            or values.get("窗口")
            or values.get("window_name")
        )
        windows = store.rows(WINDOWS)
        if key:
            text = str(key).strip()
            for row in windows:
                if text in {
                    str(row.get("window_id", "")),
                    str(row.get("窗口名称", "")),
                    str(row.get("window_date", "")),
                }:
                    return row
            for row in windows:
                if text in str(row.get("窗口名称", "")) or text in str(row.get("window_id", "")):
                    return row
        current = next((w for w in windows if w.get("is_current")), None)
        if current is not None:
            return current
        if windows:
            return sorted(windows, key=lambda w: str(w.get("window_date", "")))[0]
        return None

    def _extract_codes(self, values: dict[str, Any]) -> list[str]:
        raw = values.get("sections") or values.get("section_codes") or values.get("幅面列表") or values.get("幅面")
        keys: list[Any] = []
        if isinstance(raw, (list, tuple)):
            keys.extend(raw)
        elif isinstance(raw, str) and raw.strip():
            keys.extend(part.strip() for part in raw.replace("，", ",").split(",") if part.strip())
        else:
            single = self._resolve_section(values)
            if single is not None:
                return [single["section_code"]]
        codes: list[str] = []
        for key in keys:
            row = self._find_section_row(str(key))
            if row is not None and row["section_code"] not in codes:
                codes.append(row["section_code"])
        return codes

    @staticmethod
    def _event(text: str, actor: str = "") -> dict[str, str]:
        return {"at": _now(), "actor": str(actor or ""), "detail": text}

    def _next_window(self, windows: list[dict[str, Any]], current: dict[str, Any]) -> dict[str, Any] | None:
        cur_date = str(current.get("window_date", ""))
        candidates = [
            w for w in windows
            if w.get("window_id") != current.get("window_id")
            and str(w.get("window_date", "")) > cur_date
        ]
        if candidates:
            return sorted(candidates, key=lambda w: str(w.get("window_date", "")))[0]
        return sorted(
            (w for w in windows if w.get("window_id") != current.get("window_id")),
            key=lambda w: str(w.get("window_date", "")),
        )[:1] or None

    def _next_candidate_seq(self, orders: list[dict[str, Any]]) -> int:
        return max((int(o.get("candidate_seq", 0) or 0) for o in orders), default=0) + 1

    @staticmethod
    def _order_no(window: dict[str, Any] | None, section: dict[str, Any], seq: int) -> str:
        date_part = str((window or {}).get("window_date") or _today()).replace("-", "")
        return f"HF-{date_part}-{section['section_code']}-{seq:03d}"

    # ------------------------------------------------------------------
    # 检测结论与幅面状态
    # ------------------------------------------------------------------
    def findings_for(self, section_code: str) -> list[dict[str, Any]]:
        return [f for f in store.rows(FINDINGS) if f.get("section_code") == section_code]

    def section_state(self, section: dict[str, Any]) -> dict[str, Any]:
        """根据检测结论与已生效移交单，计算幅面的复查/限行/入口权限状态。"""
        code = section["section_code"]
        findings = self.findings_for(code)
        blocked: list[dict[str, str]] = []
        passed_scopes: list[str] = []
        for finding in findings:
            conclusion = self._norm_conclusion(finding.get("conclusion")) or finding.get("conclusion")
            scope = str(
                finding.get("scope")
                or finding.get("检查范围")
                or finding.get("check_item")
                or section.get("默认放行范围")
                or section.get("幅面名称")
            )
            if conclusion == PASS:
                if scope not in passed_scopes:
                    passed_scopes.append(scope)
            else:
                blocked.append({"scope": scope, "conclusion": str(conclusion)})

        orders = [o for o in store.rows(ORDERS) if o.get("section_code") == code]
        handed = [o for o in orders if o.get("status") == STATUS_HANDED]
        latest_handed = sorted(handed, key=lambda o: int(o.get("signature_id", 0) or 0))[-1] if handed else None

        if blocked:
            traffic, entry = "限行", "禁止进入"
            reason = "仍有检查范围未通过复查：" + "、".join(
                f"{item['scope']}（{item['conclusion']}）" for item in blocked
            )
        elif not findings:
            traffic, entry = "限行", "禁止进入"
            reason = "尚未登记该幅面的检测结论，通行限制保持"
        elif latest_handed is not None:
            traffic, entry = "已放行", "允许进入"
            scopes = latest_handed.get("released_scopes") or passed_scopes
            reason = (
                f"已按分幅移交单 {latest_handed.get('order_no')} 签收移交，"
                f"实际放行范围：{'、'.join(scopes) if scopes else section.get('幅面名称')}"
            )
        else:
            traffic, entry = "待移交", "禁止进入"
            reason = "复查结论全部通过，但尚无实际签收的有效分幅移交单，限制暂不解除"

        return {
            "section_code": code,
            "幅面编号": section.get("幅面编号", ""),
            "section_name": section.get("幅面名称", code),
            "sort_order": int(section.get("排序", 999) or 999),
            "check_scope": section.get("检查范围", ""),
            "findings_count": len(findings),
            "passed_scopes": passed_scopes,
            "blocked_scopes": blocked,
            "eligible": not blocked and bool(findings),
            "traffic_status": traffic,
            "entry_permission": entry,
            "reason": reason,
            "effective_order_no": (latest_handed or {}).get("order_no"),
            "latest_order": _brief_order(latest_handed) if latest_handed else None,
        }

    def sections_view(self) -> list[dict[str, Any]]:
        return [self.section_state(sec) for sec in store.rows(SECTIONS)]

    def _refresh_sections_locked(self) -> None:
        """在已持有的多模块事务内，把派生的限行/入口权限写回幅面主数据。"""
        for section in store.rows(SECTIONS):
            state = self.section_state(section)
            section["traffic_status"] = state["traffic_status"]
            section["entry_permission"] = state["entry_permission"]
            section["限制原因"] = state["reason"]
            section["复查状态"] = "复查合格" if state["eligible"] else (
                "复查未通过" if state["blocked_scopes"] else section.get("复查状态", "待复查")
            )

    def register_finding(self, values: dict[str, Any]) -> dict[str, Any]:
        section = self._resolve_section(values)
        if section is None:
            return {"ok": False, "message": f"未知幅面：{values.get('section_code') or values.get('幅面') or ''}"}
        conclusion = self._norm_conclusion(
            values.get("conclusion") or values.get("检测结论") or values.get("结论") or values.get("result")
        )
        if conclusion not in (PASS, FAIL, PENDING):
            return {
                "ok": False,
                "message": f"检测结论无效：{values.get('conclusion') or values.get('检测结论')}，"
                           "只允许「通过 / 不通过 / 待复查」",
            }
        scope = str(
            values.get("scope")
            or values.get("检查范围")
            or values.get("检查项")
            or section.get("默认放行范围")
            or section.get("幅面名称")
        ).strip()
        with store.edit_many([FINDINGS, SECTIONS]):
            findings = store.rows(FINDINGS)
            finding = {
                "id": _next_id(findings),
                "section_code": section["section_code"],
                "section_name": section.get("幅面名称", section["section_code"]),
                "scope": scope,
                "check_item": str(values.get("check_item") or values.get("检查项") or scope),
                "conclusion": conclusion,
                "inspector": str(values.get("inspector") or values.get("负责人") or "桥面检测员"),
                "inspected_at": str(values.get("inspected_at") or values.get("检测日期") or _today()),
                "window_id": str(values.get("window_id") or ""),
                "remark": str(values.get("remark") or values.get("附注") or ""),
                "created_at": _now(),
            }
            findings.append(finding)
            self._refresh_sections_locked()
        state = self.section_state(section)
        return {
            "ok": True,
            "message": f"已登记「{section.get('幅面名称')}」范围 {scope} 的检测结论：{conclusion}",
            "finding": finding,
            "section": state,
        }

    def register_findings_batch(self, values: dict[str, Any]) -> dict[str, Any]:
        items = values.get("items") or values.get("findings") or []
        if not isinstance(items, list) or not items:
            return {"ok": False, "message": "批量登记需要 items 数组"}
        results = [self.register_finding(item) for item in items]
        failed = [r for r in results if not r.get("ok")]
        return {
            "ok": not failed,
            "message": f"批量登记检测结论 {len(results) - len(failed)}/{len(results)} 条成功",
            "results": results,
        }

    # ------------------------------------------------------------------
    # 移交申请 → 候选（幂等）
    # ------------------------------------------------------------------
    def _new_order_locked(
        self,
        orders: list[dict[str, Any]],
        section: dict[str, Any],
        window: dict[str, Any] | None,
        state: dict[str, Any],
        *,
        application_no: str,
        dedup_key: str,
        applicant: str,
        source: str,
        remark: str,
    ) -> dict[str, Any]:
        seq = self._next_candidate_seq(orders)
        order_no = self._order_no(window, section, seq)
        now = _now()
        window_id = (window or {}).get("window_id", "")
        window_name = (window or {}).get("窗口名称", window_id)
        order = {
            "id": _next_id(orders),
            # 通用清单约定的中文展示字段
            "移交单号": order_no,
            "幅面": section.get("幅面名称", section["section_code"]),
            "幅面编号": section["section_code"],
            "夜间窗口": window_name,
            "窗口编号": window_id,
            "申请编号": application_no,
            "签字人": "",
            "放行范围": "",
            "负责人": applicant,
            "附注": remark,
            "status": STATUS_CANDIDATE,
            "pending": True,
            "abnormal": False,
            # 流程结构字段
            "order_no": order_no,
            "application_no": application_no,
            "dedup_key": dedup_key,
            "source": source,
            "section_code": section["section_code"],
            "section_name": section.get("幅面名称", section["section_code"]),
            "section_sort": int(section.get("排序", 999) or 999),
            "window_id": window_id,
            "window_name": window_name,
            "window_date": (window or {}).get("window_date") or _today(),
            "candidate_seq": seq,
            "applicant": applicant,
            "requested_scopes": list(state["passed_scopes"]),
            "passed_scopes": list(state["passed_scopes"]),
            "released_scopes": [],
            "guidance_allocated": False,
            "allocated_window_id": None,
            "allocated_at": None,
            "next_window_id": None,
            "signer": None,
            "signed_at": None,
            "signature_id": None,
            "signature_no": None,
            "replay_count": 0,
            "created_at": now,
            "updated_at": now,
            "rounds": [],
            "events": [
                self._event(
                    f"移交申请 {application_no} 登记，生成候选分幅移交单 {order_no}",
                    applicant,
                )
            ],
        }
        orders.append(order)
        return order

    def register_application(self, values: dict[str, Any]) -> dict[str, Any]:
        section = self._resolve_section(values)
        if section is None:
            return {"ok": False, "message": f"未知幅面：{values.get('section_code') or values.get('幅面') or ''}"}
        window = self._resolve_window(values)
        window_id = (window or {}).get("window_id", str(values.get("window_id") or ""))
        app_no = str(
            values.get("application_no") or values.get("申请编号") or values.get("applicationNo") or ""
        ).strip()
        dedup_key = app_no or f"{window_id}::{section['section_code']}::APPLICATION"
        applicant = str(values.get("applicant") or values.get("申请人") or values.get("负责人") or "桥面检测员")
        remark = str(values.get("remark") or values.get("附注") or "")

        with store.edit_many([ORDERS, SECTIONS]):
            orders = store.rows(ORDERS)
            # 1) 同一申请（或同窗口同幅面的自然申请键）重复登记 → 同一笔候选
            existing = next(
                (
                    o for o in orders
                    if o.get("dedup_key") == dedup_key
                    or (app_no and o.get("application_no") == app_no)
                ),
                None,
            )
            if existing is not None:
                existing["replay_count"] = int(existing.get("replay_count", 0)) + 1
                existing["updated_at"] = _now()
                existing.setdefault("events", []).append(
                    self._event("重复登记同一份移交申请，幂等返回，不新增候选", applicant)
                )
                return {
                    "ok": True,
                    "replayed": True,
                    "created": False,
                    "order": existing,
                    "message": (
                        f"同一份「{section.get('幅面名称')}」移交申请已登记，"
                        f"仍只有一笔候选 {existing.get('order_no')}（当前状态：{existing.get('status')}）"
                    ),
                }

            # 2) 已移交幅面不得重发移交单（即使换了新申请编号）
            handed = next(
                (o for o in orders
                 if o.get("section_code") == section["section_code"] and o.get("status") == STATUS_HANDED),
                None,
            )
            if handed is not None:
                return {
                    "ok": False,
                    "message": (
                        f"「{section.get('幅面名称')}」已有有效移交单 {handed.get('order_no')} 并实际签收，"
                        "不得为已交区重发移交单"
                    ),
                    "order": handed,
                }

            # 3) 复查未全部通过的幅面不允许进入移交办理
            state = self.section_state(section)
            if not state["eligible"]:
                detail = "；".join(
                    f"{b['scope']}（{b['conclusion']}）" for b in state["blocked_scopes"]
                ) or "尚无检测结论"
                return {
                    "ok": False,
                    "message": f"「{section.get('幅面名称')}」复查未全部通过（{detail}），不能登记移交申请",
                    "section": state,
                }

            order = self._new_order_locked(
                orders,
                section,
                window,
                state,
                application_no=app_no or f"APP-{section['section_code']}-{window_id or 'NOW'}",
                dedup_key=dedup_key,
                applicant=applicant,
                source="application",
                remark=remark,
            )
            self._refresh_sections_locked()
        return {
            "ok": True,
            "replayed": False,
            "created": True,
            "order": order,
            "message": f"已登记「{section.get('幅面名称')}」移交申请，生成候选分幅移交单 {order['order_no']}",
        }

    # ------------------------------------------------------------------
    # 窗口引导资源分配（局部移交 / 下一窗口办理）
    # ------------------------------------------------------------------
    def _find_open_order(
        self,
        orders: list[dict[str, Any]],
        *,
        code: str,
        window_id: str,
    ) -> dict[str, Any] | None:
        """找到该幅面在指定窗口参与流转的在途移交单。

        优先匹配本窗口单据；其次匹配明确转到本窗口的递延单；
        最后退回该幅面最近一张未移交单（保证同一幅面不重复建单）。
        """
        active_statuses = {STATUS_CANDIDATE, STATUS_READY, STATUS_DEFERRED}
        same_window = [
            o for o in orders
            if o.get("section_code") == code
            and o.get("status") in active_statuses
            and (o.get("window_id") == window_id or o.get("allocated_window_id") == window_id)
        ]
        if same_window:
            return sorted(same_window, key=lambda o: int(o.get("candidate_seq", 0)))[-1]
        deferred_here = [
            o for o in orders
            if o.get("section_code") == code
            and o.get("status") == STATUS_DEFERRED
            and o.get("next_window_id") == window_id
        ]
        if deferred_here:
            return sorted(deferred_here, key=lambda o: int(o.get("candidate_seq", 0)))[-1]
        any_open = [
            o for o in orders
            if o.get("section_code") == code and o.get("status") in active_statuses
        ]
        if any_open:
            return sorted(any_open, key=lambda o: int(o.get("candidate_seq", 0)))[-1]
        return None

    def _allocate_locked(
        self, order: dict[str, Any], window: dict[str, Any], actor: str
    ) -> None:
        now = _now()
        order["status"] = STATUS_READY
        order["guidance_allocated"] = True
        order["allocated_window_id"] = window["window_id"]
        order["allocated_at"] = now
        order["next_window_id"] = None
        order["updated_at"] = now
        order.setdefault("rounds", []).append(
            {"window_id": window["window_id"], "window_name": window.get("窗口名称", ""),
             "decision": "allocated", "at": now, "actor": actor}
        )
        order.setdefault("events", []).append(
            self._event(
                f"取得{window.get('窗口名称', window['window_id'])}唯一现场引导资源，"
                "移交单进入待签收，按实际签收流转为已移交",
                actor,
            )
        )

    def _defer_locked(
        self,
        order: dict[str, Any],
        window: dict[str, Any],
        next_window: dict[str, Any] | None,
        actor: str,
    ) -> None:
        now = _now()
        order["status"] = STATUS_DEFERRED
        order["next_window_id"] = (next_window or {}).get("window_id")
        order["updated_at"] = now
        next_name = (next_window or {}).get("窗口名称", "下一夜间窗口")
        order.setdefault("rounds", []).append(
            {"window_id": window["window_id"], "window_name": window.get("窗口名称", ""),
             "decision": "deferred", "next_window_id": (next_window or {}).get("window_id"),
             "at": now, "actor": actor}
        )
        order.setdefault("events", []).append(
            self._event(
                f"本窗口现场引导机会仅一次，资源按候选先后分配给更早幅面；"
                f"本幅面转到{next_name}办理",
                actor,
            )
        )

    def _allocation_result(
        self,
        window: dict[str, Any],
        winners: list[dict[str, Any]],
        deferred: list[dict[str, Any]],
        already_handed: list[dict[str, Any]],
        receipt: dict[str, Any] | None = None,
        *,
        replayed: bool = False,
        message: str = "",
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "replayed": replayed,
            "message": message or self._default_allocation_message(window, winners, deferred),
            "window": {
                "window_id": window.get("window_id"),
                "window_name": window.get("窗口名称"),
                "window_date": window.get("window_date"),
                "guidance_capacity": int(window.get("guidance_capacity", 1) or 1),
                "used_slots": int(window.get("used_slots", 0) or 0),
                "free_slots": max(0, int(window.get("guidance_capacity", 1) or 1)
                                  - int(window.get("used_slots", 0) or 0)),
            },
            "allocated": [_brief_order(o) for o in winners],
            "deferred": [_brief_order(o) for o in deferred],
            "already_handed": [_brief_order(o) for o in already_handed],
            "receipt": receipt,
        }

    @staticmethod
    def _default_allocation_message(
        window: dict[str, Any], winners: list[dict[str, Any]], deferred: list[dict[str, Any]]
    ) -> str:
        parts = []
        if winners:
            parts.append("本窗口引导资源已分配给 " + "、".join(o.get("section_name", "") for o in winners))
        if deferred:
            parts.append("、".join(o.get("section_name", "") for o in deferred) + " 转到下一窗口")
        return f"{window.get('窗口名称', window.get('window_id'))}局部移交分配完成：" + "；".join(parts)

    def submit_partial_handover(self, values: dict[str, Any]) -> dict[str, Any]:
        """对若干可通幅面提交一次局部移交，按窗口引导容量分配资源。"""
        window = self._resolve_window(values)
        if window is None:
            return {"ok": False, "message": "未找到夜间窗口，请提供 window_id"}
        codes = self._extract_codes(values)
        if not codes:
            return {"ok": False, "message": "请在 sections/幅面 中至少选择一个可移交幅面"}
        submission_no = str(
            values.get("submission_no") or values.get("批次编号") or values.get("移交批次号") or ""
        ).strip()
        actor = str(values.get("actor") or values.get("操作人") or values.get("负责人") or "值班长")
        remark = str(values.get("remark") or values.get("附注") or "")

        resolved: list[tuple[dict[str, Any], dict[str, Any]]] = []
        blocked: list[dict[str, Any]] = []
        for code in codes:
            section = self._find_section_row(code)
            if section is None:
                return {"ok": False, "message": f"未知幅面：{code}"}
            state = self.section_state(section)
            resolved.append((section, state))
            if not state["eligible"]:
                blocked.append({"section": section.get("幅面名称"), "reasons": state["blocked_scopes"]})
        if blocked:
            return {
                "ok": False,
                "message": "局部移交范围中包含复查未通过的幅面，已阻止提交；"
                           "已签移交不能跨幅解除未检完范围的限制",
                "blocked": blocked,
            }

        with store.edit_many([ORDERS, WINDOWS, SUBMISSIONS, SECTIONS]):
            orders = store.rows(ORDERS)
            windows = store.rows(WINDOWS)
            submissions = store.rows(SUBMISSIONS)
            win = next((w for w in windows if w.get("window_id") == window["window_id"]), window)

            # 同一批次重投 → 返回原分配回执，不重复分配资源、不多发单据
            if submission_no:
                receipt = next((s for s in submissions if s.get("submission_no") == submission_no), None)
                if receipt is not None:
                    replayed_window = next(
                        (w for w in windows if w.get("window_id") == receipt.get("window_id")), win
                    )
                    winners = [o for o in orders if o.get("id") in set(receipt.get("winner_order_ids", []))]
                    deferred = [o for o in orders if o.get("id") in set(receipt.get("deferred_order_ids", []))]
                    return self._allocation_result(
                        replayed_window, winners, deferred, [], receipt, replayed=True,
                        message=f"局部移交批次 {submission_no} 已受理过，重投按原分配结果返回，"
                                "不重复使用引导资源、不新增移交单",
                    )

            participants: list[dict[str, Any]] = []
            already_handed: list[dict[str, Any]] = []
            already_allocated: list[dict[str, Any]] = []
            for section, state in resolved:
                order = self._find_open_order(orders, code=section["section_code"], window_id=win["window_id"])
                if order is None:
                    handed = next(
                        (o for o in orders
                         if o.get("section_code") == section["section_code"] and o.get("status") == STATUS_HANDED),
                        None,
                    )
                    if handed is not None:
                        already_handed.append(handed)
                        continue
                    order = self._new_order_locked(
                        orders, section, win, state,
                        application_no=str(values.get("application_no") or f"PARTIAL-{win['window_id']}-{section['section_code']}"),
                        dedup_key=f"{win['window_id']}::{section['section_code']}::PARTIAL",
                        applicant=actor, source="partial", remark=remark,
                    )
                    # _new_order_locked 已把单据放入 orders，无需再次 append
                if order.get("status") == STATUS_HANDED:
                    already_handed.append(order)
                    continue
                if order.get("status") == STATUS_READY and order.get("allocated_window_id") == win["window_id"]:
                    # 已在本窗口取得引导资源、等待签收：不得被新批次重复分配或打回
                    already_allocated.append(order)
                    continue
                participants.append(order)

            # 资源分配：候选登记先后（candidate_seq）优先，其次幅面排序
            participants.sort(key=lambda o: (int(o.get("candidate_seq", 0) or 0),
                                            int(o.get("section_sort", 999) or 999)))
            capacity = int(win.get("guidance_capacity", 1) or 1)
            used = int(win.get("used_slots", 0) or 0)
            free_slots = max(0, capacity - used)
            next_window = self._next_window(windows, win)

            winners: list[dict[str, Any]] = []
            deferred: list[dict[str, Any]] = []
            for index, order in enumerate(participants):
                if index < free_slots:
                    self._allocate_locked(order, win, actor)
                    winners.append(order)
                else:
                    self._defer_locked(order, win, next_window, actor)
                    deferred.append(order)

            win["used_slots"] = used + len(winners)
            win["status"] = "已分配" if win["used_slots"] >= capacity else "开放"
            win.setdefault("allocated_order_ids", [])
            for order in winners:
                if order["id"] not in win["allocated_order_ids"]:
                    win["allocated_order_ids"].append(order["id"])

            receipt = {
                "id": _next_id(submissions),
                "submission_no": submission_no or f"AUTO-{win['window_id']}-{_now().replace(' ', '').replace(':', '')}",
                "window_id": win["window_id"],
                "section_codes": codes,
                "winner_order_ids": [o["id"] for o in winners],
                "deferred_order_ids": [o["id"] for o in deferred],
                "already_handed_order_ids": [o["id"] for o in already_handed],
                "actor": actor,
                "created_at": _now(),
                "remark": remark,
            }
            submissions.append(receipt)
            self._refresh_sections_locked()

        result = self._allocation_result(win, winners, deferred, already_handed, receipt)
        result["already_allocated"] = [_brief_order(o) for o in already_allocated]
        return result

    def process_window(self, values: dict[str, Any]) -> dict[str, Any]:
        """在下一窗口办理转到本轮的余下合格区（递延队列）。"""
        window = self._resolve_window(values)
        if window is None:
            return {"ok": False, "message": "未找到要办理的夜间窗口，请提供 window_id"}
        actor = str(values.get("actor") or values.get("操作人") or "验收值班长")
        explicit_codes = self._extract_codes(values)

        with store.edit_many([ORDERS, WINDOWS, SUBMISSIONS, SECTIONS]):
            orders = store.rows(ORDERS)
            windows = store.rows(WINDOWS)
            submissions = store.rows(SUBMISSIONS)
            win = next((w for w in windows if w.get("window_id") == window["window_id"]), window)

            queue = [
                o for o in orders
                if o.get("status") == STATUS_DEFERRED and o.get("next_window_id") == win["window_id"]
            ]
            for code in explicit_codes:
                if not any(o.get("section_code") == code for o in queue):
                    section = self._find_section_row(code)
                    if section is None:
                        return {"ok": False, "message": f"未知幅面：{code}"}
                    state = self.section_state(section)
                    if not state["eligible"]:
                        return {"ok": False,
                                "message": f"「{section.get('幅面名称')}」复查未全部通过，不能在本窗口办理"}
                    order = self._find_open_order(orders, code=code, window_id=win["window_id"])
                    if order is None:
                        order = self._new_order_locked(
                            orders, section, win, state,
                            application_no=f"APP-{code}-{win['window_id']}",
                            dedup_key=f"{win['window_id']}::{code}::WINDOW",
                            applicant=actor, source="window", remark="下一窗口补办",
                        )
                        # _new_order_locked 已把单据放入 orders
                    if order.get("status") != STATUS_HANDED:
                        queue.append(order)

            # 已在本窗口取得资源但尚未签收的单据不重复占资源；
            # 新登记的候选（CANDIDATE）允许随本窗口一起参与分配。
            queue = [o for o in queue if o.get("status") in (STATUS_DEFERRED, STATUS_CANDIDATE)]
            if not queue:
                return {
                    "ok": True,
                    "message": f"{win.get('窗口名称', win['window_id'])}没有待办理的转下轮幅面"
                               "（已交区不会重发移交单）",
                    "window": {
                        "window_id": win.get("window_id"),
                        "guidance_capacity": int(win.get("guidance_capacity", 1) or 1),
                        "used_slots": int(win.get("used_slots", 0) or 0),
                    },
                    "allocated": [], "deferred": [], "already_handed": [],
                }

            queue.sort(key=lambda o: (int(o.get("candidate_seq", 0) or 0),
                                      int(o.get("section_sort", 999) or 999)))
            capacity = int(win.get("guidance_capacity", 1) or 1)
            used = int(win.get("used_slots", 0) or 0)
            free_slots = max(0, capacity - used)
            next_window = self._next_window(windows, win)
            winners: list[dict[str, Any]] = []
            deferred: list[dict[str, Any]] = []
            for index, order in enumerate(queue):
                if index < free_slots:
                    self._allocate_locked(order, win, actor)
                    winners.append(order)
                else:
                    self._defer_locked(order, win, next_window, actor)
                    deferred.append(order)
            win["used_slots"] = used + len(winners)
            win["status"] = "已分配" if win["used_slots"] >= capacity else "开放"
            win.setdefault("allocated_order_ids", [])
            for order in winners:
                if order["id"] not in win["allocated_order_ids"]:
                    win["allocated_order_ids"].append(order["id"])

            receipt = {
                "id": _next_id(submissions),
                "submission_no": str(values.get("submission_no") or f"PROC-{win['window_id']}"),
                "window_id": win["window_id"],
                "section_codes": [o.get("section_code") for o in queue],
                "winner_order_ids": [o["id"] for o in winners],
                "deferred_order_ids": [o["id"] for o in deferred],
                "already_handed_order_ids": [],
                "actor": actor,
                "created_at": _now(),
                "remark": "下一窗口办理余下合格区",
            }
            submissions.append(receipt)
            self._refresh_sections_locked()

        return self._allocation_result(win, winners, deferred, [], receipt)

    # ------------------------------------------------------------------
    # 实际签收 → 有效移交单 + 放行范围 + 验收清单同步
    # ------------------------------------------------------------------
    def _upsert_accept_checklist_locked(
        self,
        accept_rows: list[dict[str, Any]],
        order: dict[str, Any],
        signature: dict[str, Any],
    ) -> dict[str, Any]:
        key = f"HANDOVER:{order['order_no']}"
        detail = {
            "清单类型": "分幅移交交接清单",
            "checklist_key": key,
            "order_id": order["id"],
            "order_no": order["order_no"],
            "signature_no": signature["signature_no"],
            "section_code": order["section_code"],
            "section_name": order["section_name"],
            "window_id": order["window_id"],
            "released_scopes": order["released_scopes"],
        }
        item = next((r for r in accept_rows if r.get("checklist_key") == key), None)
        conclusion = (
            f"{order['section_name']}已按分幅移交单 {order['order_no']} 实际签收移交；"
            f"签字人 {signature['signer']}；实际放行范围："
            f"{'、'.join(order['released_scopes']) if order['released_scopes'] else order['section_name']}"
        )
        if item is None:
            item = {
                "id": _next_id(accept_rows),
                # 满足完工验收模块 LIST_FIELDS 的通用清单契约
                "验收编号": f"ACCE-HO-{order['order_no']}",
                "养护方案": "桥面分幅移交交接清单",
                "验收日期": order.get("window_date") or _today(),
                "验收结论": conclusion,
                "负责人": signature["signer"],
                "附注": json.dumps(detail, ensure_ascii=False),
                "status": "已确认",
                "pending": False,
                "abnormal": False,
                **detail,
                "sync_status": "已同步",
                "synced_at": _now(),
            }
            accept_rows.append(item)
        else:
            item.update({
                "验收结论": conclusion,
                "负责人": signature["signer"],
                "附注": json.dumps(detail, ensure_ascii=False),
                "status": "已确认",
                "pending": False,
                "sync_status": "已同步",
                "synced_at": _now(),
                **detail,
            })
        return item

    def sign_order(self, order_id: int, values: dict[str, Any] | None = None) -> dict[str, Any]:
        values = values or {}
        with store.edit_many(
            [ORDERS, SIGNATURES, RELEASE_SCOPES, ACCEPT, SECTIONS, FINDINGS]
        ):
            orders = store.rows(ORDERS)
            order = next((o for o in orders if int(o.get("id", 0)) == int(order_id)), None)
            if order is None:
                return {"ok": False, "message": f"分幅移交单 {order_id} 不存在"}

            signatures = store.rows(SIGNATURES)
            existing_sig = next((s for s in signatures if s.get("order_id") == order["id"]), None)

            # 幂等：已签单重复签收/重投，只回查旧签字与旧单，绝不生成第二张有效单
            if order.get("status") == STATUS_HANDED or existing_sig is not None:
                checklist = next(
                    (r for r in store.rows(ACCEPT)
                     if r.get("checklist_key") == f"HANDOVER:{order['order_no']}"),
                    None,
                )
                return {
                    "ok": True,
                    "replayed": True,
                    "message": f"移交单 {order['order_no']} 已由 {existing_sig.get('signer') if existing_sig else order.get('signer')} "
                               "签收，重复签收不生成第二张有效移交单",
                    "order": order,
                    "signature": existing_sig,
                    "release_scopes": [
                        r for r in store.rows(RELEASE_SCOPES) if r.get("order_id") == order["id"]
                    ],
                    "checklist_item": checklist,
                }

            if order.get("status") != STATUS_READY:
                return {
                    "ok": False,
                    "message": f"移交单 {order['order_no']} 当前状态为「{order.get('status')}」，"
                               "尚未取得本窗口现场引导资源，不能按实际签收流转为已移交",
                    "order": order,
                }

            section = next(
                (s for s in store.rows(SECTIONS) if s.get("section_code") == order["section_code"]),
                None,
            )
            if section is None:
                return {"ok": False, "message": f"幅面 {order['section_code']} 主数据缺失"}

            state = self.section_state(section)
            if state["blocked_scopes"]:
                return {
                    "ok": False,
                    "message": (
                        f"签字核对未通过：{order['section_name']} 仍有未实际通过的检查范围 "
                        f"（{'、'.join(b['scope'] + '=' + b['conclusion'] for b in state['blocked_scopes'])}）；"
                        "已签移交仅适用于该幅实际通过范围，不能解除相关通行限制"
                    ),
                    "order": order,
                    "section": state,
                }
            released_scopes = list(state["passed_scopes"])
            if not released_scopes:
                return {"ok": False,
                        "message": f"「{order['section_name']}」没有可放行的已通过检查范围，不能签收"}

            signer = str(values.get("signer") or values.get("签字人") or values.get("signer_name") or "移交签字人").strip()
            signer_role = str(values.get("signer_role") or values.get("签字人角色") or "完工验收签字人")
            now = _now()
            signature_no = f"SIGN-{order['order_no']}"
            signature = {
                "id": _next_id(signatures),
                "signature_no": signature_no,
                "order_id": order["id"],
                "order_no": order["order_no"],
                "section_code": order["section_code"],
                "section_name": order["section_name"],
                "signer": signer,
                "signer_role": signer_role,
                "signed_at": now,
                "released_scopes": released_scopes,
                "scope_snapshot": [
                    {"scope": f.get("scope"), "conclusion": self._norm_conclusion(f.get("conclusion")) or f.get("conclusion"),
                     "inspector": f.get("inspector"), "inspected_at": f.get("inspected_at")}
                    for f in store.rows(FINDINGS) if f.get("section_code") == order["section_code"]
                ],
                "remark": str(values.get("remark") or ""),
                "created_at": now,
            }
            signatures.append(signature)

            scope_rows = store.rows(RELEASE_SCOPES)
            created_scopes: list[dict[str, Any]] = []
            for scope in released_scopes:
                row = {
                    "id": _next_id(scope_rows),
                    "order_id": order["id"],
                    "order_no": order["order_no"],
                    "signature_no": signature_no,
                    "section_code": order["section_code"],
                    "section_name": order["section_name"],
                    "scope": scope,
                    "conclusion": PASS,
                    "released_at": now,
                    "signer": signer,
                }
                scope_rows.append(row)
                created_scopes.append(row)

            order["status"] = STATUS_HANDED
            order["pending"] = False
            order["signer"] = signer
            order["signed_at"] = now
            order["signature_id"] = signature["id"]
            order["signature_no"] = signature_no
            order["released_scopes"] = released_scopes
            order["passed_scopes"] = released_scopes
            order["签字人"] = signer
            order["放行范围"] = "、".join(released_scopes)
            order["updated_at"] = now
            order.setdefault("events", []).append(
                self._event(
                    f"签字人 {signer} 按分幅移交单核对复查范围后实际签收，"
                    f"有效移交单成立，放行范围：{'、'.join(released_scopes)}",
                    signer,
                )
            )

            checklist_item = self._upsert_accept_checklist_locked(
                store.rows(ACCEPT), order, signature
            )
            self._refresh_sections_locked()

        return {
            "ok": True,
            "replayed": False,
            "message": (
                f"分幅移交单 {order['order_no']} 已由 {signer} 签收，成为有效移交单；"
                f"{order['section_name']} 实际放行范围：{'、'.join(released_scopes)}；"
                "结论与移交状态已同步完工验收交接清单"
            ),
            "order": order,
            "signature": signature,
            "release_scopes": created_scopes,
            "checklist_item": checklist_item,
        }

    # ------------------------------------------------------------------
    # 完工验收视角与回查
    # ------------------------------------------------------------------
    def list_orders(
        self,
        *,
        section_code: str | None = None,
        window_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = list(store.rows(ORDERS))
        if section_code:
            code = self._find_section_row(section_code)
            want = code["section_code"] if code else section_code
            rows = [o for o in rows if o.get("section_code") == want]
        if window_id:
            rows = [o for o in rows if o.get("window_id") == window_id or o.get("allocated_window_id") == window_id
                                    or o.get("next_window_id") == window_id]
        if status:
            rows = [o for o in rows if o.get("status") == status]
        return sorted(rows, key=lambda o: int(o.get("id", 0)))

    def get_order(self, order_id: int) -> dict[str, Any] | None:
        return next((o for o in store.rows(ORDERS) if int(o.get("id", 0)) == int(order_id)), None)

    def list_signatures(self, section_code: str | None = None) -> list[dict[str, Any]]:
        rows = list(store.rows(SIGNATURES))
        if section_code:
            code = self._find_section_row(section_code)
            want = code["section_code"] if code else section_code
            rows = [s for s in rows if s.get("section_code") == want]
        return sorted(rows, key=lambda s: int(s.get("id", 0)))

    def list_release_scopes(self, section_code: str | None = None, order_id: int | None = None) -> list[dict[str, Any]]:
        rows = list(store.rows(RELEASE_SCOPES))
        if section_code:
            code = self._find_section_row(section_code)
            want = code["section_code"] if code else section_code
            rows = [r for r in rows if r.get("section_code") == want]
        if order_id is not None:
            rows = [r for r in rows if int(r.get("order_id", 0)) == int(order_id)]
        return sorted(rows, key=lambda r: int(r.get("id", 0)))

    def trace(self, *, section_code: str | None = None, order_id: int | None = None) -> dict[str, Any]:
        """旧签字与实际放行范围均可单独回查，单据流转事件一并返回。"""
        code = None
        if section_code:
            section = self._find_section_row(section_code)
            code = section["section_code"] if section else section_code
        orders = self.list_orders(section_code=code, )
        if order_id is not None:
            orders = [o for o in orders if int(o.get("id", 0)) == int(order_id)]
        signatures = self.list_signatures(section_code=code)
        release_scopes = self.list_release_scopes(section_code=code, order_id=order_id)
        if order_id is not None:
            signatures = [s for s in signatures if int(s.get("order_id", 0)) == int(order_id)]
        return {
            "ok": True,
            "section_code": code,
            "orders": orders,
            "signatures": signatures,
            "release_scopes": release_scopes,
        }

    def windows_view(self) -> list[dict[str, Any]]:
        orders = store.rows(ORDERS)
        result = []
        for win in store.rows(WINDOWS):
            win_orders = [
                o for o in orders
                if o.get("window_id") == win["window_id"] or o.get("allocated_window_id") == win["window_id"]
            ]
            result.append({
                "window_id": win.get("window_id"),
                "window_name": win.get("窗口名称"),
                "window_date": win.get("window_date"),
                "window_type": win.get("窗口类型"),
                "guidance_capacity": int(win.get("guidance_capacity", 1) or 1),
                "used_slots": int(win.get("used_slots", 0) or 0),
                "status": win.get("status"),
                "note": win.get("附注"),
                "orders": [_brief_order(o) for o in sorted(win_orders, key=lambda o: int(o.get("candidate_seq", 0)))],
            })
        return sorted(result, key=lambda w: str(w.get("window_date", "")))

    def acceptance_overview(self) -> dict[str, Any]:
        """完工验收交接视图：哪段先得有效移交、哪处转到下轮、东幅是否仍限行。"""
        sections = self.sections_view()
        orders = list(store.rows(ORDERS))
        effective = sorted(
            (o for o in orders if o.get("status") == STATUS_HANDED),
            key=lambda o: (int(o.get("signature_id", 0) or 0), str(o.get("signed_at") or "")),
        )
        deferred = [o for o in orders if o.get("status") == STATUS_DEFERRED]
        pending_sign = [o for o in orders if o.get("status") == STATUS_READY]
        checklist = [
            r for r in store.rows(ACCEPT)
            if r.get("清单类型") == "分幅移交交接清单" or str(r.get("验收编号", "")).startswith("ACCE-HO-")
        ]
        first_effective = _brief_order(effective[0]) if effective else None
        restricted = [s for s in sections if s["entry_permission"] != "允许进入"]
        return {
            "ok": True,
            "summary": {
                "section_total": len(sections),
                "released_count": sum(1 for s in sections if s["traffic_status"] == "已放行"),
                "restricted_count": len(restricted),
                "effective_handover_count": len(effective),
                "deferred_count": len(deferred),
                "pending_sign_count": len(pending_sign),
                "first_effective_order": first_effective,
                "deferred_sections": [
                    {"section_code": o.get("section_code"), "section_name": o.get("section_name"),
                     "order_no": o.get("order_no"), "next_window_id": o.get("next_window_id")}
                    for o in sorted(deferred, key=lambda o: int(o.get("candidate_seq", 0)))
                ],
                "restricted_sections": [
                    {"section_code": s["section_code"], "section_name": s["section_name"],
                     "traffic_status": s["traffic_status"], "entry_permission": s["entry_permission"],
                     "reason": s["reason"]}
                    for s in restricted
                ],
            },
            "sections": sections,
            "windows": self.windows_view(),
            "effective_handovers": [_brief_order(o) for o in effective],
            "deferred_orders": [_brief_order(o) for o in sorted(deferred, key=lambda o: int(o.get("candidate_seq", 0)))],
            "pending_sign_orders": [_brief_order(o) for o in pending_sign],
            "checklist": checklist,
        }

    def state_overview(self) -> dict[str, Any]:
        """办理台首屏聚合数据。"""
        return {
            "ok": True,
            "sections": self.sections_view(),
            "findings": list(store.rows(FINDINGS)),
            "windows": self.windows_view(),
            "orders": [_brief_order(o) for o in self.list_orders()],
            "signatures": self.list_signatures(),
            "release_scopes": self.list_release_scopes(),
            "submissions": list(store.rows(SUBMISSIONS)),
            "acceptance": self.acceptance_overview(),
        }


# 进程内单例，供路由与既有 BridgeService 复用
release_service = BridgeReleaseService()
