"""站点补采工作单接口：缺项筛选、幂等派发、领单、凭单提交、工单详情与缺口时间轴。

这些固定前缀路由必须在通用资源路由 ``/api/{module}/{entry_id}`` 之前注册，
否则 ``/api/supplement/orders`` 会被通用路由当作 entry_id 解析（int 校验失败 422）。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.gap_time import ALL_SLOTS, ROUTINE_SLOTS, resolve_item
from app.services.supplement import (
    STATUS_CLAIMED,
    STATUS_CLOSED,
    STATUS_DISPATCHED,
    supplement_service,
)

router = APIRouter(prefix="/api/supplement", tags=["站点补采工作单"])


class DispatchPayload(BaseModel):
    station: str = Field(..., description="站点编号或站点名称，如 stat_a61")
    date: str | None = Field(default=None, description="缺失日期 YYYY-MM-DD")
    slot: str | None = Field(default=None, description="缺失时段：上午/中午/下午/晚间")
    item: str | None = Field(default="水温", description="监测项：水温/盐度/溶解氧/pH/浊度")
    actor: str | None = None
    reason: str | None = None
    remark: str | None = None


class ClaimPayload(BaseModel):
    assignee: str = Field(default="补采人", description="领单的补采人/采样班")
    actor: str | None = None


class SubmitPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    reporter: str | None = None
    remark: str | None = None
    model_config = {"extra": "allow"}


def _result(ok: bool, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": ok, "message": message, **extra}


@router.get("/meta")
def supplement_meta() -> dict[str, Any]:
    """前端筛选器选项与工单状态字典。"""
    items = [resolve_item(label) for label in ["水温", "盐度", "溶解氧", "pH", "浊度"]]
    return {
        "slots": ALL_SLOTS,
        "routine_slots": ROUTINE_SLOTS,
        "items": [{"label": label, "field": field, "unit": unit} for label, field, unit in items],
        "statuses": [STATUS_DISPATCHED, STATUS_CLAIMED, STATUS_CLOSED, "已取消"],
        "workflow": ["缺项筛选", "派发工作单", "采样班领单", "凭单提交补采记录", "校验采纳并关闭", "时间轴回填"],
    }


@router.get("/gaps")
def query_gaps(
    station: str = Query(..., description="站点编号/名称，如 stat_a61"),
    date: str | None = Query(default=None, description="日期 YYYY-MM-DD"),
    slot: str | None = Query(default=None, description="时段：上午/下午…"),
    item: str = Query(default="水温", description="监测项"),
) -> dict[str, Any]:
    """按站点+日期+时段+监测项筛选水质空缺；返回每个时段的覆盖情况与关联工单。"""
    return supplement_service.scan_gaps(station, date=date, slot=slot, item=item)


@router.post("/orders")
def dispatch_order(payload: DispatchPayload) -> dict[str, Any]:
    """从缺项筛选结果派发补采工作单；同一缺口重复派发只返回同一张可继续办理的工单。"""
    order, duplicated, message = supplement_service.dispatch(
        station=payload.station,
        date=payload.date,
        slot=payload.slot,
        item=payload.item,
        actor=payload.actor,
        reason=payload.reason,
        remark=payload.remark,
    )
    return _result(True, message, order=order, duplicated=duplicated)


@router.get("/orders")
def list_orders(
    status: str | None = Query(default=None),
    station: str | None = Query(default=None),
    assignee: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """补采工作单清单（采样班工作台）。"""
    items, total = supplement_service.list_orders(
        status=status, station=station, assignee=assignee, page=page, size=size
    )
    return {"items": items, "total": total, "page": page, "size": size}


@router.get("/orders/{order_id}")
def get_order(order_id: int) -> dict[str, Any]:
    order = supplement_service.get_order(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail=f"站点补采工作单 {order_id} 不存在")
    return order


@router.post("/orders/{order_id}/claim")
def claim_order(order_id: int, payload: ClaimPayload) -> dict[str, Any]:
    """采样班领单：工单进入「已领单」并登记补采人。"""
    order, message, ok = supplement_service.claim(order_id, payload.assignee, payload.actor)
    if order is None:
        raise HTTPException(status_code=404, detail=message)
    return _result(ok, message, order=order)


@router.post("/orders/{order_id}/submit")
def submit_order_record(order_id: int, payload: SubmitPayload) -> dict[str, Any]:
    """已领单的补采人凭工单送来记录；校验目标缺口后采纳、写水质记录并关闭工单。"""
    values = dict(payload.values)
    # 兼容把读数等字段直接放在请求顶层的调用方式
    for key, value in payload.model_dump(exclude={"values", "reporter", "remark"}).items():
        if value is not None and str(value).strip() != "":
            values.setdefault(key, value)
    order, record, message, ok = supplement_service.submit_result(
        order_id, values, reporter=payload.reporter, remark=payload.remark
    )
    if order is None:
        raise HTTPException(status_code=404, detail=message)
    return _result(ok, message, order=order, record=record)


@router.get("/timeline")
def gap_timeline(
    station: str = Query(..., description="站点编号/名称"),
    date: str | None = Query(default=None, description="日期 YYYY-MM-DD；不传则返回全部时段轴"),
    item: str = Query(default="水温", description="监测项"),
) -> dict[str, Any]:
    """水质时间轴：每个缺口时段只统计本次被采纳的那份记录，未采用记录标注转向去向。"""
    return supplement_service.timeline(station, date=date, item=item)


# ── 顶层别名路由：兼容按业务对象命名的调用习惯（/api/station-gaps、/api/supplement-orders）──
# 与上面的 /api/supplement/* 契约完全等价，复用同一组视图函数。
alias_router = APIRouter(tags=["站点补采工作单-别名"])

alias_router.add_api_route("/api/station-gaps", query_gaps, methods=["GET"])
alias_router.add_api_route("/api/gap-timeline", gap_timeline, methods=["GET"])
alias_router.add_api_route("/api/supplement-orders", list_orders, methods=["GET"])
alias_router.add_api_route("/api/supplement-orders", dispatch_order, methods=["POST"])
alias_router.add_api_route("/api/supplement-orders/{order_id}", get_order, methods=["GET"])
alias_router.add_api_route(
    "/api/supplement-orders/{order_id}/claim", claim_order, methods=["POST"]
)
alias_router.add_api_route(
    "/api/supplement-orders/{order_id}/submit", submit_order_record, methods=["POST"]
)
