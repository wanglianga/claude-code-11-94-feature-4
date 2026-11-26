"""初始化种子数据：角色账号、检测设备、样例批次 L-7（P-1~P-4）、
Feature 4 运输交接链场景（回收厂/车辆/司机/R-T 三包）。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .enums import PackStatus
from .services import receiving, safety
from .services.errors import BusinessRuleError

SEED_USERS = [
    ("u_receiver", "王接收", "receiver", "收货一班"),
    ("u_dismantler", "李拆解", "dismantler", "拆解一班"),
    ("u_dismantler2", "赵拆解", "dismantler", "拆解二班"),
    ("u_safety", "陈安全", "safety", "安全工程组"),
    ("u_warehouse", "孙仓储", "warehouse", "仓储班"),
    ("u_downstream", "周买家", "downstream", "华东储能公司"),
    ("u_dispatch", "程调度", "dispatcher", "运输调度组"),
    ("u_gate", "卫门岗", "gate", "门岗班"),
    ("u_plant", "厂收货", "plant", "绿源回收厂"),
    ("u_admin", "管理员", "admin", "中心管理组"),
]


def ensure_users(db: Session) -> dict[str, models.User]:
    user_map: dict[str, models.User] = {}
    for username, display_name, role, team in SEED_USERS:
        u = db.scalar(select(models.User).where(models.User.username == username))
        if not u:
            u = models.User(username=username, display_name=display_name, role=role, team=team)
            db.add(u)
        user_map[username] = u
    db.flush()
    return user_map


def _ensure_devices(db: Session) -> tuple[models.Device, models.Device]:
    now = datetime.now(timezone.utc)
    dev_ok = db.scalar(select(models.Device).where(models.Device.device_no == "DEV-OK"))
    if not dev_ok:
        dev_ok = models.Device(device_no="DEV-OK", name="绝缘/BMS 综合检测台 A",
                               calibrated_until=now + timedelta(days=365))
        db.add(dev_ok)
    dev_exp = db.scalar(select(models.Device).where(models.Device.device_no == "DEV-EXPIRED"))
    if not dev_exp:
        dev_exp = models.Device(device_no="DEV-EXPIRED", name="旧检测台 B（校准过期）",
                                calibrated_until=now - timedelta(days=30))
        db.add(dev_exp)
    db.flush()
    return dev_ok, dev_exp


def seed_transport(db: Session, user_map: dict[str, models.User],
                   dev_ok: models.Device) -> dict:
    """播种 Feature 4 场景。幂等：主数据按 code 存在即跳过，R-T 包按序列号跳过。"""
    out = {"plant": None, "vehicles": [], "drivers": [], "rt_packs": []}

    plant = db.scalar(select(models.RecyclingPlant).where(
        models.RecyclingPlant.code == "PLANT-GY"))
    if not plant:
        plant = models.RecyclingPlant(
            code="PLANT-GY", name="绿源合规回收厂（城东）",
            receive_deadline="14:00", daily_capacity=2, travel_minutes=20,
            permitted_zones=["Z-NORTH", "Z-EAST", "G107-AUX"],
            status="open",
        )
        db.add(plant)
    out["plant"] = plant.code

    vehicle_specs = [
        ("VEH-S1", "2026-京A·危单01", "single", 1, True, False),
        ("VEH-S2", "2026-京A·危单02", "single", 1, True, False),
        ("VEH-D1", "2026-京A·危双01", "dual", 2, True, True),
        ("VEH-BOX", "2026-京A·普通厢09", "box", 1, False, False),
    ]
    for code, plate, kind, comps, hazmat, mixed in vehicle_specs:
        v = db.scalar(select(models.CarrierVehicle).where(models.CarrierVehicle.code == code))
        if not v:
            v = models.CarrierVehicle(
                code=code, plate_no=plate, kind=kind, compartment_count=comps,
                hazmat_capable=hazmat, mixed_load_allowed=mixed)
            db.add(v)
        out["vehicles"].append(code)

    now = datetime.now(timezone.utc)
    driver_specs = [
        ("DRV-HAZ-001", "马卫国", True, "HAZ-CERT-001", now + timedelta(days=365)),
        ("DRV-NOHAZ", "钱普通", False, None, None),
        ("DRV-EXP", "冯过期", True, "HAZ-CERT-EXP", now - timedelta(days=10)),
    ]
    for lic, name, certified, cert_no, valid_until in driver_specs:
        drv = db.scalar(select(models.CarrierDriver).where(
            models.CarrierDriver.license_no == lic))
        if not drv:
            drv = models.CarrierDriver(
                name=name, license_no=lic, hazmat_certified=certified,
                hazmat_cert_no=cert_no, cert_valid_until=valid_until)
            db.add(drv)
        out["drivers"].append(lic)
    db.flush()

    # R-T 批次三包：RCP-1/RCP-2 已检合格并批准回收；RCP-3 绝缘待复检。
    if db.scalar(select(models.Pack).where(models.Pack.serial_no == "RCP-1")):
        out["rt_packs"] = ["RCP-1", "RCP-2", "RCP-3"]
        return out

    receiver = user_map["u_receiver"]
    safety_user = user_map["u_safety"]
    common = dict(batch_no="R-T", oem="远景车企", source_vehicle="车辆 VIN-RT-当日",
                  scan_payload="scanner-v1")
    for serial, slot in (("RCP-1", "Q-R-01"), ("RCP-2", "Q-R-02"), ("RCP-3", "Q-R-03")):
        receiving.receive_pack(
            db, user=receiver, serial_no=serial, quarantine_slot=slot,
            responsible_team="收货一班", events=[], **common,
        )
    db.flush()

    # 前两包：绝缘/BMS 合格 → 有效回收批准（状态 pending_recycle）。
    # 这里直接建 Approval 而不走 safety.approve()，以免生成仓库拣货单、
    # 改变既有“仓库拣货/L-7 全局快照”用例对初始数据的假设；运输链有独立派车封签流程。
    from .enums import ReleaseStatus
    for serial in ("RCP-1", "RCP-2"):
        pack = db.scalar(select(models.Pack).where(models.Pack.serial_no == serial))
        db.add(models.InspectionRecord(
            pack_id=pack.id, device_id=dev_ok.id, is_reinspection=False,
            insulation_pass=True, bms_reading_ok=True, result="pass",
            inspector_id=safety_user.id, note="出厂/出库前检测合格",
        ))
        db.add(models.Approval(
            pack_id=pack.id, version=1, decision="recycle",
            status=ReleaseStatus.active.value, approver_id=safety_user.id,
            rationale="检测合格，批准送往绿源回收厂回收",
        ))
        pack.status = PackStatus.pending_recycle.value
    db.flush()

    # 第三包：绝缘未过，置待检（绝缘待复检），不做回收批准
    p3 = db.scalar(select(models.Pack).where(models.Pack.serial_no == "RCP-3"))
    db.add(models.InspectionRecord(
        pack_id=p3.id, device_id=dev_ok.id, is_reinspection=False,
        insulation_pass=False, bms_reading_ok=True, result="fail",
        inspector_id=safety_user.id, note="绝缘电阻偏低，待复检确认",
    ))
    p3.status = PackStatus.pending_inspection.value
    db.flush()

    out["rt_packs"] = ["RCP-1", "RCP-2", "RCP-3"]
    return out


def seed(db: Session) -> dict:
    created = {"users": 0, "devices": 0, "batch": None, "packs": []}
    before = len(db.scalars(select(models.User)).all())
    user_map = ensure_users(db)
    created["users"] = len(SEED_USERS) - before

    dev_ok, _ = _ensure_devices(db)
    seed_transport(db, user_map, dev_ok)

    if db.scalar(select(models.Batch).where(models.Batch.batch_no == "L-7")):
        db.commit()
        created["batch"] = "L-7 已存在，跳过场景播种"
        return created

    receiver = user_map["u_receiver"]
    common = dict(batch_no="L-7", oem="远景车企", source_vehicle="车辆 VIN-L7-2026",
                  scan_payload="scanner-v1")
    # P-1：碰撞记录且未复检
    p1, _, _ = receiving.receive_pack(
        db, user=receiver, serial_no="P-1",
        quarantine_slot="Q-A-01", responsible_team="收货一班",
        events=[{"event_type": "collision", "description": "运输途中右侧碰撞",
                 "source_doc": "COL-2026-001", "case_closed": False}],
        **common,
    )
    # P-2~P-4：身份链完整、无共同热事件
    for idx, slot in enumerate(("Q-A-02", "Q-A-03", "Q-A-04"), start=2):
        receiving.receive_pack(
            db, user=receiver, serial_no=f"P-{idx}",
            quarantine_slot=slot, responsible_team="收货一班", events=[], **common,
        )
    db.flush()

    # P-2~P-4 检测合格（合格设备、绝缘通过、BMS 正常）
    for serial in ("P-2", "P-3", "P-4"):
        pack = db.scalar(select(models.Pack).where(models.Pack.serial_no == serial))
        rec = models.InspectionRecord(
            pack_id=pack.id, device_id=dev_ok.id, is_reinspection=False,
            insulation_pass=True, bms_reading_ok=True, result="pass",
            inspector_id=user_map["u_safety"].id, note="出厂初检合格",
        )
        db.add(rec)
        pack.status = PackStatus.pending_approval.value
    db.commit()

    created["batch"] = "L-7"
    created["packs"] = ["P-1", "P-2", "P-3", "P-4"]
    return created


def reset_transport_seed(db: Session) -> dict:
    """清空运输交接链演练数据并恢复初始 R-T 场景（供前端“重置场景”与演示使用）。"""
    from sqlalchemy import delete as sa_delete
    from sqlalchemy import update as sa_update

    # 1) 运输链事务数据：严格“先子表后父表”，每张表删除立即落库，避免外键违约。
    #    通知同时引用预约与派车单，必须在二者之前删除。
    ordered_models = (
        models.GatePass,              # -> dispatch / plant
        models.DispatchEvent,         # -> dispatch
        models.DispatchItem,          # -> dispatch / pack
        models.CarrierNotification,   # -> appointment / dispatch
        models.DispatchOrder,         # -> appointment / plant / vehicle / driver
    )
    for model in ordered_models:
        db.execute(sa_delete(model))
        db.flush()
    # 预约存在自引用改约外键，先解除再删
    db.execute(sa_update(models.TransportAppointment).values(rebook_from_id=None))
    db.flush()
    db.execute(sa_delete(models.TransportAppointment))
    db.flush()

    # 2) R-T 三包及其关联数据（同样先子后父）
    rt_pack_ids = [p.id for p in db.scalars(
        select(models.Pack).where(models.Pack.serial_no.like("RCP-%"))).all()]
    if rt_pack_ids:
        pack_scoped_models = (
            models.PickingOrder,       # -> approval / pack
            models.InspectionRecord,
            models.Approval,
            models.TransportEvent,
            models.QuarantineRecord,
            models.Receipt,
            models.RecycleWeighing,
        )
        for model in pack_scoped_models:
            db.execute(sa_delete(model).where(model.pack_id.in_(rt_pack_ids)))
            db.flush()
        db.execute(sa_delete(models.Pack).where(models.Pack.id.in_(rt_pack_ids)))
        db.flush()
    rt_batch = db.scalar(select(models.Batch).where(models.Batch.batch_no == "R-T"))
    if rt_batch:
        db.delete(rt_batch)
        db.flush()

    # 3) 主数据重建（车牌可能在演练中被修改）；事务/预约数据已清空，无外键引用
    for model in (models.CarrierDriver, models.CarrierVehicle, models.RecyclingPlant):
        db.execute(sa_delete(model))
        db.flush()

    user_map = ensure_users(db)
    dev_ok, _ = _ensure_devices(db)
    summary = seed_transport(db, user_map, dev_ok)
    db.flush()
    return {"reset": True, **summary}
