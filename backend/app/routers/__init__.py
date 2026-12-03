"""业务路由汇总：固定前缀的领域路由必须先于通用资源路由注册，
否则 /api/analysis/...、/api/supplement/... 会被 /api/{module}/{entry_id} 抢先匹配。

ROUTERS 直接是可 include 的 APIRouter 列表（含补采模块的主路由与顶层别名路由）。
"""
from __future__ import annotations

from app.routers import supplement, analysis, stats, resource

ROUTERS = [
    supplement.router,
    supplement.alias_router,
    analysis.router,
    stats.router,
    resource.router,
]
