"""Pydantic 请求/响应模型"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


# ---------- auth ----------
class LoginIn(BaseModel):
    username: str


class UserOut(BaseModel):
    id: int
    username: str
    display_name: str
    role: str
    team: str | None = None


# ---------- receiving ----------
class TransportEventIn(BaseModel):
    event_type: str = Field(description="collision|water|thermal")
    description: str = ""
    source_doc: str = ""
    case_closed: bool = False


class ReceiveIn(BaseModel):
    batch_no: str
    serial_no: str
    oem: str
    source_vehicle: str
    scan_payload: str = "sim-scanner"
    quarantine_slot: str | None = None
    responsible_team: str | None = None
    events: list[TransportEventIn] = []
    notes: str = ""


class FreezeBatchIn(BaseModel):
    batch_no: str
    reason: str


class QuarantinePackIn(BaseModel):
    serial_no: str
    reason: str


class ReleaseQuarantineIn(BaseModel):
    serial_no: str
    note: str = ""


class UnfreezeBatchIn(BaseModel):
    batch_no: str
    note: str = ""


# ---------- dismantling ----------
class WorkOrderIn(BaseModel):
    serial_no: str
    note: str = ""


class LinkModuleIn(BaseModel):
    work_order_id: int
    module_serial: str
    witness1: str
    witness2: str


class UnknownModuleIn(BaseModel):
    work_order_id: int
    module_serial: str
    reason: str


class ResolveUnknownIn(BaseModel):
    module_serial: str
    parent_serial: str


class RelabelIn(BaseModel):
    entity_type: str = Field(description="pack|module")
    old_serial: str
    new_serial: str
    operator2: str | None = None
    confirm: bool = False


# ---------- inspection ----------
class DeviceIn(BaseModel):
    device_no: str
    name: str
    calibrated_until: datetime


class InspectionIn(BaseModel):
    serial_no: str
    device_no: str
    insulation_pass: bool
    bms_reading_ok: bool
    is_reinspection: bool = False
    note: str = ""


class ThermalCloseIn(BaseModel):
    event_id: int
    closed: bool = True


# ---------- safety ----------
class ApprovalIn(BaseModel):
    serial_no: str
    decision: str = Field(description="echelon|recycle|reinspect")
    purpose: str | None = None
    consignee: str | None = None
    quantity_limit: int | None = None
    rationale: str = ""


# ---------- warehouse ----------
class PickIn(BaseModel):
    picking_id: int


class ShipIn(BaseModel):
    outbound_id: int


class SignOffIn(BaseModel):
    outbound_id: int
    action: str = Field(description="signed|rejected")
    signer: str
    note: str = ""


class RecallIn(BaseModel):
    outbound_id: int
    kind: str = Field(description="recall|return")
    reason: str


class WeighIn(BaseModel):
    serial_no: str
    weight_kg: float


class CloseBatchIn(BaseModel):
    batch_no: str
    explanation: str | None = None


# ---------- transport chain ----------
class AppointmentIn(BaseModel):
    plant_code: str = "PLANT-GY"
    pack_serials: list[str]
    planned_arrival: str = Field(description="HH:MM，须早于回收厂停收时间")
    service_day: str = "当日"


class RebookIn(BaseModel):
    new_arrival: str
    service_day: str = "次日"


class ReleaseIn(BaseModel):
    reason: str


class DispatchIn(BaseModel):
    appointment_id: int
    vehicle_code: str
    driver_id: int | None = None
    depart_time: str | None = None
    route_zones: list[str] | None = None
    mode: str = "single"


class SealPackIn(BaseModel):
    dispatch_id: int
    serial_no: str
    compartment_code: str
    seal_no: str | None = None
    packaging_ok: bool = True
    packaging_note: str = ""


class DispatchIdIn(BaseModel):
    dispatch_id: int


class GatePassIn(BaseModel):
    dispatch_id: int


class GateVerifyIn(BaseModel):
    code: str
    actual_plate: str | None = None
    seals_intact: bool = True


class ChangePlateIn(BaseModel):
    new_plate: str


class StopPlantIn(BaseModel):
    plant_code: str = "PLANT-GY"
    reason: str = "回收厂临时提前停收"


class RoadClosureIn(BaseModel):
    dispatch_id: int
    closed_road: str = ""
    detour_zones: list[str]
    extra_minutes: int = 0
    note: str = ""


class AccidentIn(BaseModel):
    dispatch_id: int
    description: str


class ArriveIn(BaseModel):
    dispatch_id: int
    actual_time: str | None = None


class PlantDecisionItem(BaseModel):
    serial_no: str
    action: str = Field(description="accepted|rejected")
    reason: str | None = None


class PlantDecisionIn(BaseModel):
    dispatch_id: int
    receiver_name: str = "厂方收货员"
    decisions: list[PlantDecisionItem]


class ReturnIn(BaseModel):
    dispatch_id: int
    reason: str


class ReturnReceiveIn(BaseModel):
    dispatch_id: int
    note: str = ""


class ReinspectReturnIn(BaseModel):
    serial_no: str
    device_no: str = "DEV-OK"
    insulation_pass: bool
    bms_reading_ok: bool = True
    note: str = ""


class ArrangementIn(BaseModel):
    mode: str = Field(description="two_single|dual_split")
    plant_code: str = "PLANT-GY"
    pack_serials: list[str] | None = None
