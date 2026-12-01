"""工序验收领域服务：验收确认前检查前置工序（材料/砼/钢筋），整改联动回写。

补证场景桥接：
- 带补证上下文的新照片提交（“从工序验收直接提交新照片”）走影像归属领域，
  按补证项当前权限裁决，旧监理移交后提交按越权拒绝；
- 动作「补证签认 / 提交签认 / 签认」委派给交接领域的本轮签认；
- 补证镜像/链接行的普通写动作同样受只读权限约束。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.handover_domain import (
    DomainError,
    handover_domain,
    supplement_context,
)
from app.store import store

SIGNOFF_ACTIONS = {"补证签认", "提交签认", "签认"}


class InspectionService(BaseModuleService):
    MODULE = "inspection"
    ENTITY = "工序验收"
    OPERATION_TERM = "确认验收"
    LIST_FIELDS = ["工序名称", "验收日期", "验收结果", "验收人员", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["工序名称", "验收日期", "验收结果"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认验收": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def create_entry(
        self, values: dict[str, Any], actor: str | None = None
    ) -> tuple[dict[str, Any] | None, list[str]]:
        if supplement_context(values) is not None:
            result = handover_domain.submit_from_generic(self.MODULE, values, actor)
            return result["photo"], []
        return super().create_entry(values, actor)

    def run_action(
        self,
        entry_id: int,
        action: str,
        actor: str | None = None,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        # 本轮补证签认需要写 hd_signoff 等集合，必须在通用验收事务之外委派，
        # 避免跨集合嵌套写事务；按工序行的登记编号（如 I8）定位补证轮次。
        if action.strip() in SIGNOFF_ACTIONS:
            entry = self.get_entry(entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            inspection_no = str(entry.get("登记编号") or entry.get("工序名称") or "").strip()
            try:
                result = handover_domain.submit_signoff(
                    actor=actor, inspection_no=inspection_no,
                    note=str((values or {}).get("note") or ""),
                )
            except DomainError as exc:
                return None, str(exc)
            return result.get("signoff") or {"code": "SIGN"}, result["message"]
        return super().run_action(entry_id, action, actor, values)

    def _check_preconditions(self, entry: dict[str, Any]) -> tuple[bool, str]:
        """确认验收前检查：该施工部位的材料是否已进场确认、砼浇筑是否完成。"""
        site = entry.get("施工部位") or entry.get("验收部位") or entry.get("工序名称", "")
        issues = []
        # 材料进场检查
        in_rows = store.rows("material_in")
        if not any(
            r.get("status") == "已确认"
            for r in in_rows
        ):
            issues.append("暂无已确认进场材料")
        # 砼浇筑检查
        concrete_rows = store.rows("concrete")
        concrete_done = any(
            r.get("status") == "已确认" and site in str(r.get("浇筑部位", ""))
            for r in concrete_rows
        )
        if not concrete_done:
            issues.append("该部位砼浇筑未确认")
        # 钢筋验收检查
        rebar_rows = store.rows("rebar")
        rebar_done = any(
            r.get("status") == "已确认"
            for r in rebar_rows
        )
        if issues:
            return False, "；".join(issues)
        return True, "前置检查通过"

    def _run_action(
        self, entry_id: int, action: str, actor: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        # 补证链接行：移交后旧监理只读。
        try:
            handover_domain.assert_linked_action_allowed(self.MODULE, entry, action, actor)
        except DomainError as exc:
            return None, str(exc)
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if target == "已确认":
            ok, msg = self._check_preconditions(entry)
            if not ok:
                return None, f"前置条件不满足：{msg}"
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"
