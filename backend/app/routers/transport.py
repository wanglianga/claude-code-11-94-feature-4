"""运输交接链 API：基础数据、预约、派车封签、复核/门岗、在途、厂方交接、退回再验。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..deps import get_current_user, require_roles
from ..schemas import (
    AccidentIn,
    AppointmentIn,
    ArriveIn,
    ArrangementIn,
    ChangePlateIn,
    DispatchIn,
    GatePassIn,
    GateVerifyIn,
    PlantDecisionIn,
    RebookIn,
    ReinspectReturnIn,
    ReleaseIn,
    ReturnIn,
    ReturnReceiveIn,
    RoadClosureIn,
    SealPackIn,
    StopPlantIn,
)
from ..serializers import (
    appointment_out,
    carrier_notification_out,
    dispatch_out,
    driver_out,
    plant_out,
    vehicle_out,
)
from ..services import transport

router = APIRouter(prefix="/api/transport", tags=["transport"])

# 角色集合
_DISPATCH_ROLES = ("dispatcher", "warehouse", "admin")
_GATE_ROLES = ("gate", "warehouse", "admin")
_PLANT_ROLES = ("plant", "admin")


# ---------------- 基础数据 / 总览 ----------------

@router.get("/meta")
def meta(db: Session = Depends(get_db), _: models.User = Depends(get_current_user)):
    plants = db.scalars(select(models.RecyclingPlant).order_by(models.RecyclingPlant.id)).all()
    vehicles = db.scalars(select(models.CarrierVehicle).order_by(models.CarrierVehicle.id)).all()
    drivers = db.scalars(select(models.CarrierDriver).order_by(models.CarrierDriver.id)).all()
    return {
        "plants": [plant_out(db, p) for p in plants],
        "vehicles": [vehicle_out(v) for v in vehicles],
        "drivers": [driver_out(d) for d in drivers],
    }


@router.get("/eligible-packs")
def eligible_packs(db: Session = Depends(get_db), _: models.User = Depends(get_current_user)):
    """列出 R-T 场景三包及全部待回收包的逐包运输资格。"""
    packs = db.scalars(
        select(models.Pack).where(models.Pack.serial_no.like("RCP-%")).order_by(models.Pack.serial_no)
    ).all()
    rows = [transport.pack_transport_eligibility(db, p.serial_no) for p in packs]
    return rows


@router.get("/appointments")
def list_appointments(db: Session = Depends(get_db), _: models.User = Depends(get_current_user)):
    rows = db.scalars(
        select(models.TransportAppointment).order_by(models.TransportAppointment.id.desc())
    ).all()
    return [appointment_out(db, a) for a in rows]


@router.get("/dispatches")
def list_dispatches(db: Session = Depends(get_db), _: models.User = Depends(get_current_user)):
    rows = db.scalars(
        select(models.DispatchOrder).order_by(models.DispatchOrder.id.desc())
    ).all()
    return [dispatch_out(db, d) for d in rows]


@router.get("/dispatches/{dispatch_id}")
def get_dispatch(dispatch_id: int, db: Session = Depends(get_db),
                 _: models.User = Depends(get_current_user)):
    return dispatch_out(db, transport.get_dispatch(db, dispatch_id))


@router.get("/notifications")
def list_notifications(db: Session = Depends(get_db), _: models.User = Depends(get_current_user)):
    rows = db.scalars(
        select(models.CarrierNotification).order_by(models.CarrierNotification.id.desc())
    ).all()
    return [carrier_notification_out(n) for n in rows]


@router.get("/carrier-board")
def carrier_board(db: Session = Depends(get_db), _: models.User = Depends(get_current_user)):
    """承运端视图：只关心车牌、当前 ETA、以及原预约/放行码是否仍有效。"""
    dispatches = db.scalars(select(models.DispatchOrder).order_by(models.DispatchOrder.id.desc())).all()
    result = []
    for d in dispatches:
        full = dispatch_out(db, d, detail=False)
        appt = db.get(models.TransportAppointment, d.appointment_id) if d.appointment_id else None
        gp = db.scalar(select(models.GatePass).where(
            models.GatePass.dispatch_id == d.id).order_by(models.GatePass.id.desc()))
        result.append({
            "dispatch_code": d.code, "status": d.status,
            "plate_no": full["vehicle"]["plate_no"] if full["vehicle"] else None,
            "current_eta": d.current_eta,
            "route_zones": d.route_zones or [],
            "appointment_code": appt.code if appt else None,
            "original_appointment_valid": bool(
                appt and appointment_out(db, appt)["carrier_show_valid"]),
            "gate_pass_code": gp.code if gp else None,
            "gate_pass_status": gp.status if gp else None,
        })
    return result


# ---------------- 两种合规排法验收（只读） ----------------

@router.post("/arrangements/verify")
def verify_arrangement(body: ArrangementIn, db: Session = Depends(get_db),
                       _: models.User = Depends(get_current_user)):
    return transport.verify_arrangement(
        db, mode=body.mode, plant_code=body.plant_code, pack_serials=body.pack_serials)


# ---------------- 预约 / 释放 / 改约 ----------------

@router.post("/appointments")
def book(body: AppointmentIn, db: Session = Depends(get_db),
         user: models.User = Depends(require_roles(*_DISPATCH_ROLES))):
    a = transport.book_appointment(
        db, user=user, plant_code=body.plant_code, pack_serials=body.pack_serials,
        planned_arrival=body.planned_arrival, service_day=body.service_day)
    db.commit()
    return {"ok": True, "appointment": appointment_out(db, a)}


@router.post("/appointments/{appointment_id}/release")
def release(appointment_id: int, body: ReleaseIn, db: Session = Depends(get_db),
            user: models.User = Depends(require_roles(*_DISPATCH_ROLES))):
    a = transport.get_appointment(db, appointment_id)
    transport.release_appointment(db, appt=a, reason=body.reason, user=user)
    db.commit()
    return {"ok": True, "appointment": appointment_out(db, a)}


@router.post("/appointments/{appointment_id}/rebook")
def rebook(appointment_id: int, body: RebookIn, db: Session = Depends(get_db),
           user: models.User = Depends(require_roles(*_DISPATCH_ROLES))):
    new = transport.rebook_appointment(
        db, user=user, appointment_id=appointment_id,
        new_arrival=body.new_arrival, service_day=body.service_day)
    db.commit()
    return {"ok": True, "appointment": appointment_out(db, new)}


# ---------------- 派车 / 封签 ----------------

@router.post("/dispatches")
def create_dispatch(body: DispatchIn, db: Session = Depends(get_db),
                    user: models.User = Depends(require_roles(*_DISPATCH_ROLES))):
    d = transport.create_dispatch(
        db, user=user, appointment_id=body.appointment_id, vehicle_code=body.vehicle_code,
        driver_id=body.driver_id, depart_time=body.depart_time,
        route_zones=body.route_zones, mode=body.mode)
    db.commit()
    return {"ok": True, "dispatch": dispatch_out(db, d)}


@router.post("/dispatches/seal-pack")
def seal_pack(body: SealPackIn, db: Session = Depends(get_db),
              user: models.User = Depends(require_roles("warehouse", "admin"))):
    item = transport.seal_pack(
        db, user=user, dispatch_id=body.dispatch_id, serial_no=body.serial_no,
        compartment_code=body.compartment_code, seal_no=body.seal_no,
        packaging_ok=body.packaging_ok, packaging_note=body.packaging_note)
    db.commit()
    d = transport.get_dispatch(db, body.dispatch_id)
    return {"ok": True, "seal_id": item.id, "seal_no": item.seal_no,
            "eligibility_ok": item.eligibility_ok,
            "eligibility_reasons": item.eligibility_reasons,
            "dispatch": dispatch_out(db, d)}


# ---------------- 复核 / 门岗放行码 / 核车出厂 ----------------

@router.post("/dispatches/precheck")
def precheck(body: GatePassIn, db: Session = Depends(get_db),
             user: models.User = Depends(require_roles(*_GATE_ROLES))):
    d = transport.run_precheck(db, user=user, dispatch_id=body.dispatch_id)
    db.commit()
    return {"ok": True, "checklist": d.checklist, "dispatch": dispatch_out(db, d)}


@router.post("/gate-passes")
def issue_pass(body: GatePassIn, db: Session = Depends(get_db),
               user: models.User = Depends(require_roles(*_GATE_ROLES))):
    gp = transport.issue_gate_pass(db, user=user, dispatch_id=body.dispatch_id)
    db.commit()
    return {"ok": True, "gate_pass": {
        "code": gp.code, "status": gp.status, "plate_snapshot": gp.plate_snapshot}}


@router.post("/gate/verify-exit")
def gate_exit(body: GateVerifyIn, db: Session = Depends(get_db),
              user: models.User = Depends(require_roles("gate", "admin"))):
    gp = transport.gate_verify_and_exit(
        db, user=user, code=body.code, actual_plate=body.actual_plate,
        seals_intact=body.seals_intact)
    db.commit()
    d = transport.get_dispatch(db, gp.dispatch_id)
    return {"ok": True, "gate_pass_status": gp.status, "dispatch": dispatch_out(db, d)}


# ---------------- 车牌 / 目的厂状态变更 ----------------

@router.post("/vehicles/{vehicle_id}/change-plate")
def change_plate(vehicle_id: int, body: ChangePlateIn, db: Session = Depends(get_db),
                 user: models.User = Depends(require_roles(*_DISPATCH_ROLES))):
    res = transport.change_vehicle_plate(
        db, user=user, vehicle_id=vehicle_id, new_plate=body.new_plate)
    db.commit()
    return {"ok": True, "new_plate": res["vehicle"].plate_no,
            "invalidated_passes": res["invalidated_passes"],
            "vehicle": vehicle_out(res["vehicle"])}


@router.post("/plants/stop-early")
def stop_early(body: StopPlantIn, db: Session = Depends(get_db),
               user: models.User = Depends(require_roles(*_PLANT_ROLES, "dispatcher"))):
    res = transport.stop_plant_early(
        db, user=user, plant_code=body.plant_code, reason=body.reason)
    db.commit()
    return {"ok": True, "status": res["plant"].status,
            "invalidated_passes": res["invalidated_passes"],
            "released_appointments": res["released_appointments"]}


# ---------------- 在途：封路改道 / 事故 ----------------

@router.post("/dispatches/road-closure")
def road_closure(body: RoadClosureIn, db: Session = Depends(get_db),
                 user: models.User = Depends(require_roles("dispatcher", "admin"))):
    res = transport.report_road_closure(
        db, user=user, dispatch_id=body.dispatch_id, closed_road=body.closed_road,
        detour_zones=body.detour_zones, extra_minutes=body.extra_minutes, note=body.note)
    db.commit()
    return {"ok": True, "decision": res["decision"], "assessment": res["assessment"],
            "appointment_status": res["appointment_status"],
            "dispatch": dispatch_out(db, res["dispatch"])}


@router.post("/dispatches/accident")
def accident(body: AccidentIn, db: Session = Depends(get_db),
             user: models.User = Depends(require_roles("dispatcher", "admin"))):
    d = transport.report_accident(
        db, user=user, dispatch_id=body.dispatch_id, description=body.description)
    db.commit()
    return {"ok": True, "dispatch": dispatch_out(db, d)}


# ---------------- 到厂 / 接收拒绝 ----------------

@router.post("/dispatches/arrive")
def arrive(body: ArriveIn, db: Session = Depends(get_db),
           user: models.User = Depends(require_roles(*_PLANT_ROLES, "dispatcher"))):
    d = transport.arrive_at_plant(
        db, user=user, dispatch_id=body.dispatch_id, actual_time=body.actual_time)
    db.commit()
    return {"ok": True, "dispatch": dispatch_out(db, d)}


@router.post("/dispatches/plant-decision")
def plant_decision(body: PlantDecisionIn, db: Session = Depends(get_db),
                   user: models.User = Depends(require_roles(*_PLANT_ROLES))):
    res = transport.plant_decision(
        db, user=user, dispatch_id=body.dispatch_id,
        decisions=[x.model_dump() for x in body.decisions],
        receiver_name=body.receiver_name)
    db.commit()
    return {"ok": True, "accepted": res["accepted"], "rejected": res["rejected"],
            "dispatch": dispatch_out(db, res["dispatch"])}


# ---------------- 退回 / 回仓再验 ----------------

@router.post("/dispatches/initiate-return")
def initiate_return(body: ReturnIn, db: Session = Depends(get_db),
                    user: models.User = Depends(require_roles(*_DISPATCH_ROLES))):
    d = transport.initiate_return(
        db, user=user, dispatch_id=body.dispatch_id, reason=body.reason)
    db.commit()
    return {"ok": True, "dispatch": dispatch_out(db, d)}


@router.post("/dispatches/receive-return")
def receive_return(body: ReturnReceiveIn, db: Session = Depends(get_db),
                   user: models.User = Depends(require_roles("warehouse", "admin"))):
    res = transport.receive_return_to_warehouse(
        db, user=user, dispatch_id=body.dispatch_id, note=body.note)
    db.commit()
    return {"ok": True, "returned_serials": res["returned_serials"],
            "dispatch": dispatch_out(db, res["dispatch"])}


@router.post("/reinspect-return")
def reinspect_return(body: ReinspectReturnIn, db: Session = Depends(get_db),
                     user: models.User = Depends(require_roles("warehouse", "safety", "admin"))):
    res = transport.reinspect_returned_pack(
        db, user=user, serial_no=body.serial_no, device_no=body.device_no,
        insulation_pass=body.insulation_pass, bms_reading_ok=body.bms_reading_ok, note=body.note)
    db.commit()
    return {"ok": True, **res}


# ---------------- 场景重置（便于界面反复演练） ----------------

@router.post("/scenario/reset")
def reset_scenario(db: Session = Depends(get_db),
                   user: models.User = Depends(require_roles("admin"))):
    from ..seed import reset_transport_seed
    summary = reset_transport_seed(db)
    db.commit()
    return {"ok": True, **summary}
