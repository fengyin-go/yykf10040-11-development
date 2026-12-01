"""现场影像领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

新增“影像归属交接”桥接：当登记 payload 带 I8/补证轮次/补证项链接时，
现场影像入口的新照片提交统一走影像归属领域的权限校验与登记；
补证镜像行的写动作按当前补证权限做只读拦截。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.handover_domain import (
    DomainError,
    handover_domain,
    supplement_context,
)


class PhotoLogService(BaseModuleService):
    MODULE = "photo_log"
    ENTITY = "现场影像"
    OPERATION_TERM = "确认影像"
    ACTION_HOLD = None
    LIST_FIELDS = ["拍摄日期", "拍摄部位", "影像描述", "存储位置", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["拍摄日期", "拍摄部位", "影像描述"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认影像": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # 现场影像入口也可以补传原件收讫联（与专用交接接口写同一套台账，幂等）。
    SLIP_ACTIONS = {"补传收讫联", "补传原联", "同步收讫联", "收讫联入账"}

    def create_entry(
        self, values: dict[str, Any], actor: str | None = None
    ) -> tuple[dict[str, Any] | None, list[str]]:
        # 带补证上下文的提交是“补证照片登记”，权限与归属由交接领域统一裁决。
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
        if action.strip() in self.SLIP_ACTIONS:
            entry = self.get_entry(entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            photo_code = str(entry.get("影像编号") or entry.get("登记编号") or "").strip()
            slip_no = str((values or {}).get("slip_no") or (values or {}).get("原联编号") or "").strip() or None
            try:
                result = handover_domain.post_receipt_slip(
                    actor=actor, photo_code=photo_code, slip_no=slip_no
                )
            except DomainError as exc:
                return None, str(exc)
            return result.get("posting") or {"code": "POST"}, result["message"]
        return super().run_action(entry_id, action, actor, values)

    def _run_action(
        self, entry_id: int, action: str, actor: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is not None:
            try:
                handover_domain.assert_linked_action_allowed(self.MODULE, entry, action, actor)
            except DomainError as exc:
                return None, str(exc)
        return super()._run_action(entry_id, action, actor)
