"""水质监测领域服务：链接站点登记和营养盐监测，为赤潮预警提供水质基础数据。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.cross_module import CrossModule
from app.store import store


class WaterQualityService(BaseModuleService):
    MODULE = "water_quality"
    ENTITY = "水质数据"
    OPERATION_TERM = "采集数据"
    ACTION_HOLD = None
    LIST_FIELDS = ["监测站点", "水温读数", "盐度读数", "溶解氧", "pH值", "浊度", "监测时间", "备注说明"]
    REQUIRED_FIELDS = ["监测站点", "水温读数", "盐度读数"]
    STATUS_ORDER = ["待采集", "已采集", "已上传", "异常数据"]
    ACTION_RULES = {"采集数据": "已采集", "上传数据": "已上传", "标记异常": "异常数据"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict):
        """登记水质记录时，同步从站点补采工作单校验能否填上缺口。

        校验在同一个 ``store.edit('water_quality')`` 事务内完成：记录落库的同时
        回写工单候选/采纳/转向信息，保证两边状态一致。
        入参键名兼容「水温/温度/temperature」等监测项别名，避免不同调用方
        因键名差异被必填校验拦下。
        """
        values = self._normalize_field_aliases(values or {})
        with store.edit(self.MODULE):
            entry, missing = self._create_entry(values)
            if missing:
                return None, missing
            from app.services.supplement import supplement_service

            supplement_service.intake_water_record(entry)
            return entry, []

    @staticmethod
    def _normalize_field_aliases(values: dict) -> dict:
        """把常见别名键归一到 LIST_FIELDS 的标准字段名（标准键优先，不覆盖）。"""
        alias_map = {
            "水温": "水温读数", "水温值": "水温读数", "温度": "水温读数",
            "水温温度": "水温读数", "temperature": "水温读数", "water_temp": "水温读数",
            "盐度": "盐度读数", "salinity": "盐度读数",
            "溶解氧": "溶解氧", "溶氧": "溶解氧", "do": "溶解氧",
            "ph": "pH值", "ph值": "pH值", "酸碱度": "pH值",
            "浊度": "浊度", "turbidity": "浊度",
            "站点": "监测站点", "监测站": "监测站点", "station": "监测站点",
            "时间": "监测时间", "采样时间": "监测时间", "监测日期": "监测时间",
        }
        normalized = dict(values)
        for raw_key, value in values.items():
            target = alias_map.get(str(raw_key).strip().casefold().replace(" ", ""))
            if target and target not in normalized and str(value or "").strip():
                normalized[target] = value
        return normalized

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(filters=filters, keyword=keyword, status=status, page=page, size=size)
        for item in items:
            station_name = item.get("监测站点", "")
            nutrients = CrossModule.nutrients_by_station(store, station_name)
            stations = [s for s in CrossModule.stations(store) if s.get("站点名称") == station_name
                        or s.get("站点编号") == station_name]
            item["_link_nutrient"] = len(nutrients)
            item["_link_station"] = stations[0].get("status", "未知") if stations else "未登记"
            item["_station_active"] = any(s.get("status") == "运行中" for s in stations)
            link = item.get("gap_link") or {}
            if link:
                if link.get("adopted") is True:
                    item["_link_补采去向"] = f"已采纳→{link.get('order_no')}"
                elif link.get("adopted") is False:
                    redirect = link.get("redirect_to") or {}
                    item["_link_补采去向"] = (
                        f"未采用→转向{redirect.get('order_no') or link.get('order_no')}"
                        f" 记录#{redirect.get('record_id')}({redirect.get('value') or ''})"
                    )
                else:
                    item["_link_补采去向"] = f"候选挂单→{link.get('order_no')}"
        return items, total

    def cross_module_snapshot(self) -> dict:
        rows = store.rows(self.MODULE)
        all_stations = CrossModule.stations(store, active_only=True)
        quality_dist = {}
        for s in all_stations:
            name = s.get("站点名称", "")
            quality_dist[name] = len(CrossModule.water_quality_by_station(store, name))
        return {
            "total_quality": len(rows),
            "stations_with_data": sum(1 for v in quality_dist.values() if v > 0),
            "station_breakdown": quality_dist,
        }

    def _on_status_change(self, entry_id: int, action: str, target: str) -> None:
        if target == "异常数据":
            entry = store.find(self.MODULE, entry_id)
            if entry:
                station = entry.get("监测站点", "")
                nutrients = CrossModule.nutrients_by_station(store, station)
                for n in nutrients:
                    if n.get("status") not in ("超标预警",):
                        n["status"] = "超标预警"
                        n["abnormal"] = True