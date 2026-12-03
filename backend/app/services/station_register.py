"""站点登记领域服务：站点是监测网络核心，链接水质/营养盐/海流/海气/设备/赤潮。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.cross_module import CrossModule
from app.store import store


class StationRegisterService(BaseModuleService):
    MODULE = "station_register"
    ENTITY = "监测站点"
    OPERATION_TERM = "确认建站"
    ACTION_HOLD = None
    LIST_FIELDS = ["站点编号", "站点名称", "所属海域", "经纬坐标", "站点类型", "建站日期", "登记人", "备注说明"]
    REQUIRED_FIELDS = ["站点编号", "站点名称", "所属海域"]
    STATUS_ORDER = ["待建站", "已建站", "运行中", "已停用"]
    ACTION_RULES = {"确认建站": "已建站", "启用站点": "运行中", "停用站点": "已停用"}
    NEGATIVE_ACTIONS = ["停用站点"]

    def cross_module_snapshot(self) -> dict:
        return CrossModule.station_dashboard(store)

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(filters=filters, keyword=keyword, status=status, page=page, size=size)
        from app.services.supplement import supplement_service

        for item in items:
            name = item.get("站点名称", "")
            code = item.get("站点编号", "")
            quality = CrossModule.water_quality_by_station(store, name)
            # 水质记录也可能直接用站点编号关联（如 stat_a61），按编号再补一次
            quality_codes = CrossModule.water_quality_by_station(store, code) if code else []
            seen_ids = {q.get("id") for q in quality}
            quality = quality + [q for q in quality_codes if q.get("id") not in seen_ids]
            nutrient = CrossModule.nutrients_by_station(store, name)
            area = item.get("所属海域", "")
            redtide = CrossModule.red_tide_alerts_by_sea(store, area)
            item["_link_quality"] = len(quality)
            item["_link_nutrient"] = len(nutrient)
            item["_link_redtide"] = len(redtide)
            token = code or name
            active_orders = supplement_service.active_order_count_for_station(token)
            item["_link_补采工单"] = f"{active_orders}张待办" if active_orders else "无待办"
        return items, total