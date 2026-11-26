<template>
  <div>
    <div class="panel">
      <div class="row" style="justify-content: space-between">
        <h2 style="margin:0">🚚 回收运输交接链（预约 · 封签 · 门岗 · 在途 · 拒收 · 回仓再验）</h2>
        <div class="row">
          <button class="ghost" @click="loadAll">刷新</button>
          <button class="danger" v-if="store.user.role==='admin'" @click="resetScenario">重置运输场景</button>
        </div>
      </div>
      <p class="muted small" style="margin:8px 0 0">
        当前账号：{{ store.user.display_name }}（{{ roleName(store.user.role) }}）。
        用 <b>u_admin</b> 可走通全部环节；调度 u_dispatch、门岗 u_gate、厂方 u_plant、仓库 u_warehouse 分权操作。
      </p>
      <div v-if="okMsg" class="msg ok" style="margin-top:10px">{{ okMsg }}</div>
      <div v-if="errMsg" class="msg err" style="margin-top:10px">{{ errMsg }}</div>
    </div>

    <!-- 两种合规排法验收 -->
    <div class="panel">
      <h2>① 两种合规排法验收（到厂时间 · 包件归属 · 车辆占用）</h2>
      <div class="row" style="margin-bottom:10px">
        <button class="secondary" @click="loadPlans">重新核算两种排法</button>
        <span class="muted small">只读验算，不产生数据；基准：去程 {{ plant?.travel_minutes || 20 }} 分钟，{{ plant?.receive_deadline || '14:00' }} 停收，容量 {{ plant?.daily_capacity || 2 }} 包。</span>
      </div>
      <div class="grid cols-2">
        <div v-for="(p, key) in plans" :key="key" class="plan-card">
          <h3>{{ key === 'two_single' ? '排法 A：两辆合规单舱车（逐包封签）' : '排法 B：一辆合规双隔舱车（分舱合并）' }}</h3>
          <p class="small muted">{{ p.note }}</p>
          <div class="row" style="gap:6px;margin:6px 0">
            <span class="tag" :class="p.checks.compliant_arrangement ? 'green' : 'red'">
              {{ p.checks.compliant_arrangement ? '合规可行' : '不合规' }}
            </span>
            <span class="tag" :class="p.checks.all_arrive_before_deadline ? 'green' : 'red'">均在停收前到厂</span>
            <span class="tag" :class="p.checks.all_packs_have_recycle_approval ? 'green' : 'red'">两包均已批回收</span>
          </div>
          <table>
            <thead><tr><th>车辆/车牌</th><th>发车</th><th>到厂</th><th>包 → 隔舱</th><th>占用</th></tr></thead>
            <tbody>
              <tr v-for="(t, i) in p.trips" :key="i">
                <td class="small">{{ t.vehicle_kind==='dual' ? '双隔舱' : '单舱' }}<br><span class="mono">{{ t.plate_no }}</span></td>
                <td>{{ t.depart_time }}</td>
                <td><b>{{ t.arrival_time }}</b><br><span class="tag green" v-if="t.arrives_before_deadline">赶得上</span></td>
                <td class="small">
                  <div v-for="a in t.assignments" :key="a.pack_serial">
                    <span class="mono">{{ a.pack_serial }}</span> → {{ a.compartment }}
                    <span class="tag" :class="a.eligible ? 'green' : 'red'">{{ a.eligible ? '可运' : '不可运' }}</span>
                  </div>
                </td>
                <td class="small">{{ t.occupancy.packs }}包 / {{ t.occupancy.compartments_used }}舱<br>（共{{ t.occupancy.compartments_total }}舱）</td>
              </tr>
            </tbody>
          </table>
          <p class="small" style="margin:8px 0 0">
            合计：<b>{{ p.totals.vehicle_count }}</b> 辆车、<b>{{ p.totals.trip_count }}</b> 次出车、
            {{ p.totals.pack_count }} 包。
          </p>
          <p class="small" style="color:var(--danger)" v-if="key==='dual_split'">
            护栏：普通厢车允许承运 = {{ p.guardrails.ordinary_box_truck_allowed }}；
            搭车包 {{ p.guardrails.ride_along_pack }} 资格 = {{ p.guardrails.ride_along_eligible ? '合格' : '不合格（不得搭车）' }}。
          </p>
        </div>
      </div>
    </div>

    <!-- 目的厂 / 车辆 / 司机 -->
    <div class="panel">
      <h2>② 目的厂 · 车辆 · 司机资质</h2>
      <div class="grid cols-3">
        <div v-for="pl in meta.plants" :key="pl.id" class="kv master-card">
          <span class="k">回收厂</span><b>{{ pl.name }}（{{ pl.code }}）</b>
          <span class="k">收货窗口</span><span>每日至 <b>{{ pl.receive_deadline }}</b> 停收 · 去程 {{ pl.travel_minutes }} 分</span>
          <span class="k">当日容量</span>
          <span>最多 {{ pl.daily_capacity }} 包；剩余 <b :class="pl.capacity_today.remaining===0?'tag red':'tag green'">{{ pl.capacity_today.remaining }}</b>
            （在约 {{ pl.capacity_today.holding }} / 已接收 {{ pl.capacity_today.accepted }}）</span>
          <span class="k">许可区域</span><span class="mono small">{{ (pl.permitted_zones||[]).join('、') }}</span>
          <span class="k">状态</span>
          <span class="row">
            <span class="tag" :class="tagClass(pl.status)">{{ PLANT_STATUS[pl.status] }}</span>
            <button class="danger" :disabled="pl.status==='stopped'" @click="stopPlant(pl)">提前停收</button>
          </span>
          <span class="k" v-if="pl.stop_reason">停收原因</span><span class="small">{{ pl.stop_reason }}</span>
        </div>
      </div>

      <h3>承运车辆</h3>
      <table>
        <thead><tr><th>编号</th><th>当前车牌</th><th>类型</th><th>隔舱</th><th>危品适运/混运</th><th>换牌（旧许可即失效）</th></tr></thead>
        <tbody>
          <tr v-for="v in meta.vehicles" :key="v.id">
            <td>{{ v.code }}</td>
            <td class="mono">{{ v.plate_no }}
              <div class="small muted" v-if="v.plate_history && v.plate_history.length">
                曾用：{{ v.plate_history.map(h=>h.from).join('、') }}
              </div>
            </td>
            <td><span class="tag" :class="v.kind==='box' ? 'red' : 'green'">{{ VEHICLE_KIND[v.kind] }}</span></td>
            <td>{{ v.compartment_count }}</td>
            <td class="small">
              危品适运：{{ v.hazmat_capable ? '是' : '否' }}<br>
              允许混运：{{ v.mixed_load_allowed ? '是（双隔舱）' : '否' }}
            </td>
            <td>
              <div class="row">
                <input v-model="plateDraft[v.id]" :placeholder="'新车牌，如 临A-0001'" style="width:170px" />
                <button class="ghost" @click="changePlate(v)">临时换牌</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>

      <h3>司机危品资质</h3>
      <table>
        <thead><tr><th>姓名</th><th>驾照/资质</th><th>危品资质</th><th>有效期至</th></tr></thead>
        <tbody>
          <tr v-for="d in meta.drivers" :key="d.id">
            <td>{{ d.name }}</td><td class="mono small">{{ d.license_no }} / {{ d.hazmat_cert_no || '—' }}</td>
            <td><span class="tag" :class="d.hazmat_qualification_valid ? 'green' : 'red'">
              {{ d.hazmat_qualification_valid ? '有效' : '无/过期' }}</span></td>
            <td class="small">{{ fmt(d.cert_valid_until) }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 快捷搭建 / 新建预约 -->
    <div class="panel">
      <h2>③ 预约与派车封签</h2>
      <div class="row" style="margin-bottom:10px">
        <label v-for="p in eligible" :key="p.serial_no" class="row" style="gap:4px">
          <input type="checkbox" :value="p.serial_no" v-model="bookSerials" />
          <span class="mono">{{ p.serial_no }}</span>
          <span class="tag" :class="p.eligible ? 'green' : 'red'">{{ p.eligible ? '可运' : '待复检/不可运' }}</span>
        </label>
      </div>
      <div class="row">
        <input v-model="bookArrival" placeholder="计划到厂 HH:MM" style="width:150px" />
        <button @click="createAppointment">建立预约（占容量）</button>
        <button class="secondary" @click="quickTwoSingle">一键：两辆单舱 + 逐包封签</button>
        <button class="secondary" @click="quickDual">一键：双隔舱 + 分舱封签</button>
        <span class="muted small">RCP-1/RCP-2 已批回收且合格；RCP-3 绝缘待复检，选中它将无法通过出车复核。</span>
      </div>

      <h3>预约单（容量占用 / 释放 / 改约）</h3>
      <table>
        <thead><tr><th>预约号</th><th>包件</th><th>计划到厂</th><th>日</th><th>状态</th><th>承运端原预约</th><th>派车</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="a in appointments" :key="a.id">
            <td class="mono small">{{ a.code }}</td>
            <td class="mono small">{{ (a.pack_serials||[]).join('、') }}</td>
            <td>{{ a.planned_arrival }}</td>
            <td>{{ a.service_day }}</td>
            <td><span class="tag" :class="tagClass(a.status)">{{ APPT_STATUS[a.status] }}</span>
              <div class="small muted" v-if="a.release_reason">{{ a.release_reason }}</div>
            </td>
            <td><span class="tag" :class="a.carrier_show_valid ? 'green' : 'red'">
              {{ a.carrier_show_valid ? '有效显示中' : '已失效/不显示有效' }}</span></td>
            <td>
              <span v-if="a.dispatch_code" class="mono small">{{ a.dispatch_code }}</span>
              <div v-else-if="a.status==='booked'" class="row">
                <select v-model="dispatchForm[a.id].vehicle_code" style="width:130px">
                  <option v-for="v in hazVehicles" :key="v.code" :value="v.code">{{ v.code }} {{ v.plate_no }}</option>
                </select>
                <select v-model="dispatchForm[a.id].driver_id" style="width:110px">
                  <option v-for="d in meta.drivers" :key="d.id" :value="d.id">{{ d.name }}</option>
                </select>
                <input v-model="dispatchForm[a.id].depart_time" style="width:80px" placeholder="13:10" />
                <button class="ghost" @click="createDispatch(a)">派车</button>
              </div>
              <span v-else class="muted small">—</span>
            </td>
            <td>
              <button class="ghost" v-if="['booked','arrived'].includes(a.status)" @click="releaseAppointment(a)">释放</button>
              <button class="ghost" v-if="['booked','arrived'].includes(a.status)" @click="rebook(a)">改约次日</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 派车单操作台 -->
    <div class="panel" v-for="d in dispatches" :key="d.id" style="border-left:4px solid var(--primary)">
      <div class="row" style="justify-content:space-between">
        <h2 style="margin:0" class="mono">{{ d.code }}
          <span class="tag" :class="tagClass(d.status)" style="margin-left:8px">{{ DISPATCH_STATUS[d.status] }}</span>
        </h2>
        <span class="small muted">预约 {{ d.appointment_code }}（{{ APPT_STATUS[d.appointment_status] || d.appointment_status }}）
          · 目的厂 {{ d.plant_name }} · ETA <b>{{ d.current_eta }}</b> · 改道 {{ d.reroute_count }} 次</span>
      </div>

      <div class="grid cols-3" style="margin:10px 0">
        <div class="kv">
          <span class="k">车辆</span><span>{{ d.vehicle?.code }} <b class="mono">{{ d.vehicle?.plate_no }}</b>
            <span class="tag" :class="d.vehicle?.kind==='box'?'red':'green'">{{ VEHICLE_KIND[d.vehicle?.kind] }}</span></span>
          <span class="k">司机</span><span>{{ d.driver?.name || '未指派' }}
            <span class="tag" :class="d.driver?.hazmat_qualification_valid ? 'green' : 'red'">
              {{ d.driver?.hazmat_qualification_valid ? '危品资质有效' : '资质缺失/过期' }}</span></span>
          <span class="k">路线区域</span><span class="mono small">{{ (d.route_zones||[]).join('、') || '—' }}</span>
        </div>
        <div class="kv" style="grid-column: span 2">
          <span class="k">门岗放行码</span>
          <span v-if="d.latest_gate_pass">
            <b class="mono">{{ d.latest_gate_pass.code }}</b>
            <span class="tag" :class="tagClass(d.latest_gate_pass.status)">{{ GATE_PASS_STATUS[d.latest_gate_pass.status] }}</span>
            <span class="small muted">绑定车牌 {{ d.latest_gate_pass.plate_snapshot }}</span>
            <span class="small" style="color:var(--danger)" v-if="d.latest_gate_pass.invalid_reason">；{{ d.latest_gate_pass.invalid_reason }}</span>
          </span>
          <span v-else class="muted">尚未生成</span>
          <span class="k">复核结论</span>
          <span v-if="d.checklist && d.checklist.checks">
            <span v-for="(ok, key) in d.checklist.checks" :key="key" class="tag" :class="ok ? 'green' : 'red'" style="margin:2px">
              {{ CHECK_LABELS[key] || key }}：{{ ok ? '✓' : '✗' }}
            </span>
          </span>
          <span v-else class="muted">尚未复核</span>
        </div>
      </div>

      <!-- 包件/封签 -->
      <table>
        <thead><tr><th>包序列号</th><th>隔舱</th><th>封签号</th><th>包装</th><th>运输资格</th><th>交接/退回状态</th><th>拒收原因</th></tr></thead>
        <tbody>
          <tr v-for="i in d.items" :key="i.id">
            <td class="mono">{{ i.pack_serial }}</td>
            <td>{{ i.compartment_code }}</td>
            <td class="mono small">{{ i.seal_no }}</td>
            <td><span class="tag" :class="i.packaging_ok ? 'green' : 'red'">{{ i.packaging_ok ? '合格' : '不合格' }}</span></td>
            <td><span class="tag" :class="i.eligibility_ok ? 'green' : 'red'">{{ i.eligibility_ok ? '在批准清单' : '不可运' }}</span>
              <div class="small muted" v-for="r in i.eligibility_reasons" :key="r">{{ r }}</div>
            </td>
            <td><span class="tag" :class="tagClass(i.item_status)">{{ ITEM_STATUS[i.item_status] || i.item_status }}</span></td>
            <td class="small">{{ i.reject_reason || '—' }}</td>
          </tr>
        </tbody>
      </table>

      <!-- 封签表单 -->
      <div class="row" style="margin-top:8px" v-if="['draft','sealed'].includes(d.status)">
        <select v-model="sealForm[d.id].serial_no" style="width:150px">
          <option value="" disabled>选择预约包…</option>
          <option v-for="s in unsealedSerials(d)" :key="s" :value="s">{{ s }}</option>
        </select>
        <select v-model="sealForm[d.id].compartment_code" style="width:90px">
          <option value="C1">C1</option><option value="C2">C2</option>
        </select>
        <input v-model="sealForm[d.id].seal_no" placeholder="封签号(可空=自动)" style="width:170px" />
        <label class="row" style="gap:4px"><input type="checkbox" v-model="sealForm[d.id].packaging_ok" />包装合格</label>
        <button class="ghost" @click="sealPack(d)">仓内逐包封签</button>
      </div>

      <!-- 复核阻塞原因 -->
      <div v-if="d.checklist && d.checklist.blockers && d.checklist.blockers.length" class="msg err" style="margin-top:8px">
        <b>复核阻塞：</b>
        <ul style="margin:4px 0 0 18px"><li v-for="(b, idx) in d.checklist.blockers" :key="idx">{{ b }}</li></ul>
      </div>

      <!-- 操作按钮组 -->
      <div class="row" style="margin-top:10px">
        <button @click="guard(()=>api.post('/api/transport/dispatches/precheck',{dispatch_id:d.id}),'已完成出车前复核')"
                v-if="['draft','sealed','cleared'].includes(d.status)">出车前四项复核</button>
        <button class="secondary" @click="issuePass(d)"
                v-if="['sealed','cleared'].includes(d.status)">生成门岗放行码</button>
        <button @click="gateExit(d)"
                v-if="d.latest_gate_pass && d.latest_gate_pass.status==='valid'">门岗核车 → 放行出厂</button>

        <template v-if="['in_transit','rerouted'].includes(d.status)">
          <button class="secondary" @click="closure(d,'ok')">封路改道：绕行+10分(合法)</button>
          <button class="ghost" @click="closure(d,'area')">改道：超出许可区域</button>
          <button class="danger" @click="closure(d,'late')">改道：+40分赶不上窗口</button>
          <button class="danger" @click="accident(d)">上报事故</button>
          <button @click="arrive(d)">到厂报到</button>
        </template>

        <button class="danger" @click="initiateReturn(d)"
                v-if="['rejected','accident','in_transit','rerouted','needs_rebook','arrived'].includes(d.status)">发起退回</button>
        <button @click="receiveReturn(d)" v-if="d.status==='returning'">仓库确认回仓</button>

        <template v-if="d.status==='returned'">
          <button @click="reinspect(d,true)">回仓再验合格</button>
          <button class="danger" @click="reinspect(d,false)">回仓再验不合格</button>
        </template>
      </div>

      <!-- 厂方逐包接收/拒收 -->
      <div v-if="d.status==='arrived'" style="margin-top:10px">
        <h3>厂方逐包交接</h3>
        <table>
          <tbody>
            <tr v-for="i in d.items" :key="i.id">
              <td class="mono">{{ i.pack_serial }}</td>
              <td style="width:130px">
                <select v-model="decisionDraft[d.id][i.pack_serial].action">
                  <option value="accepted">接收</option>
                  <option value="rejected">拒收</option>
                </select>
              </td>
              <td><input style="width:360px" v-model="decisionDraft[d.id][i.pack_serial].reason"
                         :placeholder="decisionDraft[d.id][i.pack_serial].action==='rejected' ? '拒收原因（必填），如封签不符/包装破损' : '备注（可空）'" /></td>
            </tr>
          </tbody>
        </table>
        <button @click="submitPlantDecision(d)">提交厂方交接决定</button>
      </div>

      <!-- 事件时间线 -->
      <details style="margin-top:10px" open>
        <summary class="small muted">交接/在途事件（{{ d.events?.length || 0 }}）</summary>
        <ul class="timeline">
          <li v-for="e in (d.events||[])" :key="e.id" class="small">
            <b>{{ e.event_type }}</b> · {{ fmt(e.created_at) }} — {{ e.note }}
          </li>
        </ul>
      </details>
    </div>

    <!-- 承运端 -->
    <div class="panel">
      <h2>④ 承运端视图（原预约 / 放行码是否仍有效）</h2>
      <table>
        <thead><tr><th>派车单</th><th>车牌</th><th>状态</th><th>ETA</th><th>预约号</th><th>原预约有效性</th><th>放行码/状态</th></tr></thead>
        <tbody>
          <tr v-for="b in board" :key="b.dispatch_code">
            <td class="mono small">{{ b.dispatch_code }}</td>
            <td class="mono">{{ b.plate_no }}</td>
            <td><span class="tag" :class="tagClass(b.status)">{{ DISPATCH_STATUS[b.status] || b.status }}</span></td>
            <td>{{ b.current_eta }}</td>
            <td class="mono small">{{ b.appointment_code }}</td>
            <td><span class="tag" :class="b.original_appointment_valid ? 'green' : 'red'">
              {{ b.original_appointment_valid ? '原预约有效' : '原预约已失效' }}</span></td>
            <td class="small mono">{{ b.gate_pass_code || '—' }}
              <span class="tag" :class="tagClass(b.gate_pass_status)" v-if="b.gate_pass_status">{{ GATE_PASS_STATUS[b.gate_pass_status] }}</span>
            </td>
          </tr>
          <tr v-if="!board.length"><td colspan="7" class="muted small">暂无派车单，先在③搭建。</td></tr>
        </tbody>
      </table>
    </div>

    <!-- 通知 -->
    <div class="panel">
      <h2>⑤ 调度/仓库/承运/厂方通知（改约 · 容量释放 · 换牌 · 退回再验）</h2>
      <table>
        <thead><tr><th>类型</th><th>对象</th><th>标题</th><th>内容</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="n in notifications" :key="n.id">
            <td><span class="tag amber">{{ NOTICE_KIND[n.kind] || n.kind }}</span></td>
            <td class="small">{{ n.audience }}</td>
            <td class="small">{{ n.title }}</td>
            <td class="small">{{ n.message }}</td>
            <td class="small">{{ fmt(n.created_at) }}</td>
          </tr>
          <tr v-if="!notifications.length"><td colspan="5" class="muted small">暂无通知。</td></tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { api, store } from '../api'
import {
  APPT_STATUS, DISPATCH_STATUS, GATE_PASS_STATUS, ITEM_STATUS,
  NOTICE_KIND, PLANT_STATUS, VEHICLE_KIND, tagClass,
} from '../statusLabels'

const CHECK_LABELS = {
  approval_list: '批准清单逐包合格',
  pack_codes_match_appointment: '包码与预约一致',
  packaging: '包装状态',
  compartments: '车厢隔舱',
  driver_hazmat: '司机危品资质',
  vehicle_compliant: '车辆合规(非普通厢)',
  destination_window_capacity: '厂状态/窗口/容量',
}

const meta = ref({ plants: [], vehicles: [], drivers: [] })
const eligible = ref([])
const appointments = ref([])
const dispatches = ref([])
const notifications = ref([])
const board = ref([])
const plans = ref({})

const bookSerials = ref(['RCP-1', 'RCP-2'])
const bookArrival = ref('13:20')
const errMsg = ref('')
const okMsg = ref('')

const dispatchForm = reactive({})
const sealForm = reactive({})
const decisionDraft = reactive({})
const plateDraft = reactive({})

const hazVehicles = ref([])
const plant = computed(() => (meta.value.plants && meta.value.plants[0]) || null)

function roleName(r) {
  return {
    dispatcher: '运输调度', gate: '门岗', plant: '回收厂', admin: '管理员',
    warehouse: '仓库', safety: '安全工程师',
  }[r] || r
}
function fmt(s) { return s ? s.slice(0, 16).replace('T', ' ') : '—' }
function apptById(id) { return appointments.value.find(a => a.id === id) }
function unsealedSerials(d) {
  const a = apptById(d.appointment_id)
  const booked = a ? (a.pack_serials || []) : []
  const have = new Set((d.items || []).map(i => i.pack_serial))
  return booked.filter(s => !have.has(s))
}

async function loadAll() {
  const [m, el, ap, dp, nt, bd] = await Promise.all([
    api.get('/api/transport/meta'),
    api.get('/api/transport/eligible-packs'),
    api.get('/api/transport/appointments'),
    api.get('/api/transport/dispatches'),
    api.get('/api/transport/notifications'),
    api.get('/api/transport/carrier-board'),
  ])
  meta.value = m
  eligible.value = el
  appointments.value = ap
  dispatches.value = dp
  notifications.value = nt
  board.value = bd
  hazVehicles.value = m.vehicles.filter(v => v.hazmat_capable)

  for (const a of ap) {
    if (!dispatchForm[a.id]) {
      dispatchForm[a.id] = {
        vehicle_code: a.pack_count === 2 ? 'VEH-D1' : 'VEH-S1',
        driver_id: (m.drivers.find(x => x.license_no === 'DRV-HAZ-001') || {}).id,
        depart_time: a.pack_count === 2 ? '13:10' : '13:00',
      }
    }
  }
  for (const d of dp) {
    if (!sealForm[d.id]) {
      sealForm[d.id] = { serial_no: '', compartment_code: 'C1', seal_no: '', packaging_ok: true }
    }
    if (!decisionDraft[d.id]) {
      decisionDraft[d.id] = {}
      for (const i of d.items) {
        decisionDraft[d.id][i.pack_serial] = { action: 'accepted', reason: '' }
      }
    }
  }
  for (const v of m.vehicles) {
    if (plateDraft[v.id] === undefined) plateDraft[v.id] = ''
  }
}

async function loadPlans() {
  const [a, b] = await Promise.all([
    api.post('/api/transport/arrangements/verify', { mode: 'two_single' }),
    api.post('/api/transport/arrangements/verify', { mode: 'dual_split' }),
  ])
  plans.value = { two_single: a, dual_split: b }
}

async function guard(fn, ok) {
  errMsg.value = ''; okMsg.value = ''
  try {
    const r = await fn()
    if (ok) okMsg.value = ok
    await loadAll()
    return r
  } catch (e) {
    errMsg.value = e.message
    await loadAll()
    return undefined
  }
}

async function createAppointment() {
  if (!bookSerials.value.length) { errMsg.value = '请至少选择一个包'; return }
  await guard(() => api.post('/api/transport/appointments', {
    pack_serials: bookSerials.value, planned_arrival: bookArrival.value,
  }), '预约已建立并占用接收容量')
}

async function createDispatch(a) {
  const f = dispatchForm[a.id]
  await guard(() => api.post('/api/transport/dispatches', {
    appointment_id: a.id, vehicle_code: f.vehicle_code,
    driver_id: f.driver_id, depart_time: f.depart_time,
    mode: a.pack_count === 2 ? 'dual_split' : 'two_single',
  }), '派车单已建立')
}

async function sealPack(d) {
  const f = sealForm[d.id]
  if (!f.serial_no) { errMsg.value = '请选择要封签的包'; return }
  const serial = f.serial_no
  const r = await guard(() => api.post('/api/transport/dispatches/seal-pack', {
    dispatch_id: d.id, serial_no: serial,
    compartment_code: f.compartment_code,
    seal_no: f.seal_no || null, packaging_ok: f.packaging_ok,
  }), `包 ${serial} 已在 ${f.compartment_code} 单独封签`)
  if (r && r.ok) { f.serial_no = ''; f.seal_no = '' }
}

async function issuePass(d) {
  const r = await guard(() => api.post('/api/transport/gate-passes', { dispatch_id: d.id }), '')
  if (r && r.ok) okMsg.value = `门岗放行码 ${r.gate_pass.code} 已生成`
}

async function gateExit(d) {
  await guard(() => api.post('/api/transport/gate/verify-exit', {
    code: d.latest_gate_pass.code, seals_intact: true,
  }), '门岗核车通过，已放行出厂，包件置为已出库')
}

async function closure(d, kind) {
  const presets = {
    ok: { closed_road: 'G107 主线临时封闭', detour_zones: ['Z-EAST'], extra_minutes: 10 },
    area: { closed_road: '县道 X9 封闭', detour_zones: ['Z-SOUTH-RESTRICTED'], extra_minutes: 5 },
    late: { closed_road: '穿山隧道封闭', detour_zones: ['Z-EAST', 'G107-AUX'], extra_minutes: 40 },
  }[kind]
  const r = await guard(() => api.post('/api/transport/dispatches/road-closure', {
    dispatch_id: d.id, ...presets,
  }), '')
  if (r && r.ok) {
    okMsg.value = r.decision === 'rerouted'
      ? `改道可行：新 ETA ${r.assessment.new_eta}，已更新路线`
      : `赶不上窗口：预约已 ${r.appointment_status}，容量释放并通知改约，承运端不再显示原预约有效`
  }
}

async function accident(d) {
  const description = window.prompt('事故情况描述', '运输途中发生追尾，需检伤')
  if (!description) return
  await guard(() => api.post('/api/transport/dispatches/accident', {
    dispatch_id: d.id, description,
  }), '事故已上报并通知仓库')
}

async function arrive(d) {
  await guard(() => api.post('/api/transport/dispatches/arrive', { dispatch_id: d.id }), '已到厂报到')
}

async function submitPlantDecision(d) {
  const decisions = d.items.map(i => ({
    serial_no: i.pack_serial,
    action: decisionDraft[d.id][i.pack_serial].action,
    reason: decisionDraft[d.id][i.pack_serial].reason || null,
  }))
  const bad = decisions.find(x => x.action === 'rejected' && !x.reason)
  if (bad) { errMsg.value = `拒收包 ${bad.serial_no} 必须填写原因`; return }
  await guard(() => api.post('/api/transport/dispatches/plant-decision', {
    dispatch_id: d.id, receiver_name: store.user.display_name || '厂方', decisions,
  }), '厂方交接决定已提交')
}

async function initiateReturn(d) {
  const reason = window.prompt('退回原因', '厂方拒收/异常，退回回仓再验')
  if (!reason) return
  await guard(() => api.post('/api/transport/dispatches/initiate-return', {
    dispatch_id: d.id, reason,
  }), '已发起退回，预约容量相应释放')
}

async function receiveReturn(d) {
  await guard(() => api.post('/api/transport/dispatches/receive-return', {
    dispatch_id: d.id, note: '回仓核对封签/包码无误，待复检',
  }), '退回包已回仓、冻结并置待检')
}

async function reinspect(d, pass) {
  const serial = d.items.find(i => i.item_status === 'returned')?.pack_serial
  if (!serial) { errMsg.value = '没有待再验的退回包'; return }
  await guard(() => api.post('/api/transport/reinspect-return', {
    serial_no: serial, device_no: 'DEV-OK',
    insulation_pass: pass, bms_reading_ok: true,
    note: pass ? '回仓复检合格' : '绝缘仍不合格',
  }), pass ? '再验合格，解冻恢复待回收' : '再验不合格，重新隔离并作废回收批准')
}

async function changePlate(v) {
  const new_plate = plateDraft[v.id]
  if (!new_plate) { errMsg.value = '请输入新车牌'; return }
  const r = await guard(() => api.post(`/api/transport/vehicles/${v.id}/change-plate`, { new_plate }), '')
  if (r && r.ok) { okMsg.value = `已换牌，${r.invalidated_passes} 张有效门岗码失效，请重新复核签发`; plateDraft[v.id] = '' }
}

async function stopPlant(pl) {
  const reason = window.prompt('提前停收原因', '设备检修，今日 13:00 起提前停收')
  if (!reason) return
  const r = await guard(() => api.post('/api/transport/plants/stop-early', {
    plant_code: pl.code, reason,
  }), '')
  if (r && r.ok) okMsg.value = `已停收：${r.released_appointments.length} 个预约释放，${r.invalidated_passes} 张门岗码作废`
}

async function releaseAppointment(a) {
  const reason = window.prompt('释放原因', '调度取消/赶不上窗口')
  if (!reason) return
  await guard(() => api.post(`/api/transport/appointments/${a.id}/release`, { reason }), '预约已释放，容量恢复')
}

async function rebook(a) {
  const t = window.prompt('改约到次日的到厂时间 HH:MM', '13:00')
  if (!t) return
  await guard(() => api.post(`/api/transport/appointments/${a.id}/rebook`, {
    new_arrival: t, service_day: '次日',
  }), '已释放原预约并建立次日新预约')
}

async function quickTwoSingle() {
  errMsg.value = ''; okMsg.value = ''
  try {
    const driverId = meta.value.drivers.find(x => x.license_no === 'DRV-HAZ-001').id
    for (const [serial, vehicle] of [['RCP-1', 'VEH-S1'], ['RCP-2', 'VEH-S2']]) {
      const ap = await api.post('/api/transport/appointments', {
        pack_serials: [serial], planned_arrival: '13:20' })
      const dp = await api.post('/api/transport/dispatches', {
        appointment_id: ap.appointment.id, vehicle_code: vehicle,
        driver_id: driverId, depart_time: '13:00', mode: 'two_single' })
      await api.post('/api/transport/dispatches/seal-pack', {
        dispatch_id: dp.dispatch.id, serial_no: serial, compartment_code: 'C1' })
    }
    okMsg.value = '已搭建两辆单舱车：各 1 包、13:00 发/13:20 到，逐包单独封签'
  } catch (e) { errMsg.value = e.message } finally { await loadAll() }
}

async function quickDual() {
  errMsg.value = ''; okMsg.value = ''
  try {
    const driverId = meta.value.drivers.find(x => x.license_no === 'DRV-HAZ-001').id
    const ap = await api.post('/api/transport/appointments', {
      pack_serials: ['RCP-1', 'RCP-2'], planned_arrival: '13:30' })
    const dp = await api.post('/api/transport/dispatches', {
      appointment_id: ap.appointment.id, vehicle_code: 'VEH-D1',
      driver_id: driverId, depart_time: '13:10', mode: 'dual_split' })
    await api.post('/api/transport/dispatches/seal-pack', {
      dispatch_id: dp.dispatch.id, serial_no: 'RCP-1', compartment_code: 'C1' })
    await api.post('/api/transport/dispatches/seal-pack', {
      dispatch_id: dp.dispatch.id, serial_no: 'RCP-2', compartment_code: 'C2' })
    okMsg.value = '已搭建一辆双隔舱车：RCP-1→C1、RCP-2→C2，13:10 发/13:30 到，各自封签'
  } catch (e) { errMsg.value = e.message } finally { await loadAll() }
}

async function resetScenario() {
  if (!window.confirm('确认清空运输演练数据并恢复初始 R-T 场景？')) return
  await guard(() => api.post('/api/transport/scenario/reset', {}), '运输场景已重置')
  await loadPlans()
}

onMounted(async () => {
  await loadAll()
  await loadPlans()
})
</script>

<style scoped>
.plan-card { border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; background: #fcfcfd; }
.master-card { grid-template-columns: 90px 1fr; align-content: start; }
.timeline { margin: 6px 0 0 18px; padding: 0; }
.timeline li { margin: 3px 0; color: #475467; }
</style>
