import enum


class Role(str, enum.Enum):
    receiver = "receiver"          # 接收员
    dismantler = "dismantler"      # 拆解员
    safety = "safety"              # 安全工程师
    warehouse = "warehouse"        # 仓库
    downstream = "downstream"      # 下游买家（签收端）
    dispatcher = "dispatcher"      # 运输调度员（预约/派车/改道/改约）
    gate = "gate"                  # 门岗核验员（核车/放行码）
    plant = "plant"                # 回收厂收货员（到厂接收/拒收/停收）
    admin = "admin"                # 中心管理员（整批隔离等）


class PackStatus(str, enum.Enum):
    received = "received"            # 接收
    quarantined = "quarantined"      # 隔离
    dismantling = "dismantling"      # 拆解
    pending_inspection = "pending_inspection"  # 待检
    pending_approval = "pending_approval"      # 待审批
    reusable = "reusable"            # 可复用（梯次利用批准）
    pending_recycle = "pending_recycle"        # 待回收
    outbound = "outbound"            # 已出库


class BatchStatus(str, enum.Enum):
    open_batch = "open"
    frozen = "frozen"                # 整批隔离
    closed = "closed"                # 已结清


class InspectionResult(str, enum.Enum):
    pass_ = "pass"
    fail = "fail"
    pending = "pending"


class ApprovalDecision(str, enum.Enum):
    echelon = "echelon"              # 梯次利用
    recycle = "recycle"              # 回收
    reinspect = "reinspect"          # 退回补检（旧放行单失效）


class ReleaseStatus(str, enum.Enum):
    active = "active"
    voided = "voided"                # 退回补检后失效
    superseded = "superseded"        # 被新版本替代


class PickingStatus(str, enum.Enum):
    waiting = "waiting"              # 待拣货
    corrected = "corrected"          # 已更正（放行单失效后）
    picked = "picked"
    cancelled = "cancelled"


class OutboundStatus(str, enum.Enum):
    created = "created"              # 出库单已建（限数量/用途/收货人）
    notified = "notified"            # 已通知下游
    shipped = "shipped"              # 已装车出库
    rejected = "rejected"            # 买家拒收 -> 退回隔离待复核
    recalled = "recalled"            # 召回
    returned = "returned"            # 退运
    signed = "signed"                # 已签收


class Disposition(str, enum.Enum):
    echelon = "echelon"
    recycle = "recycle"
    quarantine_review = "quarantine_review"


class ModuleStatus(str, enum.Enum):
    linked = "linked"                       # 已建立父子关系
    quarantine_review = "quarantine_review"  # 隔离待核（父子关系无法确认）
    reusable = "reusable"                   # 可复用库存
    pending_recycle = "pending_recycle"     # 待回收
    outbound = "outbound"                   # 已出库
    rejected_returned = "rejected_returned"  # 拒收退回隔离待复核


class WorkOrderStatus(str, enum.Enum):
    created = "created"
    in_progress = "in_progress"
    pending_verification = "pending_verification"  # 待核工单
    completed = "completed"


class QuarantineScope(str, enum.Enum):
    batch = "batch"     # 整批隔离
    single = "single"   # 单包隔离


class TransportEventType(str, enum.Enum):
    collision = "collision"   # 碰撞（收货历史事件）
    water = "water"           # 浸水
    thermal = "thermal"       # 热事件


# ---------- 出厂运输交接链（预约→封签→门岗→在途→厂方接收/拒收→回仓再验） ----------

class PlantStatus(str, enum.Enum):
    open = "open"            # 正常收货
    stopped = "stopped"      # 已停收（含提前停收）


class VehicleKind(str, enum.Enum):
    single = "single"        # 合规危品单舱车（一舱一包）
    dual = "dual"            # 合规危品双隔舱车（两舱隔离，可合规混运）
    box = "box"              # 普通厢车（不得承运危品电池包）


class AppointmentStatus(str, enum.Enum):
    booked = "booked"        # 有效预约，占用接收容量
    arrived = "arrived"      # 已到厂待交接，仍占用容量
    completed = "completed"  # 交接完成（accepted_count 为实际接收数）
    released = "released"    # 已释放/失效（赶不上窗口、提前停收、退回等），不再占容量


class DispatchStatus(str, enum.Enum):
    draft = "draft"                  # 派车草稿/装配中
    sealed = "sealed"                # 已逐包封签
    cleared = "cleared"              # 出车前四项复核通过，已生成门岗放行码
    in_transit = "in_transit"        # 门岗核车放行，已出厂在途
    rerouted = "rerouted"            # 途中改道（仍在途，新路线/到厂时间已核对）
    needs_rebook = "needs_rebook"    # 原预约已失效，需释放容量/改约或退回
    accident = "accident"            # 途中事故
    arrived = "arrived"              # 已到厂
    received = "received"            # 厂方全部接收
    rejected = "rejected"            # 厂方拒收（含部分拒收），待退回
    returning = "returning"          # 退回在途
    returned = "returned"            # 已回仓待再验
    reinspected = "reinspected"      # 回仓再验完成


class GatePassStatus(str, enum.Enum):
    valid = "valid"
    used = "used"
    invalid = "invalid"


class DispatchItemStatus(str, enum.Enum):
    loaded = "loaded"            # 已装舱封签
    accepted = "accepted"        # 厂方接收
    rejected = "rejected"        # 厂方拒收
    returned = "returned"        # 已退回回仓
    reinspect_pass = "reinspect_pass"  # 回仓再验合格
    reinspect_fail = "reinspect_fail"  # 回仓再验不合格


class CarrierNoticeKind(str, enum.Enum):
    rebook = "rebook"                        # 请仓库改约
    capacity_released = "capacity_released"  # 接收容量已释放
    plant_stopped = "plant_stopped"          # 目的厂提前停收
    plate_changed = "plate_changed"          # 车牌变更，旧许可失效
    gate_pass_invalid = "gate_pass_invalid"  # 门岗许可失效
    rerouted = "rerouted"                    # 改道成功
    accident = "accident"                    # 事故
    return_reinspect = "return_reinspect"    # 退回包需回仓再验
    reinspect_result = "reinspect_result"    # 再验结果
    arrangement = "arrangement"              # 排法/调度通知
