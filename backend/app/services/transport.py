"""出厂运输交接链：预约 → 仓内封签 → 出车前复核/门岗放行码 → 门岗核车出厂
→ 途中改道/事故 → 回收厂接收/拒收 → 退回回仓再验。

核心硬规则：
* 回收厂 14:00 停收、当日最多接 2 包；预约即占用接收容量，失效/拒收/退回必须释放。
* 两辆合规单舱车（各 1 包）或一辆合规双隔舱车（两包分舱、规则允许混运）两种合规排法。
* 普通厢车（非危品适运）不得承运。
* 待复检 / 无有效回收批准的包不能出厂——同车其他包合格不能“搭车”放行。
* 出车前复核：批准清单、包装状态、车厢隔舱、司机危品资质，少一项不生成门岗放行码。
* 车牌或目的厂状态一变，旧出门许可（门岗放行码）立即失效。
* 道路临时封闭：新路线必须仍在许可区域且能在收货窗内到厂；否则释放容量、通知仓库改约，
  承运端不得继续显示原预约有效。
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..enums import (
    AppointmentStatus,
    DispatchItemStatus,
    DispatchStatus,
    GatePassStatus,
    PackStatus,
    ReleaseStatus,
    VehicleKind,
)
from . import audit
from .errors import BusinessRuleError, NotFoundError


# 派车单仍“占用”包件、未到可重新发运状态的全部状态
_LOCKED_DISPATCH_STATUSES = {
    DispatchStatus.draft.value,
    DispatchStatus.sealed.value,
    DispatchStatus.cleared.value,
    DispatchStatus.in_transit.value,
    DispatchStatus.rerouted.value,
    DispatchStatus.needs_rebook.value,
    DispatchStatus.accident.value,
    DispatchStatus.arrived.value,
    DispatchStatus.received.value,
    DispatchStatus.rejected.value,
    DispatchStatus.returning.value,
    DispatchStatus.returned.value,
}

# 仍占用回收厂接收容量的预约状态
_CAPACITY_HOLDING = (AppointmentStatus.booked.value, AppointmentStatus.arrived.value)


# ---------------- 基础工具 ----------------

def _code(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8].upper()}"


def _to_min(hhmm: str) -> int:
    try:
        h, m = hhmm.split(":")
        return int(h) * 60 + int(m)
    except (ValueError, AttributeError):
        raise BusinessRuleError(f"时间格式应为 HH:MM，收到 {hhmm!r}", code="bad_time")


def add_minutes(hhmm: str, minutes: int) -> str:
    total = _to_min(hhmm) + int(minutes)
    return f"{total // 60:02d}:{total % 60:02d}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _notify(
    db: Session,
    *,
    kind: str,
    title: str,
    message: str,
    audience: str = "dispatch",
    appointment: models.TransportAppointment | None = None,
    dispatch: models.DispatchOrder | None = None,
) -> models.CarrierNotification:
    n = models.CarrierNotification(
        kind=kind, title=title, message=message, audience=audience,
        appointment_id=appointment.id if appointment else None,
        dispatch_id=dispatch.id if dispatch else None,
    )
    db.add(n)
    db.flush()
    return n


def get_plant(db: Session, code: str) -> models.RecyclingPlant:
    plant = db.scalar(select(models.RecyclingPlant).where(models.RecyclingPlant.code == code))
    if not plant:
        raise NotFoundError(f"回收厂 {code} 不存在")
    return plant


def get_vehicle(db: Session, code_or_id: str | int) -> models.CarrierVehicle:
    stmt = select(models.CarrierVehicle)
    if isinstance(code_or_id, int) or str(code_or_id).isdigit():
        obj = db.get(models.CarrierVehicle, int(code_or_id))
        if obj:
            return obj
        raise NotFoundError(f"车辆 {code_or_id} 不存在")
    v = db.scalar(stmt.where(models.CarrierVehicle.code == code_or_id))
    if not v:
        v = db.scalar(stmt.where(models.CarrierVehicle.plate_no == code_or_id))
    if not v:
        raise NotFoundError(f"车辆 {code_or_id} 不存在")
    return v


def get_driver(db: Session, driver_id: int) -> models.CarrierDriver:
    d = db.get(models.CarrierDriver, driver_id)
    if not d:
        raise NotFoundError(f"司机 {driver_id} 不存在")
    return d


def get_appointment(db: Session, appointment_id: int) -> models.TransportAppointment:
    a = db.get(models.TransportAppointment, appointment_id)
    if not a:
        raise NotFoundError("预约不存在")
    return a


def get_dispatch(db: Session, dispatch_id: int) -> models.DispatchOrder:
    d = db.get(models.DispatchOrder, dispatch_id)
    if not d:
        raise NotFoundError("派车单不存在")
    return d


# ---------------- 包件运输资格（逐包判定，不能搭车） ----------------

def pack_transport_eligibility(
    db: Session, serial_no: str, exclude_dispatch_id: int | None = None,
) -> dict:
    """返回单个包能否发往回收厂。资格只取决于该包自身，与同车其他包无关。

    exclude_dispatch_id 用于派车单复核：该包已经装在“本张”派车单上不算重复占用。
    """
    pack = db.scalar(select(models.Pack).where(models.Pack.serial_no == serial_no))
    if not pack:
        raise NotFoundError(f"包 {serial_no} 不存在")

    reasons: list[str] = []
    active_recycle = db.scalar(
        select(models.Approval).where(
            models.Approval.pack_id == pack.id,
            models.Approval.decision == "recycle",
            models.Approval.status == ReleaseStatus.active.value,
        ).order_by(models.Approval.id.desc())
    )
    if not active_recycle:
        reasons.append("无有效“回收”批准单")

    latest = db.scalar(
        select(models.InspectionRecord)
        .where(models.InspectionRecord.pack_id == pack.id)
        .order_by(models.InspectionRecord.created_at.desc(), models.InspectionRecord.id.desc())
    )
    if pack.status == PackStatus.pending_inspection.value:
        reasons.append("包处于待检/绝缘待复检状态，复检合格前禁运")
    if latest is not None and (not latest.insulation_pass or latest.result != "pass"):
        reasons.append("最近检测绝缘未通过/结论不合格，须复检合格")
    if pack.frozen or pack.status == PackStatus.quarantined.value:
        reasons.append("包处于隔离/冻结状态")
    if pack.status == PackStatus.outbound.value:
        reasons.append("包已出库且尚未完成退回再验")

    # 是否已被另一张未终结派车单占用（防止一包两车）；复核本单时排除自身
    lock_stmt = (
        select(models.DispatchItem)
        .join(models.DispatchOrder, models.DispatchOrder.id == models.DispatchItem.dispatch_id)
        .where(
            models.DispatchItem.pack_id == pack.id,
            models.DispatchOrder.status.in_(_LOCKED_DISPATCH_STATUSES),
        )
    )
    if exclude_dispatch_id is not None:
        lock_stmt = lock_stmt.where(models.DispatchOrder.id != exclude_dispatch_id)
    locked_item = db.scalar(lock_stmt)
    if locked_item:
        reasons.append(f"包已在派车单 #{locked_item.dispatch_id} 上，不能重复分派")

    return {
        "serial_no": serial_no,
        "pack_id": pack.id,
        "pack_status": pack.status,
        "frozen": pack.frozen,
        "eligible": not reasons,
        "reasons": reasons,
        "active_recycle_approval_id": active_recycle.id if active_recycle else None,
    }


# ---------------- 接收容量 ----------------

def capacity_snapshot(db: Session, plant: models.RecyclingPlant, service_day: str = "当日") -> dict:
    appts = db.scalars(
        select(models.TransportAppointment).where(
            models.TransportAppointment.plant_id == plant.id,
            models.TransportAppointment.service_day == service_day,
        )
    ).all()
    holding = sum(a.pack_count for a in appts if a.status in _CAPACITY_HOLDING)
    accepted = sum(a.accepted_count for a in appts
                   if a.status == AppointmentStatus.completed.value)
    released = sum(a.pack_count for a in appts
                   if a.status == AppointmentStatus.released.value)
    occupied = holding + accepted
    return {
        "capacity": plant.daily_capacity,
        "holding": holding,
        "accepted": accepted,
        "released_seats": released,
        "occupied": occupied,
        "remaining": plant.daily_capacity - occupied,
    }


# ---------------- 预约 ----------------

def book_appointment(
    db: Session,
    *,
    user: models.User,
    plant_code: str,
    pack_serials: list[str],
    planned_arrival: str,
    service_day: str = "当日",
) -> models.TransportAppointment:
    plant = get_plant(db, plant_code)
    if not pack_serials:
        raise BusinessRuleError("预约必须包含至少一个包", code="empty_appointment")
    if _to_min(planned_arrival) > _to_min(plant.receive_deadline):
        raise BusinessRuleError(
            f"计划到厂 {planned_arrival} 晚于回收厂停收时间 {plant.receive_deadline}，无法预约",
            code="outside_receive_window",
        )
    # “当日”预约受提前停收状态影响；改约到其他服务日不受当日停收标记阻挡
    if service_day == "当日" and plant.status == "stopped":
        raise BusinessRuleError(
            f"回收厂 {plant.name} 已停收：{plant.stop_reason or '当日不再收货'}",
            code="plant_stopped",
        )
    cap = capacity_snapshot(db, plant, service_day)
    if cap["occupied"] + len(pack_serials) > plant.daily_capacity:
        raise BusinessRuleError(
            f"接收容量不足：{plant.name} 每{service_day}最多接 {plant.daily_capacity} 包，"
            f"当前已占 {cap['occupied']} 包、剩余 {cap['remaining']} 包，"
            f"本次申请 {len(pack_serials)} 包",
            code="capacity_exceeded",
        )

    appt = models.TransportAppointment(
        code=_code("APT"), plant_id=plant.id, service_day=service_day,
        pack_serials=list(pack_serials), pack_count=len(pack_serials),
        planned_arrival=planned_arrival, status=AppointmentStatus.booked.value,
        created_by_id=user.id,
    )
    db.add(appt)
    db.flush()
    audit.log(db, user.id, "book_appointment", "appointment", appt.id,
              {"plant": plant.code, "packs": pack_serials, "arrival": planned_arrival})
    db.flush()
    return appt


def release_appointment(
    db: Session, *, appt: models.TransportAppointment, reason: str,
    user: models.User | None = None, notify_warehouse: bool = True,
) -> models.TransportAppointment:
    """释放接收容量并通知；幂等：已释放直接返回。"""
    if appt.status == AppointmentStatus.released.value:
        return appt
    if appt.status in (AppointmentStatus.completed.value,):
        # 已完成的预约，其拒收容量已通过 accepted_count 核减，不能整单释放
        raise BusinessRuleError("预约已完成交接，不能整单释放（拒收容量已核减）",
                                code="appointment_completed")
    appt.status = AppointmentStatus.released.value
    appt.release_reason = reason
    appt.released_at = datetime.now(timezone.utc)
    plant = db.get(models.RecyclingPlant, appt.plant_id)
    _notify(
        db, kind="capacity_released", audience="dispatch",
        title="接收容量已释放",
        message=f"预约 {appt.code}（{plant.name if plant else appt.plant_id}，"
                f"{appt.pack_count} 包）已释放：{reason}。",
        appointment=appt,
    )
    if notify_warehouse:
        _notify(
            db, kind="rebook", audience="warehouse",
            title="请联系回收厂改约",
            message=f"预约 {appt.code} 已失效（{reason}），原时段无法到厂。"
                    f"接收容量已释放，请仓库/调度重新预约并安排运输，承运端不得再显示原预约有效。",
            appointment=appt,
        )
    audit.log(db, user.id if user else None, "release_appointment", "appointment", appt.id,
              {"reason": reason})
    db.flush()
    return appt


def rebook_appointment(
    db: Session, *, user: models.User, appointment_id: int,
    new_arrival: str, service_day: str = "次日",
) -> models.TransportAppointment:
    old = get_appointment(db, appointment_id)
    if old.status != AppointmentStatus.released.value:
        release_appointment(db, appt=old, reason="改约：原预约作废以释放容量", user=user)
    plant = db.get(models.RecyclingPlant, old.plant_id)
    new = book_appointment(
        db, user=user, plant_code=plant.code, pack_serials=list(old.pack_serials),
        planned_arrival=new_arrival, service_day=service_day,
    )
    new.rebook_from_id = old.id
    _notify(
        db, kind="rebook", audience="warehouse",
        title="改约成功",
        message=f"原预约 {old.code} 已释放，新预约 {new.code} 已建立："
                f"{service_day} {new_arrival} 到厂，仍为 {new.pack_count} 包。",
        appointment=new,
    )
    audit.log(db, user.id, "rebook_appointment", "appointment", new.id,
              {"old": old.code, "new_arrival": new_arrival, "day": service_day})
    db.flush()
    return new


# ---------------- 派车 ----------------

def create_dispatch(
    db: Session, *, user: models.User, appointment_id: int,
    vehicle_code: str, driver_id: int | None = None,
    depart_time: str | None = None, route_zones: list[str] | None = None,
    mode: str = "single",
) -> models.DispatchOrder:
    appt = get_appointment(db, appointment_id)
    if appt.status != AppointmentStatus.booked.value:
        raise BusinessRuleError(
            f"预约当前为 {appt.status}，不能据此派车（仅有效 booked 预约可派车）",
            code="appointment_not_booked",
        )
    if db.scalar(select(models.DispatchOrder).where(
            models.DispatchOrder.appointment_id == appt.id)):
        raise BusinessRuleError("该预约已存在派车单，不能重复派车", code="dispatch_exists")

    vehicle = get_vehicle(db, vehicle_code)
    # 普通厢车不得承运（硬门禁，派车阶段即拒绝）
    if vehicle.kind == VehicleKind.box.value or not vehicle.hazmat_capable:
        raise BusinessRuleError(
            f"车辆 {vehicle.plate_no} 为普通厢车/不具备危品适运条件，不得承运退役电池包",
            code="ordinary_vehicle_forbidden",
        )

    plant = db.get(models.RecyclingPlant, appt.plant_id)
    if driver_id is not None:
        get_driver(db, driver_id)

    eta = appt.planned_arrival
    if depart_time:
        eta = add_minutes(depart_time, plant.travel_minutes)
        if _to_min(eta) > _to_min(plant.receive_deadline):
            raise BusinessRuleError(
                f"{depart_time} 发车，{plant.travel_minutes} 分钟后 {eta} 到厂，"
                f"晚于 {plant.receive_deadline} 停收时间",
                code="outside_receive_window",
            )
        appt.planned_arrival = eta

    zones = route_zones if route_zones is not None else list(plant.permitted_zones)
    illegal = [z for z in zones if z not in plant.permitted_zones]
    if illegal:
        raise BusinessRuleError(
            f"初始路线含许可区域外道路：{illegal}；许可区域：{plant.permitted_zones}",
            code="route_outside_permitted_area",
        )

    d = models.DispatchOrder(
        code=_code("DSP"), appointment_id=appt.id, plant_id=plant.id,
        vehicle_id=vehicle.id, driver_id=driver_id, mode=mode,
        depart_time=depart_time, planned_arrival=eta, current_eta=eta,
        route_zones=zones, status=DispatchStatus.draft.value, created_by_id=user.id,
    )
    db.add(d)
    db.flush()
    audit.log(db, user.id, "create_dispatch", "dispatch", d.id,
              {"vehicle": vehicle.code, "plate": vehicle.plate_no, "appointment": appt.code})
    db.flush()
    return d


# ---------------- 仓内封签 / 装舱 ----------------

def seal_pack(
    db: Session, *, user: models.User, dispatch_id: int, serial_no: str,
    compartment_code: str, seal_no: str | None = None,
    packaging_ok: bool = True, packaging_note: str = "",
) -> models.DispatchItem:
    d = get_dispatch(db, dispatch_id)
    if d.status not in (DispatchStatus.draft.value, DispatchStatus.sealed.value):
        raise BusinessRuleError(
            f"派车单状态 {d.status}，不能再封签装包（已复核/出厂后不得改动装载）",
            code="dispatch_locked",
        )
    vehicle = db.get(models.CarrierVehicle, d.vehicle_id)

    # 舱位核对：舱位必须存在且一舱一包
    valid_compartments = [f"C{i + 1}" for i in range(vehicle.compartment_count)]
    if compartment_code not in valid_compartments:
        raise BusinessRuleError(
            f"{vehicle.plate_no}（{vehicle.kind}/{vehicle.compartment_count} 舱）"
            f"无隔舱 {compartment_code}，可用舱位 {valid_compartments}",
            code="invalid_compartment",
        )
    occupied = db.scalar(
        select(models.DispatchItem).where(
            models.DispatchItem.dispatch_id == d.id,
            models.DispatchItem.compartment_code == compartment_code,
        )
    )
    if occupied:
        raise BusinessRuleError(
            f"隔舱 {compartment_code} 已装有包 {occupied.pack_serial}，"
            f"一个隔舱只能装一包，禁止混装挤占",
            code="compartment_occupied",
        )

    pack = db.scalar(select(models.Pack).where(models.Pack.serial_no == serial_no))
    if not pack:
        raise NotFoundError(f"包 {serial_no} 不存在")

    eligibility = pack_transport_eligibility(db, serial_no)
    # 防止同一派车单重复装同包
    dup_here = db.scalar(select(models.DispatchItem).where(
        models.DispatchItem.dispatch_id == d.id,
        models.DispatchItem.pack_id == pack.id))
    if dup_here:
        raise BusinessRuleError(f"包 {serial_no} 已在本派车单上", code="duplicate_pack")

    final_seal = seal_no or _code("SEAL")
    if db.scalar(select(models.DispatchItem).where(models.DispatchItem.seal_no == final_seal)):
        raise BusinessRuleError(f"封签号 {final_seal} 已被使用，封签必须唯一", code="seal_duplicate")

    item = models.DispatchItem(
        dispatch_id=d.id, pack_id=pack.id, pack_serial=serial_no,
        compartment_code=compartment_code, seal_no=final_seal,
        packaging_ok=packaging_ok, packaging_note=packaging_note,
        eligibility_ok=eligibility["eligible"],
        eligibility_reasons=eligibility["reasons"],
        item_status=DispatchItemStatus.loaded.value,
        sealed_by_id=user.id, sealed_at=datetime.now(timezone.utc),
    )
    db.add(item)
    if d.status == DispatchStatus.draft.value:
        d.status = DispatchStatus.sealed.value
    db.flush()
    audit.log(db, user.id, "seal_pack", "dispatch", d.id,
              {"pack": serial_no, "compartment": compartment_code, "seal": final_seal,
               "eligibility_ok": eligibility["eligible"]})
    db.flush()
    return item


# ---------------- 出车前四项复核 + 门岗放行码 ----------------

def evaluate_checklist(db: Session, d: models.DispatchOrder) -> dict:
    """服务端独立复核，不信任前端勾选。返回各项结论与全部阻塞原因。"""
    vehicle = db.get(models.CarrierVehicle, d.vehicle_id)
    plant = db.get(models.RecyclingPlant, d.plant_id)
    appt = db.get(models.TransportAppointment, d.appointment_id) if d.appointment_id else None
    items = list(d.items)

    blockers: list[str] = []

    # 0) 车辆合规：普通厢车禁运
    vehicle_ok = bool(vehicle and vehicle.kind != VehicleKind.box.value and vehicle.hazmat_capable)
    if not vehicle_ok:
        blockers.append(f"车辆 {vehicle.plate_no if vehicle else '?'} 是普通厢车/不具备危品适运条件")

    # 1) 批准清单：逐包有效回收批准 + 运输资格（待复检包不能搭车）
    approval_rows = []
    for it in items:
        elig = pack_transport_eligibility(db, it.pack_serial, exclude_dispatch_id=d.id)
        approval_rows.append({"pack": it.pack_serial, **elig})
        if not elig["eligible"]:
            blockers.append(f"包 {it.pack_serial} 不在可运批准清单：" + "；".join(elig["reasons"]))
    approval_list_ok = bool(items) and all(r["eligible"] for r in approval_rows)
    if not items:
        blockers.append("派车单尚未装包封签")

    # 1b) 包码核对：实装包必须与预约包件一一对应
    pack_codes_ok = False
    if appt is not None:
        loaded_set = sorted(i.pack_serial for i in items)
        booked_set = sorted(appt.pack_serials or [])
        pack_codes_ok = loaded_set == booked_set
        if not pack_codes_ok:
            blockers.append(f"包码/件数与预约不符：预约 {booked_set}，实装 {loaded_set}")

    # 2) 包装状态：每包包装复核合格
    packaging_ok = all(i.packaging_ok for i in items) and bool(items)
    bad_pkg = [i.pack_serial for i in items if not i.packaging_ok]
    if bad_pkg:
        blockers.append("包装状态不合格：" + "、".join(bad_pkg))

    # 3) 车厢隔舱：不超舱、不串舱；双隔舱合并须规则允许混运且两包分舱
    compartments_ok = True
    seen: dict[str, str] = {}
    for i in items:
        valid = [f"C{k + 1}" for k in range(vehicle.compartment_count)] if vehicle else []
        if i.compartment_code not in valid:
            compartments_ok = False
            blockers.append(f"包 {i.pack_serial} 舱位 {i.compartment_code} 超出车辆舱位 {valid}")
        elif i.compartment_code in seen:
            compartments_ok = False
            blockers.append(f"隔舱 {i.compartment_code} 被 {seen[i.compartment_code]} 与 {i.pack_serial} 共用")
        else:
            seen[i.compartment_code] = i.pack_serial
    if vehicle and vehicle.kind == VehicleKind.dual.value and len(items) >= 2:
        if not vehicle.mixed_load_allowed:
            compartments_ok = False
            blockers.append("该双隔舱车未获准合规混运，不能合并两包")
        if len({i.compartment_code for i in items}) < len(items):
            compartments_ok = False
            blockers.append("双隔舱合并时每包必须占用独立隔舱")
    if len(items) > (vehicle.compartment_count if vehicle else 0):
        compartments_ok = False
        blockers.append("装包数量超过隔舱数")

    # 4) 司机危品资质
    driver = db.get(models.CarrierDriver, d.driver_id) if d.driver_id else None
    driver_hazmat_ok = bool(driver and driver.hazmat_certified)
    if driver and driver.hazmat_certified and driver.cert_valid_until:
        if driver.cert_valid_until <= datetime.now(timezone.utc):
            driver_hazmat_ok = False
    if not driver:
        blockers.append("未指派司机")
    elif not driver.hazmat_certified:
        blockers.append(f"司机 {driver.name} 无有效危品运输资质")
    elif not driver_hazmat_ok:
        blockers.append(f"司机 {driver.name} 的危品资质已过期")

    # 5) 目的厂/预约/窗口/容量
    destination_ok = True
    if appt is None or appt.status != AppointmentStatus.booked.value:
        destination_ok = False
        blockers.append("无有效接收预约（预约缺失或已释放/失效）")
    if plant is None or plant.status == "stopped":
        destination_ok = False
        blockers.append(f"目的回收厂已停收：{plant.stop_reason if plant else '不存在'}")
    eta = d.current_eta or d.planned_arrival
    if plant and eta and _to_min(eta) > _to_min(plant.receive_deadline):
        destination_ok = False
        blockers.append(f"预计 {eta} 到厂，晚于停收时间 {plant.receive_deadline}")

    all_ok = not blockers
    return {
        "all_ok": all_ok,
        "blockers": blockers,
        "checks": {
            "approval_list": approval_list_ok,
            "pack_codes_match_appointment": pack_codes_ok,
            "packaging": packaging_ok,
            "compartments": compartments_ok,
            "driver_hazmat": driver_hazmat_ok,
            "vehicle_compliant": vehicle_ok,
            "destination_window_capacity": destination_ok,
        },
        "approval_rows": approval_rows,
        "eta": eta,
        "deadline": plant.receive_deadline if plant else None,
    }


def run_precheck(db: Session, *, user: models.User, dispatch_id: int) -> models.DispatchOrder:
    d = get_dispatch(db, dispatch_id)
    checklist = evaluate_checklist(db, d)
    d.checklist = checklist
    d.checklist_at = datetime.now(timezone.utc)
    audit.log(db, user.id, "precheck_dispatch", "dispatch", d.id,
              {"all_ok": checklist["all_ok"], "blockers": checklist["blockers"]})
    db.flush()
    return d


def issue_gate_pass(
    db: Session, *, user: models.User, dispatch_id: int
) -> models.GatePass:
    """四项复核缺一不可；通过才生成门岗放行码。"""
    d = get_dispatch(db, dispatch_id)
    if d.status not in (DispatchStatus.sealed.value, DispatchStatus.cleared.value):
        raise BusinessRuleError(
            f"派车单状态 {d.status}，不能签发放行码（须先封签并复核）", code="dispatch_locked")
    checklist = evaluate_checklist(db, d)
    d.checklist = checklist
    d.checklist_at = datetime.now(timezone.utc)
    if not checklist["all_ok"]:
        db.flush()
        raise BusinessRuleError(
            "出车前复核未通过，不能生成门岗放行码：" + "；".join(checklist["blockers"]),
            code="departure_checklist_incomplete",
        )

    # 旧的有效码作废（例如换牌后重新签发）
    for old in db.scalars(select(models.GatePass).where(
            models.GatePass.dispatch_id == d.id,
            models.GatePass.status == GatePassStatus.valid.value)).all():
        old.status = GatePassStatus.invalid.value
        old.invalid_reason = "已重新签发放行码，旧码作废"

    vehicle = db.get(models.CarrierVehicle, d.vehicle_id)
    plant = db.get(models.RecyclingPlant, d.plant_id)
    gp = models.GatePass(
        code=_code("GATE"), dispatch_id=d.id,
        plate_snapshot=vehicle.plate_no, plant_id_snapshot=plant.id,
        plant_status_snapshot=plant.status, status=GatePassStatus.valid.value,
        issued_by_id=user.id,
    )
    db.add(gp)
    d.status = DispatchStatus.cleared.value
    db.flush()
    audit.log(db, user.id, "issue_gate_pass", "gate_pass", gp.id,
              {"dispatch": d.code, "plate": gp.plate_snapshot})
    db.flush()
    return gp


# ---------------- 门岗核车 / 放行出厂 ----------------

def gate_verify_and_exit(
    db: Session, *, user: models.User, code: str,
    actual_plate: str | None = None, seals_intact: bool = True,
) -> models.GatePass:
    gp = db.scalar(select(models.GatePass).where(models.GatePass.code == code))
    if not gp:
        raise NotFoundError("门岗放行码不存在")
    d = get_dispatch(db, gp.dispatch_id)
    vehicle = db.get(models.CarrierVehicle, d.vehicle_id)
    plant = db.get(models.RecyclingPlant, d.plant_id)

    if gp.status == GatePassStatus.used.value:
        raise BusinessRuleError("该放行码已使用（车辆已出厂）", code="gate_pass_used")
    if gp.status == GatePassStatus.invalid.value:
        raise BusinessRuleError(
            f"门岗放行码已失效：{gp.invalid_reason or '车牌/目的厂状态变更'}，禁止出厂",
            code="gate_pass_invalid")

    # 车牌核对：系统当前车牌、现场车牌都必须与签发快照一致
    if vehicle.plate_no != gp.plate_snapshot:
        gp.status = GatePassStatus.invalid.value
        gp.invalid_reason = f"车牌已由 {gp.plate_snapshot} 变更为 {vehicle.plate_no}"
        db.flush()
        raise BusinessRuleError(
            f"车牌与许可不符：许可绑定 {gp.plate_snapshot}，系统现牌 {vehicle.plate_no}，"
            f"旧出门许可已失效，须重新复核换发", code="plate_changed")
    if actual_plate and actual_plate != gp.plate_snapshot:
        raise BusinessRuleError(
            f"现场车牌 {actual_plate} 与放行码绑定车牌 {gp.plate_snapshot} 不符，不予放行",
            code="plate_mismatch")

    # 目的厂状态核对
    if plant.status == "stopped" or gp.plant_status_snapshot == "stopped":
        gp.status = GatePassStatus.invalid.value
        gp.invalid_reason = f"目的厂已停收：{plant.stop_reason or ''}"
        db.flush()
        raise BusinessRuleError("目的回收厂已停收，出门许可失效，不予放行",
                                code="plant_stopped")

    if not seals_intact:
        raise BusinessRuleError("门岗核验封签破损/缺失，不能出厂", code="seal_broken")

    # 出厂前再跑一次服务端硬复核（防止签发后资格变化）
    checklist = evaluate_checklist(db, d)
    d.checklist = checklist
    if not checklist["all_ok"]:
        raise BusinessRuleError(
            "出厂前复核已不满足，禁止出厂：" + "；".join(checklist["blockers"]),
            code="departure_checklist_incomplete")

    gp.status = GatePassStatus.used.value
    gp.used_at = datetime.now(timezone.utc)
    d.status = DispatchStatus.in_transit.value
    d.departed_at = datetime.now(timezone.utc)
    db.add(models.DispatchEvent(
        dispatch_id=d.id, event_type="depart", actor_id=user.id,
        note=f"门岗核车通过，车牌 {gp.plate_snapshot} 封签完好，放行出厂",
        payload={"gate_pass": gp.code, "plate": gp.plate_snapshot},
    ))
    # 实际出库：包件置为已出库
    for it in d.items:
        pack = db.get(models.Pack, it.pack_id)
        if pack:
            pack.status = PackStatus.outbound.value
    appt = db.get(models.TransportAppointment, d.appointment_id) if d.appointment_id else None
    audit.log(db, user.id, "gate_exit", "dispatch", d.id, {"gate_pass": gp.code})
    db.flush()
    return gp


# ---------------- 车牌 / 目的厂状态变更 → 旧许可失效 ----------------

def change_vehicle_plate(
    db: Session, *, user: models.User, vehicle_id: int, new_plate: str,
) -> dict:
    v = get_vehicle(db, vehicle_id)
    old_plate = v.plate_no
    if new_plate == old_plate:
        return {"vehicle": v, "invalidated_passes": 0}
    clash = db.scalar(select(models.CarrierVehicle).where(
        models.CarrierVehicle.plate_no == new_plate,
        models.CarrierVehicle.id != v.id))
    if clash:
        raise BusinessRuleError(f"车牌 {new_plate} 已登记在其他车辆上", code="plate_exists")

    history = list(v.plate_history or [])
    history.append({"from": old_plate, "to": new_plate, "changed_at": _now_iso()})
    v.plate_history = history
    v.plate_no = new_plate

    passes = db.scalars(select(models.GatePass).where(
        models.GatePass.dispatch_id.in_(
            select(models.DispatchOrder.id).where(models.DispatchOrder.vehicle_id == v.id)
        ),
        models.GatePass.status == GatePassStatus.valid.value,
    )).all()
    for gp in passes:
        gp.status = GatePassStatus.invalid.value
        gp.invalid_reason = f"车辆换牌 {old_plate} → {new_plate}，旧出门许可失效"
        d = db.get(models.DispatchOrder, gp.dispatch_id)
        _notify(
            db, kind="plate_changed", audience="carrier",
            title="临时换牌：原出门许可失效",
            message=f"车辆 {old_plate} 已临时换牌为 {new_plate}，放行码 {gp.code} 立即失效；"
                    f"须按新车牌重新核对车辆/隔舱/资质并换发门岗码后方可出厂。",
            dispatch=d,
        )
    audit.log(db, user.id, "change_plate", "vehicle", v.id,
              {"old": old_plate, "new": new_plate, "invalidated": len(passes)})
    db.flush()
    return {"vehicle": v, "invalidated_passes": len(passes), "old_plate": old_plate}


def stop_plant_early(
    db: Session, *, user: models.User, plant_code: str, reason: str,
) -> dict:
    plant = get_plant(db, plant_code)
    plant.status = "stopped"
    plant.stop_reason = reason

    # 1) 该目的厂所有未使用的有效放行码作废
    passes = db.scalars(select(models.GatePass).where(
        models.GatePass.plant_id_snapshot == plant.id,
        models.GatePass.status == GatePassStatus.valid.value,
    )).all()
    for gp in passes:
        gp.status = GatePassStatus.invalid.value
        gp.invalid_reason = f"目的厂提前停收：{reason}"

    # 2) 当日仍占用容量的预约全部释放，并通知改约
    appts = db.scalars(select(models.TransportAppointment).where(
        models.TransportAppointment.plant_id == plant.id,
        models.TransportAppointment.service_day == "当日",
        models.TransportAppointment.status.in_(_CAPACITY_HOLDING),
    )).all()
    released = []
    for a in appts:
        linked = db.scalar(select(models.DispatchOrder).where(
            models.DispatchOrder.appointment_id == a.id))
        release_appointment(db, appt=a, reason=f"回收厂提前停收：{reason}", user=user)
        released.append(a.code)
        if linked and linked.status in (
            DispatchStatus.draft.value, DispatchStatus.sealed.value,
            DispatchStatus.cleared.value,
        ):
            linked.status = DispatchStatus.needs_rebook.value
        if linked:
            db.add(models.DispatchEvent(
                dispatch_id=linked.id, event_type="plant_stopped", actor_id=user.id,
                note=f"目的厂提前停收：{reason}；预约 {a.code} 已释放，原预约不再有效",
            ))
            _notify(
                db, kind="plant_stopped", audience="carrier",
                title="目的厂提前停收，原预约失效",
                message=f"{plant.name} 已提前停收（{reason}），预约 {a.code} 已释放、"
                        f"门岗许可失效，承运端不得再显示原预约有效；在途车辆请听调度安排退回或改约。",
                appointment=a, dispatch=linked,
            )

    audit.log(db, user.id, "stop_plant_early", "plant", plant.id,
              {"reason": reason, "passes": len(passes), "appointments": released})
    db.flush()
    return {"plant": plant, "invalidated_passes": len(passes),
            "released_appointments": released}


# ---------------- 途中改道 / 事故 ----------------

def assess_reroute(
    db: Session, d: models.DispatchOrder, detour_zones: list[str], extra_minutes: int,
) -> dict:
    plant = db.get(models.RecyclingPlant, d.plant_id)
    base_eta = d.current_eta or d.planned_arrival or "00:00"
    new_eta = add_minutes(base_eta, extra_minutes)
    illegal = [z for z in detour_zones if z not in plant.permitted_zones]
    area_ok = not illegal
    plant_open = plant.status != "stopped"
    window_ok = _to_min(new_eta) <= _to_min(plant.receive_deadline)
    feasible = area_ok and window_ok and plant_open
    reasons = []
    if not area_ok:
        reasons.append(f"绕行路线含许可区域外道路 {illegal}，许可区域 {plant.permitted_zones}")
    if not window_ok:
        reasons.append(f"绕行后 {new_eta} 到厂，晚于停收时间 {plant.receive_deadline}，赶不上收货窗")
    if not plant_open:
        reasons.append(f"目的厂已停收：{plant.stop_reason or ''}")
    return {
        "feasible": feasible, "area_ok": area_ok, "window_ok": window_ok,
        "plant_open": plant_open, "illegal_zones": illegal,
        "base_eta": base_eta, "extra_minutes": extra_minutes, "new_eta": new_eta,
        "deadline": plant.receive_deadline, "reasons": reasons,
        "detour_zones": detour_zones,
    }


def report_road_closure(
    db: Session, *, user: models.User, dispatch_id: int,
    closed_road: str = "", detour_zones: list[str], extra_minutes: int, note: str = "",
) -> dict:
    """道路临时封闭的调度判断与处置。

    * 绕行路线超出许可区域 → 409 route_outside_permitted_area，本次绕行不生效，可另拟路线。
    * 区域合法但赶不上收货窗/厂已停收 → 释放接收容量、通知仓库改约，原预约置失效，
      派车单 needs_rebook，承运端原预约不再有效。
    * 仍在区域且赶得上 → 采纳改道，更新路线与 ETA。
    """
    d = get_dispatch(db, dispatch_id)
    if d.status not in (DispatchStatus.in_transit.value, DispatchStatus.rerouted.value):
        raise BusinessRuleError(
            f"派车单状态 {d.status}，只有在途车辆可上报道路封闭/改道", code="not_in_transit")

    assessment = assess_reroute(db, d, detour_zones, extra_minutes)
    appt = db.get(models.TransportAppointment, d.appointment_id) if d.appointment_id else None
    db.add(models.DispatchEvent(
        dispatch_id=d.id, event_type="road_closure", actor_id=user.id,
        note=f"道路封闭：{closed_road or '临时封闭'}。{note}",
        payload={"closed_road": closed_road, **assessment},
    ))

    # 区域不合法：拒绝该绕行方案（不释放、不改 ETA），调度可重新选线
    if not assessment["area_ok"]:
        audit.log(db, user.id, "reroute_rejected_area", "dispatch", d.id, assessment)
        db.flush()
        raise BusinessRuleError(
            "绕行方案超出许可行驶区域，不能采纳：" + "；".join(assessment["reasons"]),
            code="route_outside_permitted_area")

    # 区域合法但赶不上窗口：必须释放容量 + 通知改约，不能让承运端继续显示原预约有效
    if not assessment["feasible"]:
        if appt and appt.status in _CAPACITY_HOLDING:
            release_appointment(
                db, appt=appt,
                reason=f"道路封闭（{closed_road or '临时封路'}）绕行后 {assessment['new_eta']} "
                       f"到厂，赶不上 {assessment['deadline']} 收货窗",
                user=user,
            )
        d.status = DispatchStatus.needs_rebook.value
        db.add(models.DispatchEvent(
            dispatch_id=d.id, event_type="rebook_required", actor_id=user.id,
            note="绕行仍无法在收货窗内到厂，已释放接收容量并通知仓库改约",
            payload=assessment,
        ))
        _notify(
            db, kind="rebook", audience="carrier",
            title="赶不上收货窗：原预约失效，等待改约/退回指令",
            message=f"派车单 {d.code} 因封路绕行后预计 {assessment['new_eta']} 到厂，"
                    f"晚于 {assessment['deadline']}。接收容量已释放，原预约 {appt.code if appt else ''} "
                    f"已失效，请承运端停止按原预约行驶，等待仓库改约或退回指令。",
            appointment=appt, dispatch=d,
        )
        audit.log(db, user.id, "reroute_missed_window", "dispatch", d.id, assessment)
        db.flush()
        return {"decision": "rebook_required", "assessment": assessment,
                "appointment_status": appt.status if appt else None, "dispatch": d}

    # 可行：采纳改道
    d.route_zones = detour_zones
    d.current_eta = assessment["new_eta"]
    d.reroute_count += 1
    d.status = DispatchStatus.rerouted.value
    db.add(models.DispatchEvent(
        dispatch_id=d.id, event_type="reroute", actor_id=user.id,
        note=f"采纳绕行 {detour_zones}，增加 {extra_minutes} 分钟，新 ETA {assessment['new_eta']}",
        payload=assessment,
    ))
    _notify(
        db, kind="rerouted", audience="carrier",
        title="改道已核准",
        message=f"派车单 {d.code} 新路线仍在许可区域内，预计 {assessment['new_eta']} 到厂，"
                f"早于停收 {assessment['deadline']}，可按新路线行驶。",
        dispatch=d,
    )
    audit.log(db, user.id, "reroute_applied", "dispatch", d.id, assessment)
    db.flush()
    return {"decision": "rerouted", "assessment": assessment,
            "appointment_status": appt.status if appt else None, "dispatch": d}


def report_accident(
    db: Session, *, user: models.User, dispatch_id: int, description: str,
) -> models.DispatchOrder:
    d = get_dispatch(db, dispatch_id)
    if d.status not in (
        DispatchStatus.in_transit.value, DispatchStatus.rerouted.value,
        DispatchStatus.needs_rebook.value, DispatchStatus.arrived.value,
    ):
        raise BusinessRuleError(f"派车单状态 {d.status}，不能上报途中事故", code="bad_status")
    d.status = DispatchStatus.accident.value
    db.add(models.DispatchEvent(
        dispatch_id=d.id, event_type="accident", actor_id=user.id,
        note=description, payload={},
    ))
    _notify(
        db, kind="accident", audience="warehouse",
        title="运输途中发生事故",
        message=f"派车单 {d.code} 报告事故：{description}。请评估货物状态并决定退回/救援，"
                f"退回包必须回仓再验，不得直接放行。",
        dispatch=d,
    )
    audit.log(db, user.id, "report_accident", "dispatch", d.id, {"description": description})
    db.flush()
    return d


# ---------------- 到厂 / 接收 / 拒收 ----------------

def arrive_at_plant(
    db: Session, *, user: models.User, dispatch_id: int, actual_time: str | None = None,
) -> models.DispatchOrder:
    d = get_dispatch(db, dispatch_id)
    if d.status not in (DispatchStatus.in_transit.value, DispatchStatus.rerouted.value):
        raise BusinessRuleError(f"派车单状态 {d.status}，不能报到厂", code="bad_status")
    plant = db.get(models.RecyclingPlant, d.plant_id)
    appt = db.get(models.TransportAppointment, d.appointment_id) if d.appointment_id else None
    if plant.status == "stopped":
        raise BusinessRuleError(f"回收厂已停收：{plant.stop_reason or ''}", code="plant_stopped")
    if not appt or appt.status != AppointmentStatus.booked.value:
        raise BusinessRuleError("预约已释放/失效，不能按原预约到厂交接",
                                code="appointment_invalid")
    at = actual_time or d.current_eta
    if at and _to_min(at) > _to_min(plant.receive_deadline):
        raise BusinessRuleError(
            f"实际到厂 {at} 晚于停收时间 {plant.receive_deadline}，厂方无法接收",
            code="outside_receive_window")
    d.status = DispatchStatus.arrived.value
    appt.status = AppointmentStatus.arrived.value
    db.add(models.DispatchEvent(
        dispatch_id=d.id, event_type="arrive", actor_id=user.id,
        note=f"车辆到厂，报到时间 {at}", payload={"actual_time": at},
    ))
    audit.log(db, user.id, "arrive_plant", "dispatch", d.id, {"time": at})
    db.flush()
    return d


def plant_decision(
    db: Session, *, user: models.User, dispatch_id: int,
    decisions: list[dict], receiver_name: str = "",
) -> dict:
    """回收厂逐包接收/拒收。拒收包容量相应核减，拒收包须退回回仓再验。"""
    d = get_dispatch(db, dispatch_id)
    if d.status != DispatchStatus.arrived.value:
        raise BusinessRuleError("只有已到厂（arrived）的派车单可以做接收/拒收", code="bad_status")
    appt = db.get(models.TransportAppointment, d.appointment_id)
    by_serial = {x.get("serial_no"): x for x in decisions}

    accepted, rejected = [], []
    for it in d.items:
        dec = by_serial.get(it.pack_serial)
        if dec is None or dec.get("action") not in ("accepted", "rejected"):
            raise BusinessRuleError(
                f"缺少包 {it.pack_serial} 的接收决定（accepted/rejected），须逐包交接",
                code="decision_incomplete")
        action = dec["action"]
        reason = (dec.get("reason") or "").strip()
        if action == "accepted":
            it.item_status = DispatchItemStatus.accepted.value
            accepted.append(it.pack_serial)
        else:
            if not reason:
                raise BusinessRuleError(f"拒收包 {it.pack_serial} 必须填写拒收原因",
                                        code="reject_reason_required")
            it.item_status = DispatchItemStatus.rejected.value
            it.reject_reason = reason
            rejected.append(it.pack_serial)
            _notify(
                db, kind="return_reinspect", audience="warehouse",
                title="回收厂拒收，待退回回仓再验",
                message=f"包 {it.pack_serial} 被 {receiver_name or '回收厂'} 拒收：{reason}。"
                        f"请安排退回；回仓后必须重新检测/复检，合格前不得再次发运。",
                appointment=appt, dispatch=d,
            )

    appt.accepted_count = len(accepted)
    appt.rejected_count = len(rejected)
    appt.status = AppointmentStatus.completed.value  # 容量只核销 accepted_count

    if rejected:
        d.status = DispatchStatus.rejected.value
        _notify(
            db, kind="capacity_released", audience="dispatch",
            title="拒收包对应接收容量已核减/释放",
            message=f"派车单 {d.code}：接收 {len(accepted)} 包 {accepted}，"
                    f"拒收 {len(rejected)} 包 {rejected}；拒收包不计入接收容量，可另行预约补送。",
            appointment=appt, dispatch=d,
        )
    else:
        d.status = DispatchStatus.received.value

    db.add(models.DispatchEvent(
        dispatch_id=d.id, event_type="plant_decision", actor_id=user.id,
        note=f"厂方交接：接收 {accepted}；拒收 {rejected}",
        payload={"accepted": accepted, "rejected": rejected,
                 "decisions": decisions, "receiver": receiver_name},
    ))
    audit.log(db, user.id, "plant_decision", "dispatch", d.id,
              {"accepted": accepted, "rejected": rejected})
    db.flush()
    return {"dispatch": d, "accepted": accepted, "rejected": rejected}


# ---------------- 退回 / 回仓再验 ----------------

def initiate_return(
    db: Session, *, user: models.User, dispatch_id: int, reason: str,
) -> models.DispatchOrder:
    d = get_dispatch(db, dispatch_id)
    if d.status not in (
        DispatchStatus.rejected.value, DispatchStatus.accident.value,
        DispatchStatus.in_transit.value, DispatchStatus.rerouted.value,
        DispatchStatus.needs_rebook.value, DispatchStatus.arrived.value,
    ):
        raise BusinessRuleError(f"派车单状态 {d.status}，不能发起退回", code="bad_status")
    d.status = DispatchStatus.returning.value

    # 厂方尚未完成交接 → 预约容量整单释放（已部分接收的 completed 单已按 accepted 核减）
    appt = db.get(models.TransportAppointment, d.appointment_id) if d.appointment_id else None
    if appt and appt.status in _CAPACITY_HOLDING:
        release_appointment(
            db, appt=appt, reason=f"货物退回：{reason}", user=user)

    db.add(models.DispatchEvent(
        dispatch_id=d.id, event_type="return_started", actor_id=user.id,
        note=f"安排原车/原车组退回：{reason}", payload={"reason": reason},
    ))
    _notify(
        db, kind="return_reinspect", audience="warehouse",
        title="已出库包正在退回",
        message=f"派车单 {d.code} 因「{reason}」退回；货到仓库后请核对封签/包码并执行回仓再验。",
        dispatch=d,
    )
    audit.log(db, user.id, "initiate_return", "dispatch", d.id, {"reason": reason})
    db.flush()
    return d


def receive_return_to_warehouse(
    db: Session, *, user: models.User, dispatch_id: int, note: str = "",
) -> dict:
    d = get_dispatch(db, dispatch_id)
    if d.status != DispatchStatus.returning.value:
        raise BusinessRuleError("只有退回在途（returning）的派车单可确认回仓", code="bad_status")

    returned_serials = []
    for it in d.items:
        # 厂方已接收的包不退回；其余（拒收 / 未交接的 loaded）全部回仓
        if it.item_status == DispatchItemStatus.accepted.value:
            continue
        it.item_status = DispatchItemStatus.returned.value
        pack = db.get(models.Pack, it.pack_id)
        if pack:
            pack.status = PackStatus.pending_inspection.value
            pack.frozen = True  # 退回包先冻结待复检，不能直接再运
        returned_serials.append(it.pack_serial)

    d.status = DispatchStatus.returned.value
    # 兜底：若预约仍占用容量则释放
    appt = db.get(models.TransportAppointment, d.appointment_id) if d.appointment_id else None
    if appt and appt.status in _CAPACITY_HOLDING:
        release_appointment(db, appt=appt, reason="已出库包退回回仓", user=user)

    db.add(models.DispatchEvent(
        dispatch_id=d.id, event_type="return_received", actor_id=user.id,
        note=f"退回包已回仓待再验：{returned_serials}。{note}",
        payload={"returned": returned_serials},
    ))
    _notify(
        db, kind="return_reinspect", audience="safety",
        title="退回包已回仓，等待重新验收/复检",
        message=f"包 {returned_serials} 已退回并冻结，状态置为待检；"
                f"请用有效校准设备完成绝缘等复检，合格并重新批准回收后才可再次预约发运。",
        dispatch=d,
    )
    audit.log(db, user.id, "receive_return", "dispatch", d.id,
              {"returned": returned_serials})
    db.flush()
    return {"dispatch": d, "returned_serials": returned_serials}


def reinspect_returned_pack(
    db: Session, *, user: models.User, serial_no: str, device_no: str,
    insulation_pass: bool, bms_reading_ok: bool = True, note: str = "",
) -> dict:
    """回仓再验：记录复检回执。合格→解冻恢复待回收（原回收批准仍有效时）；
    不合格→隔离冻结并作废旧回收批准。"""
    pack = db.scalar(select(models.Pack).where(models.Pack.serial_no == serial_no))
    if not pack:
        raise NotFoundError(f"包 {serial_no} 不存在")
    item = db.scalar(
        select(models.DispatchItem).where(
            models.DispatchItem.pack_id == pack.id,
            models.DispatchItem.item_status == DispatchItemStatus.returned.value,
        ).order_by(models.DispatchItem.id.desc())
    )
    if not item:
        raise BusinessRuleError(
            f"包 {serial_no} 没有“已回仓待再验”的退回记录，不能做回仓再验",
            code="not_returned")

    device = db.scalar(select(models.Device).where(models.Device.device_no == device_no))
    if not device:
        raise NotFoundError(f"检测设备 {device_no} 不存在")

    record = models.InspectionRecord(
        pack_id=pack.id, device_id=device.id, is_reinspection=True,
        insulation_pass=insulation_pass, bms_reading_ok=bms_reading_ok,
        result="pass" if insulation_pass and bms_reading_ok else "fail",
        inspector_id=user.id, note=f"回仓再验：{note}",
    )
    db.add(record)

    passed = record.result == "pass"
    if passed:
        item.item_status = DispatchItemStatus.reinspect_pass.value
        pack.frozen = False
        # 若仍有有效回收批准，恢复待回收，可重新预约；否则回到待审批
        active_recycle = db.scalar(
            select(models.Approval).where(
                models.Approval.pack_id == pack.id,
                models.Approval.decision == "recycle",
                models.Approval.status == ReleaseStatus.active.value,
            )
        )
        pack.status = (PackStatus.pending_recycle.value if active_recycle
                       else PackStatus.pending_approval.value)
        title = "回仓再验合格，重新具备发运条件"
        msg = f"包 {serial_no} 回仓复检合格，已解冻并恢复 {pack.status}，可重新预约运输。"
    else:
        item.item_status = DispatchItemStatus.reinspect_fail.value
        pack.status = PackStatus.quarantined.value
        pack.frozen = True
        for a in db.scalars(select(models.Approval).where(
                models.Approval.pack_id == pack.id,
                models.Approval.status == ReleaseStatus.active.value)).all():
            a.status = ReleaseStatus.voided.value
            a.voided_reason = "退回后回仓再验不合格，回收批准作废"
            a.voided_at = datetime.now(timezone.utc)
        title = "回仓再验不合格，重新隔离"
        msg = f"包 {serial_no} 回仓复检不合格，已隔离冻结，原回收批准作废，须进一步处置。"

    # 若该派车单所有非在途件都已有终态，推进派车单为 reinspected
    d = db.get(models.DispatchOrder, item.dispatch_id)
    terminal = {
        DispatchItemStatus.accepted.value,
        DispatchItemStatus.reinspect_pass.value,
        DispatchItemStatus.reinspect_fail.value,
    }
    if all(i.item_status in terminal for i in d.items):
        d.status = DispatchStatus.reinspected.value

    _notify(db, kind="reinspect_result", audience="warehouse", title=title, message=msg,
            dispatch=d)
    audit.log(db, user.id, "reinspect_returned", "pack", pack.id,
              {"passed": passed, "device": device_no})
    db.flush()
    return {"passed": passed, "pack_status": pack.status, "frozen": pack.frozen,
            "inspection_id": record.id}


# ---------------- 两种合规排法（只读验收，不写库） ----------------

def verify_arrangement(
    db: Session, *, mode: str,
    plant_code: str = "PLANT-GY",
    pack_serials: list[str] | None = None,
) -> dict:
    """验收两种合规排法的到厂时间、包件归属与车辆占用。纯计算，不产生数据。"""
    plant = get_plant(db, plant_code)
    serials = pack_serials or ["RCP-1", "RCP-2"]
    elig = {s: pack_transport_eligibility(db, s) for s in (serials + ["RCP-3"])}

    def _vehicle(code: str, fallback_plate: str):
        v = db.scalar(select(models.CarrierVehicle).where(models.CarrierVehicle.code == code))
        return (v.plate_no if v else fallback_plate)

    driver = db.scalar(select(models.CarrierDriver).where(
        models.CarrierDriver.license_no == "DRV-HAZ-001"))
    driver_name = driver.name if driver else "（危品司机）"

    trips: list[dict] = []
    if mode == "two_single":
        specs = [
            ("VEH-S1", _vehicle("VEH-S1", "2026-京A·危单01"), "13:00", serials[0], "C1"),
            ("VEH-S2", _vehicle("VEH-S2", "2026-京A·危单02"), "13:00", serials[1], "C1"),
        ]
        for code, plate, dep, serial, comp in specs:
            eta = add_minutes(dep, plant.travel_minutes)
            trips.append({
                "vehicle_code": code, "plate_no": plate, "vehicle_kind": "single",
                "driver": driver_name, "depart_time": dep, "arrival_time": eta,
                "arrives_before_deadline": _to_min(eta) <= _to_min(plant.receive_deadline),
                "assignments": [{"pack_serial": serial, "compartment": comp,
                                 "seal_policy": "逐包单独封签（一封到底，责任边界直观）",
                                 "eligible": elig.get(serial, {}).get("eligible", False)}],
                "occupancy": {"packs": 1, "compartments_used": 1, "compartments_total": 1},
            })
        totals = {"vehicle_count": 2, "trip_count": 2, "pack_count": 2,
                  "compartments_used": 2}
        note = "两辆车各装一包、逐包单独封签；责任边界直观，但占用两次出车/两辆车。"
    elif mode == "dual_split":
        dep = "13:10"
        eta = add_minutes(dep, plant.travel_minutes)
        trips.append({
            "vehicle_code": "VEH-D1",
            "plate_no": _vehicle("VEH-D1", "2026-京A·危双01"),
            "vehicle_kind": "dual",
            "driver": driver_name, "depart_time": dep, "arrival_time": eta,
            "arrives_before_deadline": _to_min(eta) <= _to_min(plant.receive_deadline),
            "mixed_load_allowed": True,
            "assignments": [
                {"pack_serial": serials[0], "compartment": "C1",
                 "seal_policy": "独立封签 SEAL，与 C2 物理隔舱",
                 "eligible": elig.get(serials[0], {}).get("eligible", False)},
                {"pack_serial": serials[1], "compartment": "C2",
                 "seal_policy": "独立封签 SEAL，与 C1 物理隔舱",
                 "eligible": elig.get(serials[1], {}).get("eligible", False)},
            ],
            "occupancy": {"packs": 2, "compartments_used": 2, "compartments_total": 2},
        })
        totals = {"vehicle_count": 1, "trip_count": 1, "pack_count": 2,
                  "compartments_used": 2}
        note = "一辆双隔舱车两包分舱、各自封签，规则允许混运时合并，省一辆车；" \
               "须逐项核对舱位、包码与接收容量。"
    else:
        raise BusinessRuleError("mode 只能是 two_single 或 dual_split", code="bad_mode")

    cap = capacity_snapshot(db, plant, "当日")
    all_packs_eligible = all(elig.get(s, {}).get("eligible") for s in serials)
    arrivals_ok = all(t["arrives_before_deadline"] for t in trips)
    capacity_ok = len(serials) <= plant.daily_capacity - cap["occupied"] or cap["remaining"] >= len(serials)
    compliant = all_packs_eligible and arrivals_ok and len(serials) <= plant.daily_capacity

    return {
        "mode": mode, "note": note,
        "plant": {"code": plant.code, "name": plant.name,
                  "receive_deadline": plant.receive_deadline,
                  "travel_minutes": plant.travel_minutes,
                  "capacity": plant.daily_capacity},
        "capacity_now": cap,
        "trips": trips, "totals": totals,
        "checks": {
            "all_packs_have_recycle_approval": all_packs_eligible,
            "all_arrive_before_deadline": arrivals_ok,
            "within_receiving_capacity": len(serials) <= plant.daily_capacity,
            "compliant_arrangement": compliant,
        },
        "pack_eligibility": elig,
        "guardrails": {
            "ordinary_box_truck_allowed": False,
            "ordinary_box_reason": "普通厢车不具备危品适运条件，派车阶段即 409 ordinary_vehicle_forbidden",
            "ride_along_pack": "RCP-3",
            "ride_along_eligible": elig.get("RCP-3", {}).get("eligible"),
            "ride_along_reasons": elig.get("RCP-3", {}).get("reasons"),
            "ride_along_rule": "待复检包资格逐包判定，同车 RCP-1/RCP-2 合格不能使其搭车放行",
        },
    }
