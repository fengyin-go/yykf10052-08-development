"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import service_for
from app.services.channel import ChannelService

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/channel_handover/pending", response_model=list[dict])
def pending_handovers(channel: str = Query(default="")) -> list[dict[str, Any]]:
    """通道待审清单：由通道接班签认生成、尚未复核的班次。"""
    return ChannelService.pending_handovers(channel)


@router.get("/channel_handover/{channel_id}/detail", response_model=dict)
def handover_detail(channel_id: str, shift: str | None = Query(default=None)) -> dict[str, Any]:
    """已办班次详情：采用的检修轮次、原验收依据与签认记录。"""
    detail = ChannelService.shift_detail(channel_id, shift)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"通道 {channel_id} 没有已办班次")
    return detail


@router.get("/channel_handover/{channel_id}/signoff", response_model=dict)
def handover_signoff(channel_id: str, shift: str | None = Query(default=None)) -> dict[str, Any]:
    """已办班次的签认追溯：原验收读数与采用检修轮次。"""
    detail = ChannelService.shift_detail(channel_id, shift)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"通道 {channel_id} 没有已办班次")
    return {
        "班次": detail.get("班次"),
        "采用检修轮次": detail.get("采用检修轮次"),
        "原验收读数": detail.get("原验收读数"),
        "原验收依据": detail.get("原验收依据"),
    }


@router.post("/channel/{entry_id}/handover", response_model=ActionResult)
def channel_handover(entry_id: int, payload: EntryPayload) -> ActionResult:
    """签名通道的接班接口：凭通道接班签认启办当班。"""
    service = require_service("channel")
    entry, message = service.run_action(entry_id, "接班", payload.values)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    entry, message = service.run_action(
        entry_id, payload.action.strip(), payload.values)
    return ActionResult(ok=entry is not None, message=message, entry=entry)

