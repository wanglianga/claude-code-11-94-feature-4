export const PACK_STATUS = {
  received: '接收',
  quarantined: '隔离',
  dismantling: '拆解',
  pending_inspection: '待检',
  pending_approval: '待审批',
  reusable: '可复用',
  pending_recycle: '待回收',
  outbound: '已出库',
}

export const APPROVAL_STATUS = { active: '有效', voided: '已失效', superseded: '已替代' }
export const DECISION = { echelon: '梯次利用', recycle: '回收', reinspect: '退回补检' }
export const PICKING_STATUS = { waiting: '待拣货', corrected: '已更正', picked: '已拣货', cancelled: '已取消' }
export const OUTBOUND_STATUS = {
  created: '已建单', notified: '已通知买家', shipped: '已装车',
  rejected: '买家拒收', recalled: '召回', returned: '退运', signed: '已签收',
}
export const MODULE_STATUS = {
  linked: '已建立父子关系', quarantine_review: '隔离待核', reusable: '可复用',
  pending_recycle: '待回收', outbound: '已出库', rejected_returned: '拒收退回待复核',
}
export const EVENT_TYPE = { collision: '碰撞', water: '浸水', thermal: '热事件' }
export const WO_STATUS = {
  created: '已创建', in_progress: '进行中', pending_verification: '待核（挂起）', completed: '已完成',
}

export const PLANT_STATUS = { open: '收货中', stopped: '已停收' }
export const VEHICLE_KIND = { single: '合规单舱车', dual: '合规双隔舱车', box: '普通厢车（禁运）' }
export const APPT_STATUS = {
  booked: '已预约（有效）', arrived: '已到厂', completed: '已交接完成', released: '已释放/失效',
}
export const DISPATCH_STATUS = {
  draft: '派车草稿', sealed: '已封签', cleared: '已复核/待出厂',
  in_transit: '在途', rerouted: '已改道（在途）', needs_rebook: '需改约/等待退回',
  accident: '事故', arrived: '已到厂', received: '厂方已接收', rejected: '厂方拒收',
  returning: '退回在途', returned: '已回仓待再验', reinspected: '回仓再验完成',
}
export const GATE_PASS_STATUS = { valid: '有效', used: '已使用', invalid: '已失效' }
export const ITEM_STATUS = {
  loaded: '已封签在车', accepted: '厂方接收', rejected: '厂方拒收',
  returned: '已退回待再验', reinspect_pass: '再验合格', reinspect_fail: '再验不合格',
}
export const NOTICE_KIND = {
  rebook: '请改约', capacity_released: '容量释放', plant_stopped: '提前停收',
  plate_changed: '换牌', gate_pass_invalid: '许可失效', rerouted: '改道',
  accident: '事故', return_reinspect: '退回再验', reinspect_result: '再验结果',
  arrangement: '调度',
}

export function tagClass(status) {
  if (['quarantined', 'voided', 'corrected', 'rejected', 'fail', 'pending_verification',
    'invalid', 'stopped', 'accident', 'reinspect_fail', 'ordinary_vehicle_forbidden'].includes(status)) return 'red'
  if (['reusable', 'picked', 'signed', 'pass', 'completed', 'linked',
    'valid', 'received', 'accepted', 'reinspect_pass', 'rerouted'].includes(status)) return 'green'
  if (['pending_approval', 'pending_inspection', 'waiting', 'notified', 'created', 'dismantling',
    'in_progress', 'booked', 'arrived', 'sealed', 'cleared', 'in_transit', 'returning',
    'returned', 'loaded', 'needs_rebook', 'used'].includes(status)) return 'amber'
  if (['outbound', 'shipped', 'recalled', 'returned', 'closed', 'released',
    'reinspected', 'draft'].includes(status)) return 'gray'
  return ''
}
