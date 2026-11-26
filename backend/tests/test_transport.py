"""Feature 4：回收运输交接链测试。

覆盖：两种合规排法（到厂时间/包件归属/车辆占用）、待复检包不得搭车、
普通厢车禁运、出车前四项复核缺一不发码、车牌/厂状态变更作废旧许可、
改道区域与窗口判断、赶不上时释放容量+通知改约、事故、厂方拒收、退回再验、
已出库包退回的预约释放与承运端有效性。
"""
from tests.conftest import (
    ADMIN,
    DISPATCH,
    GATE,
    PLANT,
    RECEIVER,
    WAREHOUSE,
    h,
)

PLANT_CODE = "PLANT-GY"


# ---------- 辅助 ----------

def _driver_id(client, license_no="DRV-HAZ-001"):
    meta = client.get("/api/transport/meta", headers=h(ADMIN)).json()
    return next(d["id"] for d in meta["drivers"] if d["license_no"] == license_no)


def _vehicle_id(client, code):
    meta = client.get("/api/transport/meta", headers=h(ADMIN)).json()
    return next(v["id"] for v in meta["vehicles"] if v["code"] == code)


def _book(client, serials, arrival="13:20", day="当日"):
    r = client.post("/api/transport/appointments", headers=h(DISPATCH), json={
        "plant_code": PLANT_CODE, "pack_serials": serials,
        "planned_arrival": arrival, "service_day": day})
    assert r.status_code == 200, r.text
    return r.json()["appointment"]


def _dispatch(client, appt_id, vehicle, driver="HAZ", depart="13:00", mode="single"):
    driver_id = None if driver is None else _driver_id(
        client, "DRV-HAZ-001" if driver == "HAZ" else driver)
    r = client.post("/api/transport/dispatches", headers=h(DISPATCH), json={
        "appointment_id": appt_id, "vehicle_code": vehicle,
        "driver_id": driver_id, "depart_time": depart, "mode": mode})
    assert r.status_code == 200, r.text
    return r.json()["dispatch"]


def _seal(client, did, serial, comp, **kw):
    body = {"dispatch_id": did, "serial_no": serial, "compartment_code": comp}
    body.update(kw)
    return client.post("/api/transport/dispatches/seal-pack",
                       headers=h(WAREHOUSE), json=body)


def _issue(client, did):
    return client.post("/api/transport/gate-passes", headers=h(GATE),
                       json={"dispatch_id": did})


def _built_single(client, serial="RCP-1", vehicle="VEH-S1", arrival="13:20", depart="13:00"):
    appt = _book(client, [serial], arrival=arrival)
    d = _dispatch(client, appt["id"], vehicle, depart=depart)
    assert _seal(client, d["id"], serial, "C1").status_code == 200
    return appt, d


def _built_dual(client, serials=("RCP-1", "RCP-2")):
    appt = _book(client, list(serials), arrival="13:30")
    d = _dispatch(client, appt["id"], "VEH-D1", depart="13:10", mode="dual_split")
    assert _seal(client, d["id"], serials[0], "C1").status_code == 200
    assert _seal(client, d["id"], serials[1], "C2").status_code == 200
    return appt, d


def _exit(client, did):
    gp = _issue(client, did)
    assert gp.status_code == 200, gp.text
    code = gp.json()["gate_pass"]["code"]
    ex = client.post("/api/transport/gate/verify-exit", headers=h(GATE),
                     json={"code": code})
    assert ex.status_code == 200, ex.text
    return code, ex.json()["dispatch"]


# ---------- 种子与逐包资格 ----------

def test_seed_master_data_and_pack_eligibility(client):
    meta = client.get("/api/transport/meta", headers=h(DISPATCH)).json()
    assert {p["code"] for p in meta["plants"]} == {PLANT_CODE}
    plant = meta["plants"][0]
    assert plant["receive_deadline"] == "14:00" and plant["daily_capacity"] == 2
    assert plant["travel_minutes"] == 20
    kinds = {v["code"]: v["kind"] for v in meta["vehicles"]}
    assert kinds == {"VEH-S1": "single", "VEH-S2": "single",
                     "VEH-D1": "dual", "VEH-BOX": "box"}

    elig = {r["serial_no"]: r for r in
            client.get("/api/transport/eligible-packs", headers=h(DISPATCH)).json()}
    assert elig["RCP-1"]["eligible"] and elig["RCP-2"]["eligible"]
    assert elig["RCP-3"]["eligible"] is False
    assert any("复检" in x or "绝缘" in x for x in elig["RCP-3"]["reasons"])


# ---------- 两种合规排法验收 ----------

def test_arrangement_two_single_arrival_attribution_occupancy(client):
    r = client.post("/api/transport/arrangements/verify", headers=h(DISPATCH),
                    json={"mode": "two_single"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["checks"]["compliant_arrangement"] is True
    assert data["totals"] == {"vehicle_count": 2, "trip_count": 2,
                              "pack_count": 2, "compartments_used": 2}
    by_pack = {}
    for trip in data["trips"]:
        assert trip["depart_time"] == "13:00"
        assert trip["arrival_time"] == "13:20"      # 20 分钟车程
        assert trip["arrives_before_deadline"] is True
        assert trip["occupancy"]["packs"] == 1
        a = trip["assignments"][0]
        by_pack[a["pack_serial"]] = (trip["plate_no"], a["compartment"])
    # 包件归属：一车一包、均在 C1
    assert set(by_pack) == {"RCP-1", "RCP-2"}
    assert all(comp == "C1" for _, comp in by_pack.values())
    assert len({plate for plate, _ in by_pack.values()}) == 2  # 两辆车


def test_arrangement_dual_split_arrival_attribution_occupancy(client):
    r = client.post("/api/transport/arrangements/verify", headers=h(DISPATCH),
                    json={"mode": "dual_split"})
    data = r.json()
    assert data["checks"]["compliant_arrangement"] is True
    assert data["totals"]["vehicle_count"] == 1 and data["totals"]["trip_count"] == 1
    trip = data["trips"][0]
    assert trip["depart_time"] == "13:10"
    assert trip["arrival_time"] == "13:30"
    assert trip["arrives_before_deadline"] is True
    assert trip["occupancy"] == {"packs": 2, "compartments_used": 2,
                                 "compartments_total": 2}
    comp = {a["pack_serial"]: a["compartment"] for a in trip["assignments"]}
    assert comp == {"RCP-1": "C1", "RCP-2": "C2"}  # 两包分舱
    # 护栏：普通厢车不可、RCP-3 不可搭车
    assert data["guardrails"]["ordinary_box_truck_allowed"] is False
    assert data["guardrails"]["ride_along_eligible"] is False


# ---------- 预约窗口与容量 ----------

def test_appointment_window_and_capacity(client):
    # 晚于 14:00 不可约
    r = client.post("/api/transport/appointments", headers=h(DISPATCH), json={
        "pack_serials": ["RCP-1"], "planned_arrival": "14:20"})
    assert r.status_code == 409 and r.json()["code"] == "outside_receive_window"

    _book(client, ["RCP-1"])
    _book(client, ["RCP-2"])  # 容量 2 占满
    r = client.post("/api/transport/appointments", headers=h(DISPATCH), json={
        "pack_serials": ["RCP-3"], "planned_arrival": "13:00"})
    assert r.status_code == 409 and r.json()["code"] == "capacity_exceeded"


# ---------- 普通厢车禁运 ----------

def test_ordinary_box_truck_forbidden(client):
    appt = _book(client, ["RCP-1"])
    r = client.post("/api/transport/dispatches", headers=h(DISPATCH), json={
        "appointment_id": appt["id"], "vehicle_code": "VEH-BOX",
        "driver_id": _driver_id(client), "depart_time": "13:00"})
    assert r.status_code == 409
    assert r.json()["code"] == "ordinary_vehicle_forbidden"


# ---------- 舱位规则 ----------

def test_single_truck_rejects_unknown_compartment(client):
    appt = _book(client, ["RCP-1"])
    d = _dispatch(client, appt["id"], "VEH-S1")
    r = _seal(client, d["id"], "RCP-1", "C2")  # 单舱车没有 C2
    assert r.status_code == 409 and r.json()["code"] == "invalid_compartment"


def test_dual_truck_one_pack_per_compartment(client):
    _, d = _built_dual(client)  # RCP-1→C1, RCP-2→C2
    # 试图把另一包塞进已占用的 C1 -> 隔舱占用拒绝
    r = _seal(client, d["id"], "RCP-2", "C1")
    assert r.status_code == 409 and r.json()["code"] == "compartment_occupied"


# ---------- 待复检包不能搭同车合格包放行 ----------

def test_pending_reinspect_pack_cannot_ride_along(client):
    appt = _book(client, ["RCP-1", "RCP-3"], arrival="13:30")
    d = _dispatch(client, appt["id"], "VEH-D1", depart="13:10", mode="dual_split")
    assert _seal(client, d["id"], "RCP-1", "C1").status_code == 200
    r3 = _seal(client, d["id"], "RCP-3", "C2")
    assert r3.status_code == 200 and r3.json()["eligibility_ok"] is False

    pre = client.post("/api/transport/dispatches/precheck", headers=h(GATE),
                      json={"dispatch_id": d["id"]}).json()
    assert pre["checklist"]["all_ok"] is False
    assert pre["checklist"]["checks"]["approval_list"] is False
    assert any("RCP-3" in b for b in pre["checklist"]["blockers"])

    r = _issue(client, d["id"])
    assert r.status_code == 409
    assert r.json()["code"] == "departure_checklist_incomplete"
    assert "RCP-3" in r.json()["message"]


# ---------- 出车前四项复核：少一项不发码 ----------

def test_missing_driver_or_no_hazmat_blocks_gate_code(client):
    appt = _book(client, ["RCP-1"])
    d = _dispatch(client, appt["id"], "VEH-S1", driver=None)
    assert _seal(client, d["id"], "RCP-1", "C1").status_code == 200
    r = _issue(client, d["id"])
    assert r.status_code == 409 and "司机" in r.json()["message"]

    appt2 = _book(client, ["RCP-2"])
    d2 = _dispatch(client, appt2["id"], "VEH-S2", driver="DRV-NOHAZ")
    assert _seal(client, d2["id"], "RCP-2", "C1").status_code == 200
    r2 = _issue(client, d2["id"])
    assert r2.status_code == 409 and "危品" in r2.json()["message"]


def test_expired_hazmat_and_bad_packaging_block_gate_code(client):
    appt = _book(client, ["RCP-1"])
    d = _dispatch(client, appt["id"], "VEH-S1", driver="DRV-EXP")
    assert _seal(client, d["id"], "RCP-1", "C1").status_code == 200
    assert _issue(client, d["id"]).status_code == 409

    appt2 = _book(client, ["RCP-2"])
    d2 = _dispatch(client, appt2["id"], "VEH-S2")
    assert _seal(client, d2["id"], "RCP-2", "C1",
                 packaging_ok=False, packaging_note="外包装变形").status_code == 200
    r = _issue(client, d2["id"])
    assert r.status_code == 409 and "包装" in r.json()["message"]


# ---------- 完整合规链路：单车 → 出厂 → 到厂接收 ----------

def test_single_truck_full_chain_exit_arrive_accept(client):
    _, d = _built_single(client)
    code, exited = _exit(client, d["id"])
    assert exited["status"] == "in_transit"
    assert exited["latest_gate_pass"]["status"] == "used"

    packs = {p["serial_no"]: p for p in
             client.get("/api/receiving/packs", headers=h(ADMIN)).json()}
    assert packs["RCP-1"]["status"] == "outbound"

    ar = client.post("/api/transport/dispatches/arrive", headers=h(PLANT),
                     json={"dispatch_id": d["id"]})
    assert ar.status_code == 200, ar.text
    dec = client.post("/api/transport/dispatches/plant-decision", headers=h(PLANT), json={
        "dispatch_id": d["id"], "receiver_name": "厂收货",
        "decisions": [{"serial_no": "RCP-1", "action": "accepted"}]})
    assert dec.status_code == 200 and dec.json()["accepted"] == ["RCP-1"]
    assert dec.json()["dispatch"]["status"] == "received"


# ---------- 双车两种排法都可实际执行，容量恰好 2 ----------

def test_two_single_live_dispatches_use_two_vehicles(client):
    _, d1 = _built_single(client, "RCP-1", "VEH-S1")
    _, d2 = _built_single(client, "RCP-2", "VEH-S2")
    _exit(client, d1["id"])
    _exit(client, d2["id"])
    board = client.get("/api/transport/carrier-board", headers=h(DISPATCH)).json()
    plates = {b["plate_no"] for b in board if b["status"] == "in_transit"}
    assert len(plates) == 2
    cap = client.get("/api/transport/meta", headers=h(DISPATCH)).json()["plants"][0]["capacity_today"]
    assert cap["remaining"] == 0 and cap["holding"] == 2


# ---------- 换牌：旧许可失效，重新复核换发后可出厂 ----------

def test_plate_change_invalidates_old_pass_and_reissue(client):
    _, d = _built_dual(client)
    old = _issue(client, d["id"]).json()["gate_pass"]["code"]

    vid = _vehicle_id(client, "VEH-D1")
    ch = client.post(f"/api/transport/vehicles/{vid}/change-plate", headers=h(DISPATCH),
                     json={"new_plate": "临A-TEST99"})
    assert ch.status_code == 200 and ch.json()["invalidated_passes"] == 1

    # 旧码已失效，门岗拒绝
    ex = client.post("/api/transport/gate/verify-exit", headers=h(GATE),
                     json={"code": old})
    assert ex.status_code == 409 and ex.json()["code"] == "gate_pass_invalid"

    # 存在换牌通知
    notes = client.get("/api/transport/notifications", headers=h(DISPATCH)).json()
    assert any(n["kind"] == "plate_changed" for n in notes)

    # 用新车牌重新签发并出厂成功
    new = _issue(client, d["id"])
    assert new.status_code == 200, new.text
    assert new.json()["gate_pass"]["plate_snapshot"] == "临A-TEST99"
    assert client.post("/api/transport/gate/verify-exit", headers=h(GATE),
                       json={"code": new.json()["gate_pass"]["code"]}).status_code == 200


# ---------- 回收厂提前停收：许可失效 + 预约释放 + 通知 ----------

def test_plant_early_stop_releases_and_invalidates(client):
    appt, d = _built_dual(client)
    code = _issue(client, d["id"]).json()["gate_pass"]["code"]

    st = client.post("/api/transport/plants/stop-early", headers=h(PLANT),
                     json={"plant_code": PLANT_CODE, "reason": "设备故障提前停收"})
    assert st.status_code == 200
    assert st.json()["invalidated_passes"] == 1
    assert appt["code"] in st.json()["released_appointments"]

    appts = {a["id"]: a for a in
             client.get("/api/transport/appointments", headers=h(DISPATCH)).json()}
    assert appts[appt["id"]]["status"] == "released"
    assert appts[appt["id"]]["carrier_show_valid"] is False

    assert client.post("/api/transport/gate/verify-exit", headers=h(GATE),
                       json={"code": code}).status_code == 409

    board = client.get("/api/transport/carrier-board", headers=h(DISPATCH)).json()
    row = next(b for b in board if b["dispatch_code"] == d["code"])
    assert row["original_appointment_valid"] is False
    assert row["gate_pass_status"] == "invalid"
    notes = client.get("/api/transport/notifications", headers=h(DISPATCH)).json()
    assert any(n["kind"] == "plant_stopped" for n in notes)


# ---------- 改道：可行 / 超出许可区域 / 赶不上窗口 ----------

def test_reroute_feasible_within_area_and_window(client):
    _, d = _built_dual(client)
    _exit(client, d["id"])
    r = client.post("/api/transport/dispatches/road-closure", headers=h(DISPATCH), json={
        "dispatch_id": d["id"], "closed_road": "G107 主线",
        "detour_zones": ["Z-EAST"], "extra_minutes": 10})
    assert r.status_code == 200, r.text
    assert r.json()["decision"] == "rerouted"
    assert r.json()["assessment"]["new_eta"] == "13:40"
    got = client.get(f"/api/transport/dispatches/{d['id']}", headers=h(DISPATCH)).json()
    assert got["status"] == "rerouted" and got["current_eta"] == "13:40"


def test_reroute_outside_permitted_area_rejected(client):
    _, d = _built_dual(client)
    _exit(client, d["id"])
    r = client.post("/api/transport/dispatches/road-closure", headers=h(DISPATCH), json={
        "dispatch_id": d["id"], "detour_zones": ["Z-SOUTH-RESTRICTED"], "extra_minutes": 5})
    assert r.status_code == 409 and r.json()["code"] == "route_outside_permitted_area"
    got = client.get(f"/api/transport/dispatches/{d['id']}", headers=h(DISPATCH)).json()
    assert got["status"] == "in_transit" and got["reroute_count"] == 0


def test_reroute_misses_window_releases_capacity_and_rebooks(client):
    appt, d = _built_dual(client)
    _exit(client, d["id"])
    r = client.post("/api/transport/dispatches/road-closure", headers=h(DISPATCH), json={
        "dispatch_id": d["id"], "closed_road": "隧道封闭",
        "detour_zones": ["Z-EAST", "G107-AUX"], "extra_minutes": 40})
    assert r.status_code == 200, r.text
    assert r.json()["decision"] == "rebook_required"
    assert r.json()["assessment"]["new_eta"] == "14:10"
    assert r.json()["appointment_status"] == "released"

    # 容量已释放回 2
    cap = client.get("/api/transport/meta", headers=h(DISPATCH)).json()["plants"][0]["capacity_today"]
    assert cap["remaining"] == 2

    # 承运端原预约无效；存在改约通知
    board = client.get("/api/transport/carrier-board", headers=h(DISPATCH)).json()
    row = next(b for b in board if b["dispatch_code"] == d["code"])
    assert row["original_appointment_valid"] is False
    notes = client.get("/api/transport/notifications", headers=h(DISPATCH)).json()
    assert any(n["kind"] == "rebook" for n in notes)

    # 联系仓库改约到次日早班，新预约有效
    rb = client.post(f"/api/transport/appointments/{appt['id']}/rebook",
                     headers=h(DISPATCH), json={"new_arrival": "13:00", "service_day": "次日"})
    assert rb.status_code == 200, rb.text
    new_appt = rb.json()["appointment"]
    assert new_appt["status"] == "booked" and new_appt["rebook_from_id"] == appt["id"]
    assert new_appt["service_day"] == "次日"


# ---------- 事故 → 退回 → 回仓再验合格，预约释放 ----------

def test_accident_return_and_reinspect_pass(client):
    appt, d = _built_single(client)
    _exit(client, d["id"])

    ac = client.post("/api/transport/dispatches/accident", headers=h(DISPATCH), json={
        "dispatch_id": d["id"], "description": "追尾事故，需检查电池包"})
    assert ac.status_code == 200 and ac.json()["dispatch"]["status"] == "accident"

    rt = client.post("/api/transport/dispatches/initiate-return", headers=h(DISPATCH), json={
        "dispatch_id": d["id"], "reason": "事故后返厂检伤"})
    assert rt.status_code == 200 and rt.json()["dispatch"]["status"] == "returning"

    recv = client.post("/api/transport/dispatches/receive-return", headers=h(WAREHOUSE),
                       json={"dispatch_id": d["id"], "note": "封签完好但外壳磕碰"})
    assert recv.status_code == 200
    assert recv.json()["returned_serials"] == ["RCP-1"]

    elig = {r["serial_no"]: r for r in
            client.get("/api/transport/eligible-packs", headers=h(DISPATCH)).json()}
    assert elig["RCP-1"]["pack_status"] == "pending_inspection"
    assert elig["RCP-1"]["eligible"] is False

    # 已出库包退回 → 原预约释放、容量恢复
    appts = {a["id"]: a for a in
             client.get("/api/transport/appointments", headers=h(DISPATCH)).json()}
    assert appts[appt["id"]]["status"] == "released"
    cap = client.get("/api/transport/meta", headers=h(DISPATCH)).json()["plants"][0]["capacity_today"]
    assert cap["remaining"] == 2

    # 回仓再验合格 → 解冻恢复待回收，可重新发运
    ri = client.post("/api/transport/reinspect-return", headers=h(WAREHOUSE), json={
        "serial_no": "RCP-1", "device_no": "DEV-OK",
        "insulation_pass": True, "bms_reading_ok": True, "note": "复检合格"})
    assert ri.status_code == 200, ri.text
    assert ri.json()["passed"] is True
    assert ri.json()["pack_status"] == "pending_recycle"
    elig2 = {r["serial_no"]: r for r in
             client.get("/api/transport/eligible-packs", headers=h(DISPATCH)).json()}
    assert elig2["RCP-1"]["eligible"] is True


# ---------- 厂方部分拒收 → 只退拒收包 → 容量核减 → 再验 ----------

def test_plant_partial_rejection_return_only_rejected_pack(client):
    _, d = _built_dual(client)
    _exit(client, d["id"])
    assert client.post("/api/transport/dispatches/arrive", headers=h(PLANT),
                       json={"dispatch_id": d["id"]}).status_code == 200

    dec = client.post("/api/transport/dispatches/plant-decision", headers=h(PLANT), json={
        "dispatch_id": d["id"],
        "decisions": [
            {"serial_no": "RCP-1", "action": "accepted"},
            {"serial_no": "RCP-2", "action": "rejected", "reason": "封签号与预约不符"},
        ]})
    assert dec.status_code == 200, dec.text
    assert dec.json()["accepted"] == ["RCP-1"]
    assert dec.json()["rejected"] == ["RCP-2"]

    appt = dec.json()["dispatch"]["appointment_id"]
    appts = {a["id"]: a for a in
             client.get("/api/transport/appointments", headers=h(DISPATCH)).json()}
    a = appts[appt]
    assert a["status"] == "completed" and a["accepted_count"] == 1
    # 接收容量只核销已接收的 1 包，另 1 包容量释放可补送
    cap = client.get("/api/transport/meta", headers=h(DISPATCH)).json()["plants"][0]["capacity_today"]
    assert cap["accepted"] == 1 and cap["remaining"] == 1

    client.post("/api/transport/dispatches/initiate-return", headers=h(DISPATCH),
                json={"dispatch_id": d["id"], "reason": "厂方拒收退回"})
    recv = client.post("/api/transport/dispatches/receive-return", headers=h(WAREHOUSE),
                       json={"dispatch_id": d["id"]})
    assert recv.json()["returned_serials"] == ["RCP-2"]  # RCP-1 已接收不退回

    ri = client.post("/api/transport/reinspect-return", headers=h(WAREHOUSE), json={
        "serial_no": "RCP-2", "device_no": "DEV-OK", "insulation_pass": True})
    assert ri.status_code == 200 and ri.json()["pack_status"] == "pending_recycle"
    notes = client.get("/api/transport/notifications", headers=h(DISPATCH)).json()
    assert any(n["kind"] == "return_reinspect" for n in notes)


def test_reinspect_fail_quarantines_and_voids_approval(client):
    _, d = _built_single(client, "RCP-2", "VEH-S2")
    _exit(client, d["id"])
    client.post("/api/transport/dispatches/initiate-return", headers=h(DISPATCH),
                json={"dispatch_id": d["id"], "reason": "运输异常"})
    client.post("/api/transport/dispatches/receive-return", headers=h(WAREHOUSE),
                json={"dispatch_id": d["id"]})
    ri = client.post("/api/transport/reinspect-return", headers=h(WAREHOUSE), json={
        "serial_no": "RCP-2", "device_no": "DEV-OK",
        "insulation_pass": False, "bms_reading_ok": True, "note": "绝缘仍不合格"})
    assert ri.status_code == 200 and ri.json()["passed"] is False
    assert ri.json()["pack_status"] == "quarantined" and ri.json()["frozen"] is True
    elig = next(r for r in client.get("/api/transport/eligible-packs", headers=h(DISPATCH)).json()
                 if r["serial_no"] == "RCP-2")
    assert elig["eligible"] is False


# ---------- 权限与场景重置 ----------

def test_booking_requires_dispatcher_role(client):
    r = client.post("/api/transport/appointments", headers=h(RECEIVER), json={
        "pack_serials": ["RCP-1"], "planned_arrival": "13:00"})
    assert r.status_code == 401


def test_scenario_reset_restores_clean_state(client):
    # 先产生预约 + 派车 + 封签 + 放行码，确保重置能按外键顺序清空
    _built_dual(client)
    did = client.get("/api/transport/dispatches", headers=h(ADMIN)).json()[0]["id"]
    assert _issue(client, did).status_code == 200
    assert client.get("/api/transport/appointments", headers=h(ADMIN)).json()
    # 非管理员不能重置
    assert client.post("/api/transport/scenario/reset", headers=h(WAREHOUSE)).status_code == 401
    r = client.post("/api/transport/scenario/reset", headers=h(ADMIN))
    assert r.status_code == 200, r.text
    assert r.json()["reset"] is True
    assert client.get("/api/transport/appointments", headers=h(ADMIN)).json() == []
    assert client.get("/api/transport/dispatches", headers=h(ADMIN)).json() == []
    elig = client.get("/api/transport/eligible-packs", headers=h(ADMIN)).json()
    assert {r["serial_no"] for r in elig} == {"RCP-1", "RCP-2", "RCP-3"}
    # 重置后车牌恢复，可立即重新搭建
    assert _built_dual(client)[1]["vehicle"]["plate_no"] == "2026-京A·危双01"
