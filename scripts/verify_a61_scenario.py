#!/usr/bin/env python3
"""stat_a61 上午水温缺项 → 重复派发幂等 → 领单 → 补采20℃ → 原班迟报19℃ →
工单关闭后双记录可见、时间轴只采纳20℃、下午21℃不受影响 的端到端验收脚本。

仅用标准库，可对任意已启动的后端运行：
    python3 verify_a61_scenario.py --base-url http://127.0.0.1:8000
退出码 0 表示全部断言通过。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

PASS = 0
FAIL = 0


def call(base: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    url = base.rstrip("/") + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"_raw": raw}


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        print(f"  ❌ {name} {detail}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--date", default="2026-12-03")
    args = parser.parse_args()
    base = args.base_url
    date = args.date
    print(f"== 对 {base} 执行 stat_a61 补采验收场景（日期 {date}） ==")

    # 0. 健康检查 + 路由顺序修复回归
    status, health = call(base, "GET", "/api/health")
    check("健康检查 200 且模块数 18", status == 200 and health.get("modules") == 18, str(health))
    status, dash = call(base, "GET", "/api/analysis/dashboard")
    check("固定前缀分析路由未被通用路由抢占（/api/analysis/dashboard=200）", status == 200 and dash.get("system"), f"status={status}")

    # 1. 查上午水温缺项
    print("\n[1] 筛选 stat_a61 上午水温缺项")
    status, gaps = call(base, "GET", f"/api/supplement/gaps?station=stat_a61&date={date}&slot=%E4%B8%8A%E5%8D%88&item=%E6%B0%B4%E6%B8%A9")
    check("缺口接口 200", status == 200, str(gaps)[:300])
    morning = next((s for s in gaps.get("slots", []) if s.get("slot") == "上午"), None)
    check("上午时段被识别为空缺", morning is not None and morning.get("status") == "空缺", json.dumps(morning, ensure_ascii=False)[:400])
    check("缺口定位到水温字段", morning and morning.get("field") == "水温读数", str(morning and morning.get("field")))

    status, day = call(base, "GET", f"/api/supplement/gaps?station=stat_a61&date={date}&item=%E6%B0%B4%E6%B8%A9")
    afternoon = next((s for s in day.get("slots", []) if s.get("slot") == "下午"), None)
    check("下午时段已覆盖且采用 21℃（种子记录）",
          afternoon is not None and afternoon.get("status") == "已覆盖"
          and str(afternoon.get("effective", {}).get("水温读数")) == "21℃",
          json.dumps(afternoon, ensure_ascii=False)[:400])
    check("上午缺口不会被下午 21℃ 覆盖",
          any(s.get("slot") == "上午" and s.get("status") == "空缺" for s in day.get("slots", [])),
          json.dumps(day.get("slots"), ensure_ascii=False)[:500])

    # 2. 派发 + 重复派发（幂等）
    print("\n[2] 派发补采工作单并重复派发一次")
    dispatch_body = {"station": "stat_a61", "date": date, "slot": "上午", "item": "水温", "actor": "站点登记台"}
    status, d1 = call(base, "POST", "/api/supplement/orders", dispatch_body)
    check("首次派发 ok", status == 200 and d1.get("ok") and d1.get("order"), str(d1)[:400])
    order1 = d1.get("order") or {}
    oid = order1.get("id")
    order_no = order1.get("order_no")
    check("工单目标精确对准 stat_a61/上午/水温",
          order1.get("station_token") == "stat_a61" and order1.get("date") == date
          and order1.get("slot") == "上午" and order1.get("field") == "水温读数",
          json.dumps(order1, ensure_ascii=False)[:400])
    check("工单初始状态为已派发", order1.get("status") == "已派发", order1.get("status"))

    status, d2 = call(base, "POST", "/api/supplement/orders", dispatch_body)
    order2 = d2.get("order") or {}
    check("重复派发返回同一工单（幂等）",
          d2.get("ok") and d2.get("duplicated") is True and order2.get("id") == oid
          and order2.get("order_no") == order_no,
          f"first={oid}/{order_no} second={order2.get('id')}/{order2.get('order_no')} dup={d2.get('duplicated')}")

    status, lst = call(base, "GET", "/api/supplement/orders?station=stat_a61&size=200")
    morning_orders = [o for o in lst.get("items", []) if o.get("date") == date and o.get("slot") == "上午" and o.get("field") == "水温读数"]
    check("工单清单中同一缺口只有一张工单", lst.get("total") == len(morning_orders) == 1,
          f"total={lst.get('total')} morning_orders={len(morning_orders)}")

    # 3. 补采人领单
    print("\n[3] 补采人领单")
    status, claim = call(base, "POST", f"/api/supplement/orders/{oid}/claim", {"assignee": "补采人"})
    check("领单成功且状态=已领单、领单人=补采人",
          claim.get("ok") and claim.get("order", {}).get("status") == "已领单"
          and claim.get("order", {}).get("assignee") == "补采人", str(claim)[:400])
    status, claim2 = call(base, "POST", f"/api/supplement/orders/{oid}/claim", {"assignee": "补采人"})
    check("同一补采人重复领单幂等", claim2.get("ok") and claim2.get("order", {}).get("id") == oid, str(claim2)[:200])

    # 4. 已领单的人发补采 20 度（裸数值，验证单位归一）
    print("\n[4] 凭单提交补采记录 20（裸值 20 → 20℃）")
    submit_body = {"values": {"水温读数": "20", "盐度读数": "32.1psu", "溶解氧": "7.3mg/L",
                              "pH值": "8.08", "浊度": "2.4NTU"},
                   "reporter": "补采人"}
    status, sub = call(base, "POST", f"/api/supplement/orders/{oid}/submit", submit_body)
    check("补采提交 ok", sub.get("ok"), str(sub)[:500])
    order_after = sub.get("order") or {}
    rec20 = sub.get("record") or {}
    rid20 = rec20.get("id")
    check("补采记录写入水质模块且水温归一为 20℃",
          rec20.get("水温读数") == "20℃" and rec20.get("监测站点") == "stat_a61",
          json.dumps(rec20, ensure_ascii=False)[:400])
    check("工单关闭并采纳 20℃",
          order_after.get("status") == "已关闭" and order_after.get("adopted_record_id") == rid20
          and order_after.get("adopted_value") == "20℃",
          json.dumps({k: order_after.get(k) for k in ("status", "adopted_record_id", "adopted_value")}, ensure_ascii=False))

    # 5. 同一时段原班迟报 19 度（走普通水质登记入口，由工单校验）
    print("\n[5] 原班迟报同窗 19℃（POST /api/water_quality）")
    late_body = {"values": {
        "监测站点": "stat_a61", "水温读数": "19℃", "盐度读数": "31.7psu",
        "溶解氧": "6.9mg/L", "pH值": "8.02", "浊度": "3.1NTU",
        "监测时间": f"{date} 09:00", "备注说明": "原班上午水温19度，此前未上传，现迟报"}}
    status, late = call(base, "POST", "/api/water_quality", late_body)
    check("迟报记录登记成功", late.get("ok") and late.get("entry"), str(late)[:500])
    rec19 = late.get("entry") or {}
    rid19 = rec19.get("id")
    check("迟报记录经工单校验后标记未采用并转向 20 记录",
          (rec19.get("gap_link") or {}).get("adopted") is False
          and (rec19.get("redirect_to") or {}).get("record_id") == rid20
          and (rec19.get("redirect_to") or {}).get("value") == "20℃",
          json.dumps(rec19.get("gap_link"), ensure_ascii=False)[:500])

    # 6. 打开原补采单核对两份记录
    print("\n[6] 打开原补采单核对两份原始记录与采纳/转向")
    status, od = call(base, "GET", f"/api/supplement/orders/{oid}")
    check("工单详情 200", status == 200 and od.get("id") == oid, f"status={status}")
    rec_refs = od.get("records", [])
    ref20 = next((r for r in rec_refs if r.get("record_id") == rid20), None)
    ref19 = next((r for r in rec_refs if r.get("record_id") == rid19), None)
    check("工单保留补采20记录且标记采纳", ref20 and ref20.get("adopted") is True and ref20.get("value") == "20℃",
          json.dumps(rec_refs, ensure_ascii=False)[:600])
    check("工单保留原班19记录且标记未采用、转向到20",
          ref19 and ref19.get("adopted") is False
          and (ref19.get("redirect_to") or {}).get("record_id") == rid20,
          json.dumps(ref19, ensure_ascii=False)[:500])
    check("工单事件流包含派发/领单/采纳关闭/迟报转向",
          {e.get("type") for e in od.get("events", [])} >= {"派发", "领单", "提交补采并采纳", "迟报记录转向"},
          json.dumps([e.get("type") for e in od.get("events", [])], ensure_ascii=False))

    # 工单关闭后再次派发同一缺口：仍只返回这一张单
    status, d3 = call(base, "POST", "/api/supplement/orders", dispatch_body)
    check("关闭后再次派发仍返回原工单（不产生新单）",
          d3.get("order", {}).get("id") == oid and d3.get("duplicated") is True, str(d3)[:300])
    status, lst2 = call(base, "GET", "/api/supplement/orders?station=stat_a61&size=200")
    check("工单总数仍为 1（全生命周期唯一）", lst2.get("total") == 1, f"total={lst2.get('total')}")

    # 7. 水质时间轴核对实际采用值
    print("\n[7] 水质时间轴核对")
    status, tl = call(base, "GET", f"/api/supplement/timeline?station=stat_a61&date={date}&item=%E6%B0%B4%E6%B8%A9")
    check("时间轴接口 200", status == 200, str(tl)[:300])
    am = next((s for s in tl.get("slots", []) if s.get("slot") == "上午"), None)
    pm = next((s for s in tl.get("slots", []) if s.get("slot") == "下午"), None)
    check("上午空缺处只采用补采 20℃（record=%s）" % rid20,
          am and am.get("value") == "20℃" and am.get("numeric") == 20.0
          and am.get("record_id") == rid20 and am.get("adopted") is True,
          json.dumps(am, ensure_ascii=False)[:500])
    am_ids = {r.get("record_id") for r in (am or {}).get("raw_records", [])}
    check("上午原始记录清单同时保留 20 与 19 两份", {rid20, rid19} <= am_ids, f"raw ids={am_ids}")
    series_morning = [p for p in tl.get("series", []) if p.get("slot") == "上午"]
    check("时间轴序列上午只有一个点且为 20（19 不计入）",
          len(series_morning) == 1 and series_morning[0].get("value") == 20.0
          and series_morning[0].get("record_id") == rid20,
          json.dumps(series_morning, ensure_ascii=False))
    excluded_ids = {r.get("record_id") for r in tl.get("excluded_records", [])}
    check("未采用的 19 出现在排除/转向清单", rid19 in excluded_ids, f"excluded={excluded_ids}")
    check("下午 21℃ 不受补采/迟报影响",
          pm and pm.get("value") == "21℃" and pm.get("numeric") == 21.0
          and pm.get("record_id") == 8 and pm.get("adopted") is False,
          json.dumps(pm, ensure_ascii=False)[:400])
    series_pm = [p for p in tl.get("series", []) if p.get("slot") == "下午"]
    check("时间轴下午序列仍为 21", len(series_pm) == 1 and series_pm[0].get("value") == 21.0,
          json.dumps(series_pm, ensure_ascii=False))

    # 8. 水质监测列表里两份原记录都在，且 19 的办理人能看到转向
    print("\n[8] 水质监测列表双记录与转向可见性")
    status, wq = call(base, "GET", "/api/water_quality?" + urllib.parse.urlencode({"监测站点": "stat_a61", "size": 200}))
    items = wq.get("items", [])
    ids = {r.get("id") for r in items}
    check("水质列表仍能看到三份 stat_a61 记录（下午21 + 补采20 + 迟报19）",
          {8, rid20, rid19} <= ids, f"ids={sorted(ids)}")
    row19 = next((r for r in items if r.get("id") == rid19), None)
    link_tag = (row19 or {}).get("_link_补采去向", "")
    check("19 记录行展示转向工单与对应采用记录",
          "转向" in link_tag and str(rid20) in link_tag and order_no in link_tag,
          f"_link_补采去向={link_tag!r}")
    row20 = next((r for r in items if r.get("id") == rid20), None)
    check("20 记录行展示已采纳去向", "已采纳" in (row20 or {}).get("_link_补采去向", ""),
          str((row20 or {}).get("_link_补采去向")))

    # 9. 站点登记列表能看到 stat_a61 且带补采工单链接
    status, st = call(base, "GET", "/api/station_register?%s" % urllib.parse.urlencode({"站点编号": "stat_a61", "size": 200}))
    st_items = st.get("items", [])
    check("站点登记按编号查到 stat_a61", any(s.get("站点编号") == "stat_a61" for s in st_items),
          json.dumps([(s.get("id"), s.get("站点编号")) for s in st_items], ensure_ascii=False))

    # 10. 交错顺序鲁棒性：另一虚拟站，原班记录先到（候选挂单），补采后提交时改判转向
    print("\n[10] 交错时序：迟报先到挂单 → 补采提交时采纳20、迟报19转（站 stat_b62）")
    b_body = {"station": "stat_b62", "date": date, "slot": "上午", "item": "水温"}
    _, bd = call(base, "POST", "/api/supplement/orders", b_body)
    bid = bd["order"]["id"]
    call(base, "POST", f"/api/supplement/orders/{bid}/claim", {"assignee": "采样班-老李"})
    _, late_b = call(base, "POST", "/api/water_quality", {"values": {
        "监测站点": "stat_b62", "水温读数": "19℃", "盐度读数": "30.0psu",
        "监测时间": f"{date} 上午", "备注说明": "原班先报19"}})
    brid19 = late_b["entry"]["id"]
    _, sub_b = call(base, "POST", f"/api/supplement/orders/{bid}/submit",
                    {"values": {"水温读数": "20℃"}, "reporter": "补采人-小王"})
    bord = sub_b["order"]
    brid20 = sub_b["record"]["id"]
    check("交错场景工单关闭采纳20", bord["status"] == "已关闭" and bord["adopted_record_id"] == brid20
          and bord["adopted_value"] == "20℃", str(bord.get("adopted_value")))
    _, tl_b = call(base, "GET", "/api/supplement/timeline?" + urllib.parse.urlencode(
        {"station": "stat_b62", "date": date, "item": "水温"}))
    am_b = next(s for s in tl_b["slots"] if s["slot"] == "上午")
    check("交错场景时间轴上午=20 且19被排除转向",
          am_b["value"] == "20℃" and am_b["record_id"] == brid20
          and any(r.get("record_id") == brid19 and r.get("adopted") is False for r in am_b["raw_records"]),
          json.dumps(am_b, ensure_ascii=False)[:500])

    print(f"\n== 验收结果：{PASS} 通过 / {FAIL} 失败 ==")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
