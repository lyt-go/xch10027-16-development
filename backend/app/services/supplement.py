"""站点补采工作单领域服务。

业务闭环（对应「站点水质空缺 → 采样班补采」）：

1. ``scan_gaps`` 按 站点 + 日期 + 时段（上午/下午…）+ 监测项（水温…）筛选水质空缺，
   时段判定见 :mod:`app.services.gap_time`；下午 21℃ 这类异时段记录不会覆盖上午缺口。
2. ``dispatch`` 针对同一个缺口派发工作单；同一缺口只要还有可继续办理的工单，
   重复检索/派发都返回原单（幂等），不会产生第二张待办。
3. 采样班 ``claim`` 领单后，``submit_result`` 凭工单送来补采记录：
   记录写入水质监测模块并被工单采纳，工单关闭，缺口处只以这份采纳值进入水质时间轴。
4. 水质监测普通登记入口（原班迟报）会调用 ``intake_water_record`` 从工单校验能否填缺：
   已有关闭工单且采纳了别的记录时，迟报记录原样保留，但标记「未获采用」并转向
   被采纳的工单与记录，其办理人可以看到转向去向。
5. ``timeline`` 组装时段水质时间轴：每个空缺时段只取本次采纳的那一份记录，
   未获采用的候选记录只在原始记录清单与转向信息中可见。

工单持久化在 SQLite 的 ``supplement_orders`` 表（每条工单一行 JSON 快照），
与 ``modules`` 表里的水质记录可以在同一个事务内更新。
"""
from __future__ import annotations

import json
from contextlib import closing, contextmanager
from datetime import datetime
from typing import Any

from app.services.gap_time import (
    ALL_SLOTS,
    ROUTINE_SLOTS,
    SLOT_ALL_DAY,
    SLOT_MORNING,
    extract_number,
    normalize_date,
    normalize_reading,
    normalize_slot,
    parse_time_point,
    resolve_item,
    slot_matches,
    slot_rank,
    default_timestamp,
)
from app.store import store

ORDER_ENTITY = "站点补采工作单"
STATUS_DISPATCHED = "已派发"
STATUS_CLAIMED = "已领单"
STATUS_CLOSED = "已关闭"
STATUS_CANCELLED = "已取消"
ACTIVE_STATUSES = (STATUS_DISPATCHED, STATUS_CLAIMED)
TERMINAL_STATUSES = (STATUS_CLOSED, STATUS_CANCELLED)

ROLE_SUPPLEMENT = "补采提交"
ROLE_LATE_REPORT = "原班迟报"
DISPOSITION_ADOPTED = "已采纳"
DISPOSITION_REDIRECT = "未获采用-转向"
DISPOSITION_PENDING = "待工单核验"


def _norm(value: Any) -> str:
    return str(value if value is not None else "").strip().casefold()


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


class SupplementService:
    # ── 持久化 ──────────────────────────────────────────────

    @contextmanager
    def _transaction(self):
        """独立写事务：工单表与水质模块表在同一事务内提交。"""
        db = store.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _load_orders(db) -> list[dict[str, Any]]:
        rows = db.execute(
            "SELECT payload FROM supplement_orders ORDER BY id"
        ).fetchall()
        return [json.loads(row[0]) for row in rows]

    @staticmethod
    def _upsert_order(db, order: dict[str, Any]) -> None:
        db.execute(
            "INSERT INTO supplement_orders (id, order_no, payload) VALUES (?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET order_no=excluded.order_no, payload=excluded.payload",
            (order["id"], order["order_no"], json.dumps(order, ensure_ascii=False)),
        )

    def load_orders(self) -> list[dict[str, Any]]:
        active_db = store.active_db()
        if active_db is not None:
            return self._load_orders(active_db)
        with closing(store.connect()) as db:
            return self._load_orders(db)

    def get_order(self, order_id: int) -> dict[str, Any] | None:
        return next((o for o in self.load_orders() if int(o.get("id", 0)) == int(order_id)), None)

    # ── 站点与记录匹配 ───────────────────────────────────────

    def resolve_station(self, token: str) -> dict[str, Any]:
        """把查询入参解析为站点上下文：兼容站点编号、站点名称以及仅出现在水质记录里的站名。"""
        token = str(token or "").strip()
        stations = store.rows("station_register")
        exact_code = [s for s in stations if _norm(s.get("站点编号")) == _norm(token)]
        exact_name = [s for s in stations if _norm(s.get("站点名称")) == _norm(token)]
        contains = [
            s for s in stations
            if token
            and (
                _norm(token) in _norm(s.get("站点编号"))
                or _norm(token) in _norm(s.get("站点名称"))
                or _norm(s.get("站点编号")) in _norm(token)
                or _norm(s.get("站点名称")) in _norm(token)
            )
        ]
        matched = exact_code or exact_name or contains
        primary = matched[0] if matched else None
        aliases: set[str] = {token} if token else set()
        for station in matched:
            for key in ("站点编号", "站点名称"):
                value = str(station.get(key) or "").strip()
                if value:
                    aliases.add(value)
        # 场景里水质记录可能直接用 stat_a61 作为监测站点，而站点登记行用别的名称
        for record in store.rows("water_quality"):
            monitor = str(record.get("监测站点") or "").strip()
            if monitor and token and (
                _norm(token) in _norm(monitor) or _norm(monitor) in _norm(token)
            ):
                aliases.add(monitor)
        return {
            "token": token,
            "station": primary,
            "matched_stations": matched,
            "aliases": sorted(a for a in aliases if a),
        }

    @staticmethod
    def record_matches_station(record: dict[str, Any], aliases: list[str]) -> bool:
        monitor = _norm(record.get("监测站点"))
        if not monitor:
            return False
        for alias in aliases:
            na = _norm(alias)
            if not na:
                continue
            if monitor == na or na in monitor or monitor in na:
                return True
        return False

    def _station_water_rows(self, ctx: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            r for r in store.rows("water_quality")
            if self.record_matches_station(r, ctx["aliases"])
        ]

    @staticmethod
    def _record_effective(record: dict[str, Any], field: str) -> bool:
        """该记录在目标监测项上是否算有效覆盖（未被判定转向的候选不算）。"""
        if not str(record.get(field) or "").strip():
            return False
        link = record.get("gap_link") or {}
        return link.get("adopted") is not False

    def _find_order(
        self,
        orders: list[dict[str, Any]],
        *,
        ctx: dict[str, Any],
        date: str | None,
        slot: str,
        field: str,
        active_only: bool = False,
    ) -> dict[str, Any] | None:
        wanted_aliases = {_norm(a) for a in ctx["aliases"]}
        best = None
        for order in orders:
            if active_only and order.get("status") not in ACTIVE_STATUSES:
                continue
            if order.get("field") != field:
                continue
            if date and order.get("date") and order.get("date") != date:
                continue
            if order.get("slot") != slot and not slot_matches(order.get("slot"), slot):
                continue
            order_aliases = {_norm(a) for a in order.get("aliases", [])} | {
                _norm(order.get("station_token")),
                _norm(order.get("station_code")),
                _norm(order.get("station_name")),
            }
            if wanted_aliases & order_aliases or _norm(ctx["token"]) == _norm(order.get("station_token")):
                best = order
                # 优先返回可继续办理的工单
                if order.get("status") in ACTIVE_STATUSES:
                    return order
        return best

    # ── 缺口筛选 ────────────────────────────────────────────

    def scan_gaps(
        self,
        station: str,
        date: str | None = None,
        slot: str | None = None,
        item: str | None = "水温",
    ) -> dict[str, Any]:
        ctx = self.resolve_station(station)
        item_label, field, unit = resolve_item(item)
        wanted_date = normalize_date(date) if date else None
        wanted_slot = normalize_slot(slot) if slot else None
        if slot and wanted_slot is None:
            # 原始时段写法无法识别时保留原文，避免静默吞掉筛选条件
            wanted_slot = str(slot).strip()

        rows = self._station_water_rows(ctx)
        points: list[tuple[dict[str, Any], str | None, str]] = []
        for record in rows:
            point_date, point_slot = parse_time_point(record.get("监测时间"))
            points.append((record, point_date, point_slot))

        orders = self.load_orders()

        # 确定要评估的 (日期, 时段) 候选集
        candidates: list[tuple[str | None, str]] = []
        if wanted_slot:
            dates = [wanted_date] if wanted_date else sorted({d for _, d, _ in points if d}) or [None]
            for d in dates:
                candidates.append((d, wanted_slot))
        elif wanted_date:
            # 指定日期但未指定时段：按采样班例行双时段（上午/下午）排查，
            # 同时把当天实际出现过的其它时段纳入。
            seen_slots = {s for _, d, s in points if d == wanted_date}
            for s in ROUTINE_SLOTS + [x for x in ALL_SLOTS if x in seen_slots and x not in ROUTINE_SLOTS]:
                candidates.append((wanted_date, s))
        else:
            date_slots: dict[str | None, set[str]] = {}
            for _, d, s in points:
                date_slots.setdefault(d, set()).add(s)
            for d, slots in date_slots.items():
                for s in slots:
                    candidates.append((d, s))
                if d:
                    for routine in ROUTINE_SLOTS:
                        if routine not in slots:
                            candidates.append((d, routine))
            if not candidates:
                candidates.append((wanted_date, wanted_slot or SLOT_MORNING))

        # 去重并按日期/时段排序
        unique_candidates = list(dict.fromkeys(candidates))
        unique_candidates.sort(key=lambda c: (c[0] or "9999", slot_rank(c[1])))

        slot_results: list[dict[str, Any]] = []
        gaps: list[dict[str, Any]] = []
        for cand_date, cand_slot in unique_candidates:
            covering = [
                record for record, d, s in points
                if (cand_date is None or d == cand_date or d is None)
                and slot_matches(s, cand_slot)
                and self._record_effective(record, field)
            ]
            all_in_slot = [
                record for record, d, s in points
                if (cand_date is None or d == cand_date or d is None)
                and slot_matches(s, cand_slot)
                and str(record.get(field) or "").strip()
            ]
            effective = self._pick_effective(all_in_slot)
            order = self._find_order(
                orders, ctx=ctx, date=cand_date, slot=cand_slot, field=field
            )
            is_gap = effective is None
            gap_key = self._gap_key(ctx["token"], cand_date, cand_slot, field)
            result = {
                "gap_key": gap_key,
                "station_token": ctx["token"],
                "station_code": (ctx["station"] or {}).get("站点编号", ctx["token"]),
                "station_name": (ctx["station"] or {}).get("站点名称", ctx["token"]),
                "station_id": (ctx["station"] or {}).get("id"),
                "sea_area": (ctx["station"] or {}).get("所属海域", ""),
                "date": cand_date,
                "slot": cand_slot,
                "item": item_label,
                "field": field,
                "unit": unit,
                "status": "空缺" if is_gap else "已覆盖",
                "effective": self._brief_record(effective, field) if effective else None,
                "records": [self._brief_record(r, field) for r in sorted(all_in_slot, key=lambda r: int(r.get("id", 0)))],
                "active_order": self._order_brief(order) if order and order.get("status") in ACTIVE_STATUSES else None,
                "order": self._order_brief(order) if order else None,
            }
            slot_results.append(result)
            if is_gap:
                gaps.append(result)

        station_info = {
            "token": ctx["token"],
            "resolved": bool(ctx["station"]),
            "station_id": (ctx["station"] or {}).get("id"),
            "station_code": (ctx["station"] or {}).get("站点编号", ""),
            "station_name": (ctx["station"] or {}).get("站点名称", ""),
            "sea_area": (ctx["station"] or {}).get("所属海域", ""),
            "aliases": ctx["aliases"],
            "water_quality_records": len(rows),
        }
        return {
            "ok": True,
            "station": station_info,
            "query": {"date": wanted_date, "slot": wanted_slot, "item": item_label, "field": field},
            "slots": slot_results,
            "gaps": gaps,
            "total_slots": len(slot_results),
            "total_gaps": len(gaps),
            "active_order_count": sum(
                1 for o in orders
                if o.get("status") in ACTIVE_STATUSES
                and o.get("field") == field
                and (not wanted_date or not o.get("date") or o.get("date") == wanted_date)
                and self._order_matches_ctx(o, ctx)
            ),
        }

    @staticmethod
    def _gap_key(token: str, date: str | None, slot: str, field: str) -> str:
        return f"{_norm(token)}|{date or 'unknown-date'}|{slot}|{field}"

    @staticmethod
    def _order_matches_ctx(order: dict[str, Any], ctx: dict[str, Any]) -> bool:
        wanted = {_norm(a) for a in ctx["aliases"]}
        have = {_norm(a) for a in order.get("aliases", [])} | {
            _norm(order.get("station_token")), _norm(order.get("station_code")), _norm(order.get("station_name"))
        }
        return bool(wanted & have)

    @staticmethod
    def _pick_effective(records: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not records:
            return None
        adopted = [r for r in records if (r.get("gap_link") or {}).get("adopted") is True]
        if adopted:
            return sorted(adopted, key=lambda r: int(r.get("id", 0)))[-1]
        ordinary = [r for r in records if not r.get("gap_link")]
        if ordinary:
            return sorted(ordinary, key=lambda r: int(r.get("id", 0)))[-1]
        # 只剩被判定转向的候选时，不把它们当作有效覆盖
        return None

    @staticmethod
    def _brief_record(record: dict[str, Any] | None, field: str = "水温读数") -> dict[str, Any] | None:
        if not record:
            return None
        link = record.get("gap_link") or {}
        return {
            "record_id": record.get("id"),
            "监测站点": record.get("监测站点", ""),
            "监测时间": record.get("监测时间", ""),
            "水温读数": record.get("水温读数", ""),
            "盐度读数": record.get("盐度读数", ""),
            "status": record.get("status", ""),
            "value": record.get(field, "") or record.get("gap_value", ""),
            "gap_link": link,
            "adopted": link.get("adopted"),
            "disposition": link.get("disposition"),
            "redirect_to": link.get("redirect_to"),
            "remark": record.get("备注说明", ""),
        }

    @staticmethod
    def _order_brief(order: dict[str, Any] | None) -> dict[str, Any] | None:
        if not order:
            return None
        return {
            "id": order.get("id"),
            "order_no": order.get("order_no"),
            "status": order.get("status"),
            "station_token": order.get("station_token"),
            "station_code": order.get("station_code"),
            "station_name": order.get("station_name"),
            "date": order.get("date"),
            "slot": order.get("slot"),
            "item": order.get("item"),
            "field": order.get("field"),
            "target_text": order.get("target_text"),
            "assignee": order.get("assignee"),
            "adopted_record_id": order.get("adopted_record_id"),
            "adopted_value": order.get("adopted_value"),
            "created_at": order.get("created_at"),
            "closed_at": order.get("closed_at"),
        }

    # ── 派发（幂等） ─────────────────────────────────────────

    def dispatch(
        self,
        station: str,
        date: str | None = None,
        slot: str | None = None,
        item: str | None = "水温",
        actor: str | None = None,
        reason: str | None = None,
        remark: str | None = None,
    ) -> tuple[dict[str, Any], bool, str]:
        """返回 (工单, 是否复用了已有工单, 消息)。"""
        ctx = self.resolve_station(station)
        item_label, field, unit = resolve_item(item)
        gap_date = normalize_date(date) if date else None
        gap_slot = normalize_slot(slot) if slot else None
        if not gap_slot:
            gap_slot = str(slot or SLOT_MORNING).strip() or SLOT_MORNING
        if not gap_date:
            # 未给日期时用今天，保证工单指向明确的缺失时段
            gap_date = _today()

        with self._transaction() as db:
            orders = self._load_orders(db)
            existing = self._find_order(
                orders, ctx=ctx, date=gap_date, slot=gap_slot, field=field
            )
            if existing is not None:
                duplicated = True
                if existing.get("status") in ACTIVE_STATUSES:
                    message = (
                        f"同一缺口已有可继续办理的{ORDER_ENTITY} {existing['order_no']}"
                        f"（{existing['status']}，领单人：{existing.get('assignee') or '待领单'}），"
                        "已返回原单，未重复派发"
                    )
                elif existing.get("status") == STATUS_CLOSED:
                    message = (
                        f"该缺口已由{ORDER_ENTITY} {existing['order_no']} 关闭并采纳记录 "
                        f"#{existing.get('adopted_record_id')}（{existing.get('adopted_value')}），无需重复派单"
                    )
                else:
                    message = f"同一缺口已有{ORDER_ENTITY} {existing['order_no']}（{existing['status']}），已返回原单"
                return existing, duplicated, message

            new_id = max((int(o.get("id", 0)) for o in orders), default=0) + 1
            now = _now()
            station_row = ctx["station"] or {}
            target_text = f"{ctx['token']}｜{gap_date} {gap_slot}｜{item_label}"
            order = {
                "id": new_id,
                "order_no": f"BC{gap_date.replace('-', '')}-{new_id:04d}",
                "entity": ORDER_ENTITY,
                "status": STATUS_DISPATCHED,
                "pending": True,
                "abnormal": False,
                "station_token": ctx["token"],
                "station_id": station_row.get("id"),
                "station_code": station_row.get("站点编号", ctx["token"]),
                "station_name": station_row.get("站点名称", ctx["token"]),
                "sea_area": station_row.get("所属海域", ""),
                "aliases": ctx["aliases"],
                "date": gap_date,
                "slot": gap_slot,
                "item": item_label,
                "field": field,
                "unit": unit,
                "target_text": target_text,
                "reason": reason or f"水质缺项筛选：{target_text} 缺失，需采样班补采",
                "actor": actor or "站点登记台",
                "assignee": None,
                "assignee_role": "采样班",
                "created_at": now,
                "dispatched_at": now,
                "claimed_at": None,
                "closed_at": None,
                "adopted_record_id": None,
                "adopted_value": None,
                "records": [],
                "events": [
                    {"at": now, "type": "派发", "actor": actor or "站点登记台",
                     "detail": f"按缺项筛选派发{ORDER_ENTITY}，目标：{target_text}"}
                ],
                "remark": remark or "",
            }
            self._upsert_order(db, order)
            return order, False, f"{ORDER_ENTITY} {order['order_no']} 已派发，目标：{target_text}"

    # ── 查询 ────────────────────────────────────────────────

    def list_orders(
        self,
        status: str | None = None,
        station: str | None = None,
        assignee: str | None = None,
        page: int = 1,
        size: int = 50,
    ) -> tuple[list[dict[str, Any]], int]:
        orders = self.load_orders()
        if status:
            orders = [o for o in orders if o.get("status") == status]
        if station:
            ctx = self.resolve_station(station)
            orders = [o for o in orders if self._order_matches_ctx(o, ctx)]
        if assignee:
            key = _norm(assignee)
            orders = [o for o in orders if key in _norm(o.get("assignee"))]
        orders.sort(key=lambda o: int(o.get("id", 0)), reverse=True)
        total = len(orders)
        start = (page - 1) * size
        return orders[start:start + size], total

    def active_order_count_for_station(self, station_token: str) -> int:
        ctx = self.resolve_station(station_token)
        return sum(
            1 for o in self.load_orders()
            if o.get("status") in ACTIVE_STATUSES and self._order_matches_ctx(o, ctx)
        )

    # ── 领单 ────────────────────────────────────────────────

    def claim(self, order_id: int, assignee: str, actor: str | None = None) -> tuple[dict[str, Any] | None, str, bool]:
        """返回 (工单, 消息, 是否业务成功)。重复领同一张单按幂等成功处理。"""
        assignee = str(assignee or "").strip() or "补采人"
        with self._transaction() as db:
            orders = self._load_orders(db)
            order = next((o for o in orders if int(o.get("id", 0)) == int(order_id)), None)
            if order is None:
                return None, f"{ORDER_ENTITY} {order_id} 不存在", False
            if order.get("status") == STATUS_CLOSED:
                return order, f"工单 {order['order_no']} 已关闭，不能再领单", False
            if order.get("status") == STATUS_CANCELLED:
                return order, f"工单 {order['order_no']} 已取消，不能领单", False
            if order.get("status") == STATUS_CLAIMED:
                if _norm(order.get("assignee")) == _norm(assignee):
                    return order, f"工单 {order['order_no']} 已由 {assignee} 领取（幂等返回原单）", True
                return order, f"工单 {order['order_no']} 已由 {order.get('assignee')} 领取，不能重复领单", False
            now = _now()
            order["status"] = STATUS_CLAIMED
            order["pending"] = True
            order["assignee"] = assignee
            order["claimed_at"] = now
            order.setdefault("events", []).append(
                {"at": now, "type": "领单", "actor": actor or assignee,
                 "detail": f"采样班 {assignee} 领取工单，凭单开展 {order['target_text']} 补采"}
            )
            self._upsert_order(db, order)
            return order, f"{assignee} 已领取工单 {order['order_no']}，请按指定站、时段、监测项完成补采", True

    # ── 凭单提交补采记录并采纳关闭 ────────────────────────────

    def submit_result(
        self,
        order_id: int,
        values: dict[str, Any],
        reporter: str | None = None,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str, bool]:
        """返回 (工单, 水质记录, 消息, 是否业务成功)。"""
        with self._transaction() as db:
            orders = self._load_orders(db)
            order = next((o for o in orders if int(o.get("id", 0)) == int(order_id)), None)
            if order is None:
                return None, None, f"{ORDER_ENTITY} {order_id} 不存在", False
            if order.get("status") == STATUS_CLOSED:
                return order, None, f"工单 {order['order_no']} 已关闭并采纳 {order.get('adopted_value')}，不能重复提交", False
            if order.get("status") == STATUS_CANCELLED:
                return order, None, f"工单 {order['order_no']} 已取消", False
            if order.get("status") != STATUS_CLAIMED:
                return order, None, f"工单 {order['order_no']} 尚未领单，请采样班先领单再送补采记录", False

            wq_rows = store.read(db, "water_quality")
            record = self._build_supplement_record(order, wq_rows, values, reporter, remark)
            wq_rows.append(record)

            now = _now()
            reporter_name = str(reporter or order.get("assignee") or "补采人").strip()
            adopted_value = record.get(order["field"], "")

            # 先把此前到达、挂在工单上的其它候选记录（如原班迟报）判定为未采用并转向
            for ref in order.setdefault("records", []):
                if ref.get("adopted") is None and ref.get("record_id") is not None:
                    old_record = next(
                        (r for r in wq_rows if int(r.get("id", 0)) == int(ref["record_id"])), None
                    )
                    redirect = {
                        "order_id": order["id"],
                        "order_no": order["order_no"],
                        "record_id": record["id"],
                        "value": adopted_value,
                        "adopted_by": "站点补采工作单",
                        "at": now,
                    }
                    ref["adopted"] = False
                    ref["disposition"] = DISPOSITION_REDIRECT
                    ref["redirect_to"] = redirect
                    if old_record is not None:
                        link = old_record.setdefault("gap_link", {})
                        link.update({
                            "adopted": False,
                            "disposition": DISPOSITION_REDIRECT,
                            "redirect_to": redirect,
                            "order_id": order["id"],
                            "order_no": order["order_no"],
                        })
                        old_record["gap_disposition"] = DISPOSITION_REDIRECT
                        old_record["redirect_to"] = redirect

            order["records"].append({
                "record_id": record["id"],
                "role": ROLE_SUPPLEMENT,
                "adopted": True,
                "value": adopted_value,
                "field": order["field"],
                "reporter": reporter_name,
                "submitted_at": now,
                "source": "站点补采工作单提交",
            })
            order["status"] = STATUS_CLOSED
            order["pending"] = False
            order["closed_at"] = now
            order["adopted_record_id"] = record["id"]
            order["adopted_value"] = adopted_value
            order.setdefault("events", []).append({
                "at": now,
                "type": "提交补采并采纳",
                "actor": reporter_name,
                "detail": (
                    f"送来补采记录 #{record['id']}（{order['item']}={adopted_value}），"
                    f"与缺口 {order['target_text']} 校验一致，采纳并回填空缺，工单关闭"
                ),
            })
            if remark:
                order["remark"] = (order.get("remark") or "") + f"；提交备注：{remark}"
            # 水质记录（含新补采记录与被改判转向的候选记录）在所有内存变更完成后一次性落库
            db.execute(
                "UPDATE modules SET records=? WHERE name='water_quality'",
                (json.dumps(wq_rows, ensure_ascii=False),),
            )
            self._upsert_order(db, order)
            return order, record, (
                f"补采记录 #{record['id']}（{order['item']} {adopted_value}）已凭工单 {order['order_no']} "
                "校验采纳，缺口已回填，工作单关闭"
            ), True

    def _build_supplement_record(
        self,
        order: dict[str, Any],
        wq_rows: list[dict[str, Any]],
        values: dict[str, Any],
        reporter: str | None,
        remark: str | None,
    ) -> dict[str, Any]:
        next_id = max((int(r.get("id", 0)) for r in wq_rows), default=0) + 1
        field = order["field"]
        # 兼容多种键名：标准字段名、监测项别名、temperature 等英文键、裸 value
        alias_to_field: dict[str, str] = {}
        for label, (fld, _unit) in {
            "水温": ("水温读数", "℃"), "温度": ("水温读数", "℃"), "水温读数": ("水温读数", "℃"),
            "temperature": ("水温读数", "℃"), "water_temp": ("水温读数", "℃"),
            "盐度": ("盐度读数", "psu"), "盐度读数": ("盐度读数", "psu"), "salinity": ("盐度读数", "psu"),
            "溶解氧": ("溶解氧", "mg/L"), "溶氧": ("溶解氧", "mg/L"), "do": ("溶解氧", "mg/L"),
            "ph": ("pH值", ""), "ph值": ("pH值", ""), "pH值": ("pH值", ""),
            "浊度": ("浊度", "NTU"), "turbidity": ("浊度", "NTU"),
        }.items():
            alias_to_field[_norm(label)] = fld

        incoming: dict[str, Any] = {}
        for key, raw in (values or {}).items():
            if raw is None or str(raw).strip() == "":
                continue
            target_field = alias_to_field.get(_norm(key), key if key in (
                "监测站点", "水温读数", "盐度读数", "溶解氧", "pH值", "浊度", "监测时间", "备注说明"
            ) else None)
            if target_field:
                incoming[target_field] = raw

        # 目标监测项缺省时，接受 value/reading/读数 这类通用键
        if field not in incoming:
            for generic_key in ("value", "reading", "读数", "监测值", "result"):
                if generic_key in (values or {}) and str(values[generic_key]).strip():
                    incoming[field] = values[generic_key]
                    break

        record: dict[str, Any] = {
            "id": next_id,
            "status": "已采集",
            "pending": False,
            "abnormal": False,
            "监测站点": order["station_token"],
            "水温读数": "",
            "盐度读数": "",
            "溶解氧": "",
            "pH值": "",
            "浊度": "",
            "监测时间": incoming.get("监测时间") or default_timestamp(order["date"], order["slot"]),
            "备注说明": "",
        }
        for fld in ("水温读数", "盐度读数", "溶解氧", "pH值", "浊度"):
            if fld in incoming:
                record[fld] = normalize_reading(incoming[fld], fld) if fld != "pH值" else str(incoming[fld]).strip()
        if not record[field]:
            # 工单目标项必须有值，否则视为无效补采（调用方一般会先校验；这里兜底）
            record[field] = normalize_reading(incoming.get(field, ""), field)

        notes = [f"凭站点补采工作单 {order['order_no']} 补采（{order['target_text']}）"]
        reporter_name = str(reporter or order.get("assignee") or "").strip()
        if reporter_name:
            notes.append(f"补采人：{reporter_name}")
        if remark:
            notes.append(str(remark))
        if incoming.get("备注说明"):
            notes.append(str(incoming["备注说明"]))
        record["备注说明"] = "；".join(notes)

        now = _now()
        record["source"] = "站点补采工作单"
        record["supplement_order_id"] = order["id"]
        record["supplement_order_no"] = order["order_no"]
        record["gap_key"] = order["target_text"]
        record["gap_date"] = order["date"]
        record["gap_slot"] = order["slot"]
        record["gap_item"] = order["item"]
        record["adopted_for_gap"] = True
        record["gap_link"] = {
            "role": ROLE_SUPPLEMENT,
            "adopted": True,
            "disposition": DISPOSITION_ADOPTED,
            "order_id": order["id"],
            "order_no": order["order_no"],
            "reporter": reporter_name,
            "submitted_at": now,
            "can_fill": True,
            "target": order["target_text"],
        }
        return record

    # ── 水质监测登记入口的工单校验（原班迟报等普通记录） ──────

    def intake_water_record(self, entry: dict[str, Any]) -> None:
        """水质记录落库时校验它能否填上某个补采缺口，并回写工单/记录的采纳与转向信息。

        在 ``WaterQualityService.create_entry`` 的 ``store.edit`` 事务内调用，
        复用同一连接写工单表，保证记录与工单标注一起提交。
        """
        monitor = str(entry.get("监测站点") or "").strip()
        if not monitor:
            return
        ctx = self.resolve_station(monitor)
        entry_date, entry_slot = parse_time_point(entry.get("监测时间"))
        now = _now()
        db = store.active_db()
        own_tx = db is None
        if own_tx:
            db = store.connect()
            db.execute("BEGIN IMMEDIATE")
        try:
            orders = self._load_orders(db)
            touched: list[dict[str, Any]] = []
            for field in ("水温读数", "盐度读数", "溶解氧", "pH值", "浊度"):
                value = str(entry.get(field) or "").strip()
                if not value:
                    continue
                for order in orders:
                    if order.get("field") != field:
                        continue
                    if not self._order_matches_ctx(order, ctx):
                        continue
                    if entry_date and order.get("date") and entry_date != order["date"]:
                        continue
                    if not slot_matches(entry_slot, order.get("slot")):
                        continue
                    self._apply_intake_match(db, order, entry, field, value, now)
                    touched.append(order)
            for order in touched:
                self._upsert_order(db, order)
            if own_tx:
                db.commit()
        except Exception:
            if own_tx:
                db.rollback()
            raise
        finally:
            if own_tx:
                db.close()

    def _apply_intake_match(
        self, db, order: dict[str, Any], entry: dict[str, Any], field: str, value: str, now: str
    ) -> None:
        record_id = entry.get("id")
        base_link = {
            "role": ROLE_LATE_REPORT,
            "order_id": order["id"],
            "order_no": order["order_no"],
            "submitted_at": now,
            "record_value": value,
            "target": order.get("target_text"),
        }
        if order.get("status") in ACTIVE_STATUSES:
            # 缺口仍在工单办理中：记录作为候选挂单，不自动采纳、不关闭工单
            entry["gap_link"] = {**base_link, "adopted": None, "disposition": DISPOSITION_PENDING,
                                 "can_fill": True,
                                 "note": "已关联补采工作单，等待工单办理时判定采纳"}
            entry["gap_disposition"] = DISPOSITION_PENDING
            order.setdefault("records", []).append({
                "record_id": record_id,
                "role": ROLE_LATE_REPORT,
                "adopted": None,
                "value": value,
                "field": field,
                "reporter": str(entry.get("登记人") or entry.get("备注说明") or "原班"),
                "submitted_at": now,
                "source": "水质监测登记（迟报）",
            })
            order.setdefault("events", []).append({
                "at": now, "type": "水质记录到达校验", "actor": "水质监测",
                "detail": f"记录 #{record_id}（{order['item']}={value}）匹配工单 {order['order_no']} 的缺口时段，"
                          "作为候选记录挂单，不改变工单办理状态",
            })
            return

        if order.get("status") == STATUS_CLOSED and order.get("adopted_record_id") is not None:
            redirect = {
                "order_id": order["id"],
                "order_no": order["order_no"],
                "record_id": order["adopted_record_id"],
                "value": order.get("adopted_value"),
                "adopted_by": "站点补采工作单",
                "at": now,
            }
            entry["gap_link"] = {**base_link, "adopted": False,
                                 "disposition": DISPOSITION_REDIRECT, "redirect_to": redirect}
            entry["gap_disposition"] = DISPOSITION_REDIRECT
            entry["redirect_to"] = redirect
            order.setdefault("records", []).append({
                "record_id": record_id,
                "role": ROLE_LATE_REPORT,
                "adopted": False,
                "value": value,
                "field": field,
                "reporter": str(entry.get("登记人") or "原班"),
                "submitted_at": now,
                "source": "水质监测登记（原班迟报）",
                "disposition": DISPOSITION_REDIRECT,
                "redirect_to": redirect,
            })
            order.setdefault("events", []).append({
                "at": now, "type": "迟报记录转向", "actor": "水质监测",
                "detail": f"原班迟报记录 #{record_id}（{order['item']}={value}）到达时，缺口已由工单 "
                          f"{order['order_no']} 采纳记录 #{order['adopted_record_id']}"
                          f"（{order.get('adopted_value')}）填补；该记录保留为原始记录，办理人可查看转向去向",
            })

    # ── 水质时间轴（只计采纳值） ────────────────────────────

    def timeline(
        self, station: str, date: str | None = None, item: str | None = "水温"
    ) -> dict[str, Any]:
        ctx = self.resolve_station(station)
        item_label, field, unit = resolve_item(item)
        wanted_date = normalize_date(date) if date else None
        rows = self._station_water_rows(ctx)
        points = []
        for record in rows:
            d, s = parse_time_point(record.get("监测时间"))
            if wanted_date and d and d != wanted_date:
                continue
            if wanted_date and not d:
                # 无日期记录在指定日期视图下不纳入，避免错时段混入
                continue
            points.append((record, d or wanted_date, s))

        # 分组键：(date, slot)
        groups: dict[tuple[str | None, str], list[dict[str, Any]]] = {}
        for record, d, s in points:
            if not str(record.get(field) or "").strip():
                continue
            groups.setdefault((d, s), []).append(record)

        # 指定日期时保证例行时段骨架可见
        group_keys = set(groups.keys())
        if wanted_date:
            for routine in ROUTINE_SLOTS:
                group_keys.add((wanted_date, routine))
        ordered_keys = sorted(group_keys, key=lambda k: (k[0] or "9999", slot_rank(k[1])))

        slots_out = []
        series: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        orders = self.load_orders()
        for key_date, slot in ordered_keys:
            records = groups.get((key_date, slot), [])
            effective = self._pick_effective(records)
            order = self._find_order(orders, ctx=ctx, date=key_date, slot=slot, field=field)
            raw_briefs = [self._brief_record(r, field) for r in sorted(records, key=lambda r: int(r.get("id", 0)))]
            slot_entry = {
                "date": key_date,
                "slot": slot,
                "label": f"{key_date or '日期未知'} {slot}",
                "item": item_label,
                "field": field,
                "unit": unit,
                "value": effective.get(field, "") if effective else None,
                "numeric": extract_number(effective.get(field)) if effective else None,
                "record_id": effective.get("id") if effective else None,
                "adopted": bool((effective.get("gap_link") or {}).get("adopted") is True) if effective else False,
                "source": (
                    f"补采工作单 {order['order_no']}" if effective and (effective.get("gap_link") or {}).get("adopted")
                    else ("水质监测记录" if effective else "空缺")
                ),
                "order_no": order.get("order_no") if order else None,
                "order_status": order.get("status") if order else None,
                "gap_filled": effective is not None,
                "raw_records": raw_briefs,
            }
            slots_out.append(slot_entry)
            if effective is not None:
                series.append({
                    "date": key_date, "slot": slot, "label": slot_entry["label"],
                    "value": slot_entry["numeric"], "raw_value": slot_entry["value"],
                    "record_id": effective.get("id"), "adopted": slot_entry["adopted"],
                })
            for r in records:
                link = r.get("gap_link") or {}
                if link.get("adopted") is False:
                    excluded.append(self._brief_record(r, field))

        return {
            "ok": True,
            "station": ctx["token"],
            "station_code": (ctx["station"] or {}).get("站点编号", ctx["token"]),
            "station_name": (ctx["station"] or {}).get("站点名称", ctx["token"]),
            "date": wanted_date,
            "item": item_label,
            "field": field,
            "unit": unit,
            "slots": slots_out,
            "series": series,
            "excluded_records": excluded,
            "note": "时间轴每个时段只采用被采纳的那一份记录；未获采用的迟报/候选记录保留在原始记录中并标注转向去向。",
        }


supplement_service = SupplementService()
