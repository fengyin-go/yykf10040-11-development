"""影像归属交接与补证权限办理接口。

所有写接口沿用工作台契约：业务拒绝返回 200 + {ok:false,message}，
幂等重送返回 {ok:true,duplicated:true,...}，不产生重复权限/台账/计数。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.schemas import (
    ArchivePayload,
    HandoverCreatePayload,
    PhotoRegisterPayload,
    ReceiptActionPayload,
    SignoffPayload,
    SlipUploadPayload,
    WorkflowResult,
)
from app.services.handover_domain import (
    ACTOR_DIRECTORY,
    DomainError,
    handover_domain,
)

router = APIRouter(prefix="/api/handover", tags=["影像归属交接"])

# 每个写动作对应的主记录键，用于回填 WorkflowResult.record
_PRIMARY_KEY = {
    "photo": "photo",
    "handover": "handover",
    "receive": "receipt",
    "slip": "posting",
    "signoff": "signoff",
    "archive": "archive",
}


def _respond(result: dict[str, Any], primary: str) -> WorkflowResult:
    record = result.get(_PRIMARY_KEY[primary])
    data = {k: v for k, v in result.items() if k not in ("ok", "message", "duplicated")}
    return WorkflowResult(
        ok=bool(result.get("ok", True)),
        message=str(result.get("message", "")),
        duplicated=bool(result.get("duplicated", False)),
        record=record if isinstance(record, dict) else None,
        data=data or None,
    )


def _fail(exc: DomainError) -> WorkflowResult:
    return WorkflowResult(ok=False, message=str(exc))


@router.get("/actors")
def list_actors() -> dict[str, Any]:
    return {"items": ACTOR_DIRECTORY, "total": len(ACTOR_DIRECTORY)}


@router.get("/board")
def board(inspection_no: str = "I8", round_code: str | None = None) -> dict[str, Any]:
    try:
        return handover_domain.board(inspection_no=inspection_no, round_code=round_code)
    except DomainError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/rounds/{round_code}/todo")
def round_todo(round_code: str) -> dict[str, Any]:
    try:
        return handover_domain.round_todo(round_code)
    except DomainError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/items")
def list_items(inspection_no: str = "I8", round_code: str | None = None) -> dict[str, Any]:
    board = handover_domain.board(inspection_no=inspection_no, round_code=round_code)
    return {"items": board["items"], "total": len(board["items"])}


@router.get("/photos")
def list_photos(round_code: str | None = None, item_code: str | None = None,
                uploader: str | None = None) -> dict[str, Any]:
    rows = handover_domain._rows("hd_photo")  # noqa: SLF001 - 只读查询
    if round_code:
        rows = [r for r in rows if r.get("round_code") == round_code]
    if item_code:
        rows = [r for r in rows if r.get("item_code") == item_code]
    if uploader:
        rows = [r for r in rows if uploader in (r.get("uploader_actor"), r.get("uploader_name"))]
    return {"items": rows, "total": len(rows)}


@router.get("/handovers")
def list_handovers(inspection_no: str | None = None, item_code: str | None = None) -> dict[str, Any]:
    rows = handover_domain.list_handovers(inspection_no=inspection_no, item_code=item_code)
    return {"items": rows, "total": len(rows)}


@router.get("/receipts")
def list_receipts(round_code: str | None = None, status: str | None = None) -> dict[str, Any]:
    rows = handover_domain._rows("hd_receipt")  # noqa: SLF001
    if round_code:
        rows = [r for r in rows if r.get("round_code") == round_code]
    if status:
        rows = [r for r in rows if r.get("receipt_status") == status]
    return {"items": rows, "total": len(rows)}


@router.get("/postings")
def list_postings(round_code: str | None = None) -> dict[str, Any]:
    rows = handover_domain._rows("hd_posting")  # noqa: SLF001
    if round_code:
        rows = [r for r in rows if r.get("round_code") == round_code]
    return {"items": rows, "total": len(rows)}


@router.get("/archives")
def list_archives(inspection_no: str | None = None) -> dict[str, Any]:
    rows = handover_domain.list_archives(inspection_no=inspection_no)
    return {"items": rows, "total": len(rows)}


@router.get("/archives/{archive_no}")
def get_archive(archive_no: str) -> dict[str, Any]:
    archive = handover_domain.get_archive(archive_no)
    if archive is None:
        raise HTTPException(status_code=404, detail=f"归档号 {archive_no} 不存在")
    return archive


@router.post("/photos", response_model=WorkflowResult)
def register_photo(payload: PhotoRegisterPayload) -> WorkflowResult:
    try:
        result = handover_domain.register_photo(**payload.model_dump())
    except DomainError as exc:
        return _fail(exc)
    return _respond(result, "photo")


@router.post("/handovers", response_model=WorkflowResult)
def create_handover(payload: HandoverCreatePayload) -> WorkflowResult:
    try:
        result = handover_domain.create_handover(**payload.model_dump())
    except DomainError as exc:
        return _fail(exc)
    return _respond(result, "handover")


@router.post("/receipts/receive", response_model=WorkflowResult)
def receive_original(payload: ReceiptActionPayload) -> WorkflowResult:
    try:
        result = handover_domain.receive_original(**payload.model_dump())
    except DomainError as exc:
        return _fail(exc)
    return _respond(result, "receive")


@router.post("/receipts/slip", response_model=WorkflowResult)
def post_slip(payload: SlipUploadPayload) -> WorkflowResult:
    try:
        result = handover_domain.post_receipt_slip(**payload.model_dump())
    except DomainError as exc:
        return _fail(exc)
    return _respond(result, "slip")


@router.post("/signoff", response_model=WorkflowResult)
def submit_signoff(payload: SignoffPayload) -> WorkflowResult:
    try:
        result = handover_domain.submit_signoff(**payload.model_dump())
    except DomainError as exc:
        return _fail(exc)
    return _respond(result, "signoff")


@router.post("/archive", response_model=WorkflowResult)
def archive_round(payload: ArchivePayload) -> WorkflowResult:
    try:
        result = handover_domain.archive_round(**payload.model_dump())
    except DomainError as exc:
        return _fail(exc)
    return _respond(result, "archive")
