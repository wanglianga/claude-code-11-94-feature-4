"""ORM 序列化"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .services.receiving import pending_preconditions


def _dt(v):
    return v.isoformat() if v else None


def user_out(u: models.User) -> dict:
    return {"id": u.id, "username": u.username, "display_name": u.display_name,
            "role": u.role, "team": u.team}


def batch_out(db: Session, b: models.Batch) -> dict:
    return {
        "id": b.id, "batch_no": b.batch_no, "oem": b.oem,
        "source_vehicle": b.source_vehicle, "status": b.status,
        "freeze_strategy": b.freeze_strategy, "closed": b.closed,
        "created_at": _dt(b.created_at),
        "pack_count": len(b.packs),
    }


def pack_out(db: Session, p: models.Pack, with_preconditions: bool = True) -> dict:
    data = {
        "id": p.id, "serial_no": p.serial_no, "batch_no": p.batch.batch_no,
        "oem": p.oem, "source_vehicle": p.source_vehicle, "status": p.status,
        "frozen": p.frozen, "quarantine_slot": p.quarantine_slot,
        "responsible_team": p.responsible_team, "created_at": _dt(p.created_at),
        "transport_events": [event_out(e) for e in p.transport_events],
        "modules": [{"id": m.id, "serial_no": m.serial_no, "status": m.status,
                     "unknown_parent": m.unknown_parent} for m in p.modules],
    }
    if with_preconditions:
        data["pending_preconditions"] = pending_preconditions(db, p)
    return data


def event_out(e: models.TransportEvent) -> dict:
    return {"id": e.id, "event_type": e.event_type, "description": e.description,
            "source_doc": e.source_doc, "case_closed": e.case_closed,
            "occurred_at": _dt(e.occurred_at)}


def receipt_out(db: Session, r: models.Receipt) -> dict:
    pack = db.get(models.Pack, r.pack_id)
    return {
        "id": r.id, "pack": pack_out(db, pack), "scan_payload": r.scan_payload,
        "quarantine_slot": r.quarantine_slot, "responsible_team": r.responsible_team,
        "notes": r.notes, "created_at": _dt(r.created_at),
        "pending_preconditions": pending_preconditions(db, pack),
    }


def work_order_out(db: Session, w: models.WorkOrder) -> dict:
    pack = db.get(models.Pack, w.pack_id)
    w1 = db.get(models.User, w.witness1_id) if w.witness1_id else None
    w2 = db.get(models.User, w.witness2_id) if w.witness2_id else None
    return {
        "id": w.id, "pack_serial": pack.serial_no, "status": w.status, "note": w.note,
        "witness1": user_out(w1) if w1 else None,
        "witness2": user_out(w2) if w2 else None,
        "witnessed_at": _dt(w.witnessed_at), "created_at": _dt(w.created_at),
    }


def module_out(m: models.Module) -> dict:
    return {"id": m.id, "serial_no": m.serial_no, "pack_id": m.pack_id,
            "work_order_id": m.work_order_id, "status": m.status,
            "unknown_parent": m.unknown_parent, "created_at": _dt(m.created_at)}


def label_out(h: models.LabelHistory) -> dict:
    return {"id": h.id, "entity_type": h.entity_type, "entity_id": h.entity_id,
            "old_serial": h.old_serial, "new_serial": h.new_serial,
            "operator1_id": h.operator1_id, "operator2_id": h.operator2_id,
            "confirmed": h.confirmed, "created_at": _dt(h.created_at),
            "confirmed_at": _dt(h.confirmed_at)}


def device_out(d: models.Device) -> dict:
    return {"id": d.id, "device_no": d.device_no, "name": d.name,
            "calibrated_until": _dt(d.calibrated_until)}


def inspection_out(db: Session, r: models.InspectionRecord) -> dict:
    d = db.get(models.Device, r.device_id)
    return {"id": r.id, "pack_id": r.pack_id, "device": device_out(d),
            "is_reinspection": r.is_reinspection, "insulation_pass": r.insulation_pass,
            "bms_reading_ok": r.bms_reading_ok, "result": r.result, "note": r.note,
            "created_at": _dt(r.created_at)}


def approval_out(db: Session, a: models.Approval) -> dict:
    pack = db.get(models.Pack, a.pack_id)
    approver = db.get(models.User, a.approver_id)
    return {"id": a.id, "pack_serial": pack.serial_no, "version": a.version,
            "decision": a.decision, "status": a.status, "purpose": a.purpose,
            "consignee": a.consignee, "quantity_limit": a.quantity_limit,
            "approver": user_out(approver), "rationale": a.rationale,
            "voided_reason": a.voided_reason, "created_at": _dt(a.created_at),
            "voided_at": _dt(a.voided_at)}


def picking_out(db: Session, po: models.PickingOrder) -> dict:
    approval = db.get(models.Approval, po.approval_id)
    pack = db.get(models.Pack, po.pack_id)
    return {"id": po.id, "approval_id": po.approval_id, "pack_serial": pack.serial_no,
            "decision": approval.decision, "approval_status": approval.status,
            "status": po.status, "correction_note": po.correction_note,
            "created_at": _dt(po.created_at), "picked_at": _dt(po.picked_at)}


def outbound_out(db: Session, o: models.OutboundOrder) -> dict:
    return {"id": o.id, "approval_id": o.approval_id,
            "pack_serial": db.get(models.Pack, o.pack_id).serial_no,
            "batch_no": db.get(models.Batch, o.batch_id).batch_no,
            "quantity": o.quantity, "purpose": o.purpose, "consignee": o.consignee,
            "status": o.status, "created_at": _dt(o.created_at),
            "shipped_at": _dt(o.shipped_at)}


def notification_out(n: models.BuyerNotification) -> dict:
    return {"id": n.id, "outbound_order_id": n.outbound_order_id,
            "consignee": n.consignee, "message": n.message, "corrected": n.corrected,
            "created_at": _dt(n.created_at)}


def signoff_out(s: models.SignOff) -> dict:
    return {"id": s.id, "outbound_order_id": s.outbound_order_id, "action": s.action,
            "signer": s.signer, "note": s.note, "created_at": _dt(s.created_at)}


def quarantine_out(db: Session, q: models.QuarantineRecord) -> dict:
    pack = db.get(models.Pack, q.pack_id) if q.pack_id else None
    return {"id": q.id, "batch_id": q.batch_id, "pack_serial": pack.serial_no if pack else None,
            "scope": q.scope, "reason": q.reason, "released": q.released,
            "release_note": q.release_note, "created_at": _dt(q.created_at)}


# ==================== 运输交接链 ====================

def plant_out(db: Session, p: models.RecyclingPlant) -> dict:
    from .services.transport import capacity_snapshot
    return {
        "id": p.id, "code": p.code, "name": p.name,
        "receive_deadline": p.receive_deadline, "daily_capacity": p.daily_capacity,
        "travel_minutes": p.travel_minutes, "permitted_zones": p.permitted_zones or [],
        "status": p.status, "stop_reason": p.stop_reason,
        "capacity_today": capacity_snapshot(db, p, "当日"),
        "created_at": _dt(p.created_at),
    }


def vehicle_out(v: models.CarrierVehicle) -> dict:
    return {
        "id": v.id, "code": v.code, "plate_no": v.plate_no, "kind": v.kind,
        "compartment_count": v.compartment_count, "hazmat_capable": v.hazmat_capable,
        "mixed_load_allowed": v.mixed_load_allowed, "status": v.status,
        "plate_history": v.plate_history or [],
    }


def driver_out(d: models.CarrierDriver) -> dict:
    valid = d.hazmat_certified
    if valid and d.cert_valid_until and d.cert_valid_until <= datetime.now(timezone.utc):
        valid = False
    return {
        "id": d.id, "name": d.name, "license_no": d.license_no,
        "hazmat_certified": d.hazmat_certified, "hazmat_qualification_valid": valid,
        "hazmat_cert_no": d.hazmat_cert_no, "cert_valid_until": _dt(d.cert_valid_until),
    }


def appointment_out(db: Session, a: models.TransportAppointment) -> dict:
    plant = db.get(models.RecyclingPlant, a.plant_id)
    dispatch = db.scalar(
        select(models.DispatchOrder).where(models.DispatchOrder.appointment_id == a.id))
    valid = a.status in ("booked", "arrived") and (plant is None or plant.status != "stopped")
    return {
        "id": a.id, "code": a.code,
        "plant_code": plant.code if plant else None,
        "plant_name": plant.name if plant else None,
        "plant_status": plant.status if plant else None,
        "service_day": a.service_day, "pack_serials": a.pack_serials or [],
        "pack_count": a.pack_count, "planned_arrival": a.planned_arrival,
        "status": a.status, "accepted_count": a.accepted_count,
        "rejected_count": a.rejected_count, "release_reason": a.release_reason,
        "rebook_from_id": a.rebook_from_id,
        "dispatch_id": dispatch.id if dispatch else None,
        "dispatch_code": dispatch.code if dispatch else None,
        # 承运端据此判断“原预约是否仍有效”
        "carrier_show_valid": valid,
        "created_at": _dt(a.created_at), "released_at": _dt(a.released_at),
    }


def dispatch_item_out(i: models.DispatchItem) -> dict:
    return {
        "id": i.id, "pack_id": i.pack_id, "pack_serial": i.pack_serial,
        "compartment_code": i.compartment_code, "seal_no": i.seal_no,
        "packaging_ok": i.packaging_ok, "packaging_note": i.packaging_note,
        "eligibility_ok": i.eligibility_ok, "eligibility_reasons": i.eligibility_reasons or [],
        "item_status": i.item_status, "reject_reason": i.reject_reason,
        "sealed_at": _dt(i.sealed_at),
    }


def gate_pass_out(g: models.GatePass) -> dict:
    return {
        "id": g.id, "code": g.code, "dispatch_id": g.dispatch_id,
        "plate_snapshot": g.plate_snapshot,
        "plant_id_snapshot": g.plant_id_snapshot,
        "plant_status_snapshot": g.plant_status_snapshot,
        "status": g.status, "invalid_reason": g.invalid_reason,
        "issued_at": _dt(g.issued_at), "used_at": _dt(g.used_at),
    }


def dispatch_event_out(e: models.DispatchEvent) -> dict:
    return {"id": e.id, "event_type": e.event_type, "note": e.note,
            "payload": e.payload or {}, "created_at": _dt(e.created_at)}


def dispatch_out(db: Session, d: models.DispatchOrder, detail: bool = True) -> dict:
    vehicle = db.get(models.CarrierVehicle, d.vehicle_id)
    driver = db.get(models.CarrierDriver, d.driver_id) if d.driver_id else None
    plant = db.get(models.RecyclingPlant, d.plant_id)
    appt = db.get(models.TransportAppointment, d.appointment_id) if d.appointment_id else None
    latest_pass = db.scalar(
        select(models.GatePass).where(models.GatePass.dispatch_id == d.id)
        .order_by(models.GatePass.id.desc()))
    data = {
        "id": d.id, "code": d.code, "mode": d.mode, "status": d.status,
        "appointment_id": d.appointment_id,
        "appointment_code": appt.code if appt else None,
        "appointment_status": appt.status if appt else None,
        "appointment_carrier_valid": appointment_out(db, appt)["carrier_show_valid"] if appt else False,
        "plant_code": plant.code if plant else None,
        "plant_name": plant.name if plant else None,
        "vehicle": vehicle_out(vehicle) if vehicle else None,
        "driver": driver_out(driver) if driver else None,
        "depart_time": d.depart_time, "planned_arrival": d.planned_arrival,
        "current_eta": d.current_eta, "route_zones": d.route_zones or [],
        "reroute_count": d.reroute_count,
        "checklist": d.checklist or {}, "checklist_at": _dt(d.checklist_at),
        "latest_gate_pass": gate_pass_out(latest_pass) if latest_pass else None,
        "departed_at": _dt(d.departed_at), "created_at": _dt(d.created_at),
    }
    if detail:
        data["items"] = [dispatch_item_out(i) for i in d.items]
        data["gate_passes"] = [gate_pass_out(g) for g in d.gate_passes]
        data["events"] = [dispatch_event_out(e) for e in d.events]
    return data


def carrier_notification_out(n: models.CarrierNotification) -> dict:
    return {
        "id": n.id, "kind": n.kind, "audience": n.audience,
        "title": n.title, "message": n.message,
        "appointment_id": n.appointment_id, "dispatch_id": n.dispatch_id,
        "read": n.read, "created_at": _dt(n.created_at),
    }
