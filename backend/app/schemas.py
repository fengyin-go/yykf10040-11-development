"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None
    # 当前办理人身份（档案员/监理A/监理B/影像收件台）；也可用 X-Actor 头传递。
    actor: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    actor: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)


# ---- 影像归属交接 / 补证权限办理 ----
class WorkflowResult(BaseModel):
    ok: bool
    message: str
    duplicated: bool = False
    record: dict[str, Any] | None = None
    data: dict[str, Any] | None = None


class PhotoRegisterPayload(BaseModel):
    actor: str | None = None
    item_code: str
    inspection_no: str = "I8"
    round_code: str | None = None
    code: str | None = None
    kind: str = "原件"
    description: str = ""
    file_ref: str = ""
    file_registration: str | None = None
    shot_date: str | None = None


class HandoverCreatePayload(BaseModel):
    actor: str | None = None
    item_code: str
    to_actor: str
    inspection_no: str = "I8"
    round_code: str | None = None
    from_actor: str | None = None
    reason: str = ""


class ReceiptActionPayload(BaseModel):
    actor: str | None = None
    photo_code: str | None = None
    receipt_code: str | None = None
    seal_no: str | None = None


class SlipUploadPayload(BaseModel):
    actor: str | None = None
    photo_code: str | None = None
    receipt_code: str | None = None
    slip_no: str | None = None
    slip_ref: str = ""


class SignoffPayload(BaseModel):
    actor: str | None = None
    inspection_no: str = "I8"
    round_code: str | None = None
    note: str = ""


class ArchivePayload(BaseModel):
    actor: str | None = None
    inspection_no: str = "I8"
    round_code: str | None = None
    archive_no: str | None = None
