<template>
  <section class="supplement-panel" data-testid="supplement-panel">
    <div class="sp-intro">
      <h3 class="sp-title">站点水质缺项 · 补采派发入口</h3>
      <p class="sp-desc">
        按「站点 + 日期 + 时段 + 监测项」筛出水质空缺，一键派发<strong>站点补采工作单</strong>，
        采样班凭单领单、按指定站/监测项/缺失时段完成实际采集并送回记录；
        同一缺口重复检索与派发只会返回同一张可继续办理的工单，补采单关闭后两份原始记录均可追溯，
        水质时间轴只把本次采纳的那份计入空缺处。
      </p>
    </div>

    <!-- 缺项筛选 -->
    <form class="sp-gap-form" data-testid="gap-form" @submit.prevent="runGapQuery">
      <label class="sp-field">
        <span>站点编号 / 名称</span>
        <input
          v-model="gapStation"
          list="sp-station-options"
          data-testid="gap-station"
          placeholder="如 stat_a61"
          autocomplete="off"
        />
        <datalist id="sp-station-options">
          <option v-for="s in stationOptions" :key="`${s.code}-${s.name}`" :value="s.code">
            {{ s.name }}
          </option>
        </datalist>
      </label>
      <label class="sp-field">
        <span>缺失日期</span>
        <input v-model="gapDate" type="date" data-testid="gap-date" />
      </label>
      <label class="sp-field">
        <span>缺失时段</span>
        <select v-model="gapSlot" data-testid="gap-slot">
          <option value="">全部例行时段（上午/下午）</option>
          <option v-for="s in slotOptions" :key="s" :value="s">{{ s }}</option>
        </select>
      </label>
      <label class="sp-field">
        <span>监测项</span>
        <select v-model="gapItem" data-testid="gap-item">
          <option v-for="it in itemOptions" :key="it" :value="it">{{ it }}</option>
        </select>
      </label>
      <div class="sp-form-actions">
        <button class="btn primary" type="submit" data-testid="gap-query" :disabled="gapLoading">
          {{ gapLoading ? '查询中…' : '查询缺项' }}
        </button>
        <button class="btn" type="button" data-testid="gap-reset" @click="resetGapForm">重置</button>
      </div>
    </form>

    <p v-if="gapMessage" class="sp-message" :class="gapMessageKind || 'info'" data-testid="gap-message">
      {{ gapMessage }}
    </p>

    <!-- 缺项结果表 -->
    <div v-if="gapReport" class="sp-gap-result" data-testid="gap-result">
      <div class="sp-gap-summary">
        站点 <strong>{{ gapReport.station.station_code || gapReport.station.token }}</strong>
        <span v-if="gapReport.station.station_name">（{{ gapReport.station.station_name }}）</span>
        共评估 {{ gapReport.total_slots }} 个时段，
        空缺 <strong :class="gapReport.total_gaps > 0 ? 'sp-text-bad' : 'sp-text-ok'">{{ gapReport.total_gaps }}</strong> 个，
        进行中工单 {{ gapReport.active_order_count }} 张。
      </div>
      <div class="table-scroll">
        <table class="data-table sp-gap-table">
          <thead>
            <tr>
              <th>日期</th><th>时段</th><th>监测项</th><th>缺项判定</th>
              <th>当前有效采用值</th><th>关联补采工单</th><th>派发 / 办理</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="slot in gapReport.slots"
              :key="slot.gap_key"
              :data-testid="`gap-row-${slot.date || 'na'}-${slot.slot}-${slot.field}`"
              :data-gap-key="slot.gap_key"
              :data-status="slot.status"
            >
              <td>{{ slot.date || '—' }}</td>
              <td><span class="sp-slot-tag" :class="`slot-${slot.slot}`">{{ slot.slot }}</span></td>
              <td>{{ slot.item }}<small v-if="slot.unit">（{{ slot.unit }}）</small></td>
              <td>
                <span class="sp-badge" :class="slot.status === '空缺' ? 'bad' : 'ok'" data-testid="gap-status">
                  {{ slot.status }}
                </span>
              </td>
              <td>
                <template v-if="slot.effective">
                  <strong>{{ slot.effective.value || '—' }}</strong>
                  <span class="sp-muted">（记录 #{{ slot.effective.record_id }}<template v-if="slot.effective.adopted === true"> · 工单采纳</template>）</span>
                </template>
                <span v-else class="sp-text-bad">无有效记录</span>
              </td>
              <td>
                <button
                  v-if="slot.order"
                  class="link"
                  type="button"
                  :data-testid="`gap-open-order-${slot.order.id}`"
                  @click="openOrder(slot.order.id)"
                >
                  {{ slot.order.order_no }}
                  <span class="sp-muted">[{{ slot.order.status }}]</span>
                </button>
                <span v-else class="sp-muted">—</span>
              </td>
              <td class="row-actions">
                <button
                  v-if="slot.status === '空缺' && !slot.active_order"
                  class="btn primary sp-mini"
                  type="button"
                  data-testid="gap-dispatch"
                  :data-gap-key="slot.gap_key"
                  :disabled="dispatchingKey === slot.gap_key"
                  @click="dispatchGap(slot)"
                >
                  {{ dispatchingKey === slot.gap_key ? '派发中…' : '派补采单' }}
                </button>
                <button
                  v-else-if="slot.active_order"
                  class="btn sp-mini"
                  type="button"
                  :data-testid="`gap-view-active-${slot.active_order.id}`"
                  @click="openOrder(slot.active_order.id)"
                >
                  打开可办理工单
                </button>
                <span v-else class="sp-muted">该时段已覆盖</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 工单清单 -->
    <div class="sp-orders-head">
      <h3 class="sp-title">补采工作单（采样班工作台）</h3>
      <div class="sp-orders-filter">
        <select v-model="orderStatusFilter" data-testid="order-status-filter" @change="loadOrders">
          <option value="">全部状态</option>
          <option v-for="s in statusOptions" :key="s" :value="s">{{ s }}</option>
        </select>
        <button class="btn" type="button" data-testid="orders-refresh" @click="loadOrders">刷新工单</button>
      </div>
    </div>
    <div class="table-scroll">
      <table class="data-table" data-testid="order-list">
        <thead>
          <tr>
            <th>工单号</th><th>补采目标（站/日期/时段/项）</th><th>状态</th>
            <th>领单人</th><th>采纳值</th><th>派发时间</th><th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="o in orders"
            :key="o.id"
            :data-testid="`order-row-${o.id}`"
            :data-status="o.status"
          >
            <td>
              <button class="link" type="button" :data-testid="`order-open-${o.id}`" @click="openOrder(o.id)">
                {{ o.order_no }}
              </button>
            </td>
            <td class="sp-target-cell">{{ o.target_text }}</td>
            <td><span class="sp-badge" :class="statusClass(o.status)">{{ o.status }}</span></td>
            <td>{{ o.assignee || '待领单' }}</td>
            <td>{{ o.adopted_value || '—' }}</td>
            <td class="sp-nowrap">{{ o.created_at }}</td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`order-detail-${o.id}`" @click="openOrder(o.id)">
                打开工单
              </button>
            </td>
          </tr>
          <tr v-if="!orders.length">
            <td colspan="7" class="empty-state">暂无补采工作单；先在上方查询缺项并「派补采单」</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 工单详情弹窗 -->
    <div
      v-if="detailOrder"
      class="modal-backdrop"
      data-testid="order-detail-modal"
      @click.self="closeDetail"
    >
      <div class="modal sp-modal" role="dialog" aria-label="站点补采工作单详情">
        <div class="sp-modal-head">
          <div>
            <h3 class="sp-modal-title">
              {{ detailOrder.order_no }}
              <span class="sp-badge" :class="statusClass(detailOrder.status)" data-testid="order-detail-status">
                {{ detailOrder.status }}
              </span>
            </h3>
            <p class="sp-target">{{ detailOrder.target_text }}</p>
          </div>
          <button class="btn ghost" type="button" data-testid="order-detail-close" @click="closeDetail">关闭</button>
        </div>

        <dl class="sp-meta-grid">
          <div><dt>站点</dt><dd>{{ detailOrder.station_code }} / {{ detailOrder.station_name }}</dd></div>
          <div><dt>缺失日期</dt><dd>{{ detailOrder.date }}</dd></div>
          <div><dt>缺失时段</dt><dd>{{ detailOrder.slot }}</dd></div>
          <div><dt>监测项</dt><dd>{{ detailOrder.item }}（字段 {{ detailOrder.field }}）</dd></div>
          <div><dt>派发</dt><dd>{{ detailOrder.actor }} · {{ detailOrder.created_at }}</dd></div>
          <div>
            <dt>领单</dt>
            <dd>{{ detailOrder.assignee || '待领单' }}<span v-if="detailOrder.claimed_at"> · {{ detailOrder.claimed_at }}</span></dd>
          </div>
          <div><dt>关闭时间</dt><dd>{{ detailOrder.closed_at || '—' }}</dd></div>
          <div>
            <dt>采纳记录</dt>
            <dd>
              <span v-if="detailOrder.adopted_record_id">#{{ detailOrder.adopted_record_id }} = {{ detailOrder.adopted_value }}</span>
              <span v-else>—</span>
            </dd>
          </div>
        </dl>
        <p class="sp-reason">派发缘由：{{ detailOrder.reason }}</p>

        <!-- 领单办理区 -->
        <div v-if="detailOrder.status === '已派发'" class="sp-action-box" data-testid="claim-box">
          <label class="sp-field sp-inline-field">
            <span>领单补采人 / 采样班</span>
            <input v-model="claimAssignee" :data-testid="`order-assignee-${detailOrder.id}`" placeholder="如 补采人" />
          </label>
          <button
            class="btn primary"
            type="button"
            :data-testid="`order-claim-${detailOrder.id}`"
            :disabled="actionBusy"
            @click="doClaim"
          >
            {{ actionBusy ? '办理中…' : '领单' }}
          </button>
        </div>

        <!-- 补采提交区 -->
        <div v-else-if="detailOrder.status === '已领单'" class="sp-action-box" data-testid="submit-box">
          <div class="sp-submit-row">
            <label class="sp-field">
              <span>补采人</span>
              <input v-model="submitReporter" :data-testid="`order-reporter-${detailOrder.id}`" />
            </label>
            <label class="sp-field sp-grow">
              <span>本次{{ detailOrder.item }}读数（对准 {{ detailOrder.date }} {{ detailOrder.slot }}）</span>
              <input
                v-model="submitValue"
                :data-testid="`order-submit-value-${detailOrder.id}`"
                :placeholder="`如 20 或 20${detailOrder.unit || '℃'}`"
                @keyup.enter="doSubmit"
              />
            </label>
            <label class="sp-field">
              <span>备注</span>
              <input v-model="submitRemark" data-testid="order-submit-remark" placeholder="可选" />
            </label>
          </div>
          <button
            class="btn primary"
            type="button"
            :data-testid="`order-submit-${detailOrder.id}`"
            :disabled="actionBusy"
            @click="doSubmit"
          >
            {{ actionBusy ? '提交中…' : '提交补采记录并采纳关闭' }}
          </button>
        </div>

        <div v-else-if="detailOrder.status === '已关闭'" class="sp-adopted-banner" data-testid="order-closed-banner">
          ✅ 工单已关闭：缺口处采用记录
          <strong>#{{ detailOrder.adopted_record_id }}（{{ detailOrder.adopted_value }}）</strong> 回填；
          两份原始记录均保留在下方清单与水质监测模块，未采用记录可查看转向去向。
        </div>

        <p
          v-if="actionMessage"
          class="sp-message"
          :class="actionOk ? 'ok' : 'bad'"
          data-testid="order-action-message"
        >
          {{ actionMessage }}
        </p>

        <!-- 关联记录：两份原记录都在，采纳/转向一目了然 -->
        <h4 class="sp-section-title">关联水质记录（{{ detailOrder.records.length }} 份）</h4>
        <div class="sp-records" data-testid="order-detail-records">
          <article
            v-for="ref in detailOrder.records"
            :key="`${ref.record_id}-${ref.role}-${ref.submitted_at}`"
            class="sp-record-card"
            :class="recordCardClass(ref)"
            :data-testid="`order-record-${ref.record_id}`"
          >
            <div class="sp-record-head">
              <strong>水质记录 #{{ ref.record_id }}</strong>
              <span class="sp-badge" :class="adoptBadgeClass(ref.adopted)" data-testid="record-adoption-badge">
                {{ adoptLabel(ref) }}
              </span>
            </div>
            <div class="sp-record-body">
              <span>来源角色：{{ ref.role }}</span>
              <span>{{ detailOrder.item }}读数：<strong>{{ ref.value }}</strong></span>
              <span v-if="ref.reporter">办理人：{{ ref.reporter }}</span>
              <span>{{ ref.submitted_at }}</span>
            </div>
            <div v-if="ref.redirect_to" class="sp-redirect" data-testid="record-redirect">
              🔀 该笔记录未获采用，办理人可查看转向：已转向
              <strong>{{ ref.redirect_to.order_no }}</strong> 采纳的对应记录
              <strong>#{{ ref.redirect_to.record_id }}</strong>（{{ ref.redirect_to.value }}）
            </div>
          </article>
          <p v-if="!detailOrder.records.length" class="sp-muted">工单尚未关联任何水质记录。</p>
        </div>

        <!-- 事件流 -->
        <h4 class="sp-section-title">办理事件</h4>
        <ol class="sp-events" data-testid="order-events">
          <li v-for="(ev, idx) in detailOrder.events" :key="idx">
            <span class="sp-event-time">{{ ev.at }}</span>
            <span class="sp-event-type">{{ ev.type }}</span>
            <span class="sp-event-detail">{{ ev.detail }}</span>
          </li>
        </ol>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { listEntries } from '@/api/backend-service'
import {
  supplementApi,
  type GapSlot,
  type OrderRecordRef,
  type SupplementOrder,
} from '@/api/supplement'
import type { EntryRow } from '@/data/types'

const slotOptions = ['上午', '中午', '下午', '晚间']
const itemOptions = ['水温', '盐度', '溶解氧', 'pH', '浊度']
const statusOptions = ['已派发', '已领单', '已关闭', '已取消']

function todayStr(): string {
  const d = new Date()
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  return `${d.getFullYear()}-${mm}-${dd}`
}

// 缺项筛选表单：默认带出演练站点 stat_a61 与今天的上午水温，打开页面即可看到缺口。
const gapStation = ref('stat_a61')
const gapDate = ref(todayStr())
const gapSlot = ref('上午')
const gapItem = ref('水温')
const gapLoading = ref(false)
const gapReport = ref<import('@/api/supplement').GapReport | null>(null)
const gapMessage = ref('')
const gapMessageKind = ref<'ok' | 'bad' | 'info' | ''>('')
const dispatchingKey = ref('')

const stationOptions = ref<{ code: string; name: string }[]>([])
const orders = ref<SupplementOrder[]>([])
const orderStatusFilter = ref('')

const detailOrder = ref<SupplementOrder | null>(null)
const actionBusy = ref(false)
const actionMessage = ref('')
const actionOk = ref(true)
const claimAssignee = ref('补采人')
const submitReporter = ref('补采人')
const submitValue = ref('')
const submitRemark = ref('')

async function loadStationOptions(): Promise<void> {
  try {
    const result = await listEntries('station_register', {})
    stationOptions.value = result.items
      .map((row: EntryRow) => ({
        code: String(row['站点编号'] ?? ''),
        name: String(row['站点名称'] ?? ''),
      }))
      .filter((option) => option.code !== '')
  } catch {
    // 站点候选只是辅助输入，失败时保留自由输入
  }
}

async function runGapQuery(): Promise<void> {
  gapLoading.value = true
  gapMessage.value = ''
  gapMessageKind.value = ''
  try {
    gapReport.value = await supplementApi.queryGaps({
      station: gapStation.value.trim(),
      date: gapDate.value,
      slot: gapSlot.value,
      item: gapItem.value,
    })
    if (gapReport.value.total_gaps === 0) {
      gapMessage.value = `当前条件下未发现${gapItem.value}空缺（所选时段均已有有效记录或工单覆盖）`
      gapMessageKind.value = 'info'
    }
  } catch (error) {
    gapReport.value = null
    gapMessage.value = error instanceof Error ? error.message : '缺项查询失败'
    gapMessageKind.value = 'bad'
  } finally {
    gapLoading.value = false
  }
}

function resetGapForm(): void {
  gapStation.value = ''
  gapDate.value = todayStr()
  gapSlot.value = ''
  gapItem.value = '水温'
  void runGapQuery()
}

async function dispatchGap(slot: GapSlot): Promise<void> {
  dispatchingKey.value = slot.gap_key
  gapMessage.value = ''
  gapMessageKind.value = ''
  try {
    const result = await supplementApi.dispatch({
      station: gapStation.value.trim() || slot.station_token,
      date: slot.date || gapDate.value || undefined,
      slot: slot.slot,
      item: slot.item,
      actor: '站点登记台',
    })
    gapMessage.value = result.message
    gapMessageKind.value = result.ok ? 'ok' : 'bad'
    await Promise.all([runGapQuery(), loadOrders()])
  } catch (error) {
    gapMessage.value = error instanceof Error ? error.message : '派发失败'
    gapMessageKind.value = 'bad'
  } finally {
    dispatchingKey.value = ''
  }
}

async function loadOrders(): Promise<void> {
  try {
    const result = await supplementApi.listOrders({ status: orderStatusFilter.value, size: 200 })
    orders.value = result.items
  } catch {
    orders.value = []
  }
}

async function openOrder(id: number): Promise<void> {
  actionMessage.value = ''
  submitValue.value = ''
  submitRemark.value = ''
  try {
    detailOrder.value = await supplementApi.getOrder(id)
    claimAssignee.value = detailOrder.value.assignee || '补采人'
    submitReporter.value = detailOrder.value.assignee || '补采人'
  } catch (error) {
    gapMessage.value = error instanceof Error ? error.message : '工单读取失败'
    gapMessageKind.value = 'bad'
  }
}

function closeDetail(): void {
  detailOrder.value = null
  actionMessage.value = ''
}

async function refreshDetail(): Promise<void> {
  if (!detailOrder.value) return
  detailOrder.value = await supplementApi.getOrder(detailOrder.value.id)
}

async function doClaim(): Promise<void> {
  if (!detailOrder.value) return
  actionBusy.value = true
  actionMessage.value = ''
  try {
    const result = await supplementApi.claim(detailOrder.value.id, claimAssignee.value.trim() || '补采人')
    actionOk.value = result.ok
    actionMessage.value = result.message
    if (result.ok) {
      await refreshDetail()
      await Promise.all([loadOrders(), runGapQuery()])
    }
  } catch (error) {
    actionOk.value = false
    actionMessage.value = error instanceof Error ? error.message : '领单失败'
  } finally {
    actionBusy.value = false
  }
}

async function doSubmit(): Promise<void> {
  if (!detailOrder.value) return
  const value = submitValue.value.trim()
  if (!value) {
    actionOk.value = false
    actionMessage.value = '请填写本次补采读数（例如 20 或 20℃）'
    return
  }
  actionBusy.value = true
  actionMessage.value = ''
  try {
    const values: Record<string, unknown> = { [detailOrder.value.field]: value }
    const reporter = submitReporter.value.trim() || claimAssignee.value.trim() || '补采人'
    const result = await supplementApi.submitRecord(
      detailOrder.value.id,
      values,
      reporter,
      submitRemark.value.trim() || undefined,
    )
    actionOk.value = result.ok
    actionMessage.value = result.message
    if (result.ok) {
      submitValue.value = ''
      submitRemark.value = ''
      await refreshDetail()
      await Promise.all([loadOrders(), runGapQuery()])
    }
  } catch (error) {
    actionOk.value = false
    actionMessage.value = error instanceof Error ? error.message : '补采记录提交失败'
  } finally {
    actionBusy.value = false
  }
}

function statusClass(status: string): string {
  if (status === '已关闭') return 'ok'
  if (status === '已领单') return 'info'
  if (status === '已派发') return 'warn'
  return 'muted'
}

function adoptBadgeClass(adopted: boolean | null): string {
  if (adopted === true) return 'ok'
  if (adopted === false) return 'bad'
  return 'warn'
}

function adoptLabel(ref: OrderRecordRef): string {
  if (ref.adopted === true) return '已采纳'
  if (ref.adopted === false) return '未采用·转向'
  return '候选待核验'
}

function recordCardClass(ref: OrderRecordRef): string {
  if (ref.adopted === true) return 'is-adopted'
  if (ref.adopted === false) return 'is-redirect'
  return 'is-pending'
}

onMounted(() => {
  void loadStationOptions()
  void runGapQuery()
  void loadOrders()
})
</script>

<style scoped>
.supplement-panel {
  background: linear-gradient(135deg, #eef6f1 0%, #f7faf8 100%);
  border: 1px solid #b9d4c6;
  border-radius: 12px;
  padding: 18px;
  margin-bottom: 16px;
}
.sp-intro { margin-bottom: 14px; }
.sp-title {
  margin: 0 0 6px;
  font-size: 16px;
  color: #173c32;
  border-bottom: 2px solid #4f8a6d;
  padding-bottom: 6px;
}
.sp-desc { margin: 0; font-size: 12.5px; line-height: 1.7; color: #466157; }
.sp-gap-form {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: flex-end;
  background: #fff;
  border: 1px solid #cfdbd5;
  border-radius: 10px;
  padding: 14px;
  margin-bottom: 12px;
}
.sp-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #50665e; min-width: 150px; flex: 1 1 150px; }
.sp-field input, .sp-field select {
  font: inherit;
  border: 1px solid #9eafa4;
  border-radius: 6px;
  padding: 8px;
  background: #fff;
  color: #192e27;
}
.sp-form-actions { display: flex; gap: 8px; align-items: center; }
.sp-message {
  margin: 8px 0;
  padding: 8px 12px;
  border-radius: 6px;
  font-size: 13px;
  border: 1px solid transparent;
}
.sp-message.ok { background: #e7f4ec; border-color: #9fcfb2; color: #1d6b43; }
.sp-message.bad { background: #fdecea; border-color: #f0b4ad; color: #b42318; }
.sp-message.info { background: #eaf1fb; border-color: #b9cdee; color: #2456a6; }
.sp-gap-result { margin-bottom: 18px; }
.sp-gap-summary { font-size: 13px; color: #344e40; margin-bottom: 8px; line-height: 1.7; }
.sp-text-bad { color: #b42318; }
.sp-text-ok { color: #1d6b43; }
.sp-gap-table td, .sp-gap-table th { font-size: 12.5px; }
.sp-slot-tag {
  display: inline-block;
  padding: 1px 8px;
  border-radius: 10px;
  font-size: 11px;
  background: #e6ede7;
  color: #344e40;
  white-space: nowrap;
}
.sp-slot-tag.slot-上午 { background: #fff3d6; color: #9a6b00; }
.sp-slot-tag.slot-下午 { background: #e3edff; color: #1d4ed8; }
.sp-slot-tag.slot-晚间 { background: #ece7fb; color: #5b3fb8; }
.sp-badge {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 10px;
  font-size: 11px;
  white-space: nowrap;
}
.sp-badge.ok { background: #e7f4ec; color: #1d6b43; border: 1px solid #9fcfb2; }
.sp-badge.bad { background: #fdecea; color: #b42318; border: 1px solid #f0b4ad; }
.sp-badge.warn { background: #fdf3e0; color: #9a6b00; border: 1px solid #ecd08a; }
.sp-badge.info { background: #e3edff; color: #1d4ed8; border: 1px solid #b9cdee; }
.sp-badge.muted { background: #eef1ef; color: #5b6b63; border: 1px solid #cfdbd5; }
.sp-mini { min-height: 32px !important; padding: 3px 10px !important; font-size: 12px; }
.sp-muted { color: #7a8a82; font-size: 12px; }
.sp-orders-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin: 6px 0 10px; }
.sp-orders-filter { display: flex; gap: 8px; align-items: center; }
.sp-orders-filter select { font: inherit; padding: 6px 8px; border: 1px solid #9eafa4; border-radius: 6px; background: #fff; }
.sp-target-cell { min-width: 220px; }
.sp-nowrap { white-space: nowrap; }
.sp-modal { width: min(880px, 100%); }
.sp-modal-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 12px; }
.sp-modal-title { margin: 0; font-size: 18px; display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.sp-target { margin: 6px 0 0; font-size: 13px; color: #466157; }
.sp-meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 8px 16px;
  margin: 12px 0;
  padding: 12px;
  background: #f4f8f5;
  border: 1px solid #dce7e0;
  border-radius: 8px;
}
.sp-meta-grid dt { font-size: 11px; color: #7a8a82; margin-bottom: 2px; }
.sp-meta-grid dd { margin: 0; font-size: 13px; color: #192e27; }
.sp-reason { font-size: 12.5px; color: #466157; background: #fafcfb; border-left: 3px solid #4f8a6d; padding: 8px 10px; border-radius: 0 6px 6px 0; }
.sp-action-box {
  display: flex;
  gap: 12px;
  align-items: flex-end;
  flex-wrap: wrap;
  background: #f0f7f3;
  border: 1px dashed #7fb096;
  border-radius: 10px;
  padding: 14px;
  margin: 12px 0;
}
.sp-inline-field { flex: 0 1 260px; }
.sp-submit-row { display: flex; gap: 12px; flex-wrap: wrap; width: 100%; }
.sp-grow { flex: 2 1 240px; }
.sp-adopted-banner {
  background: #e7f4ec;
  border: 1px solid #9fcfb2;
  color: #1d6b43;
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 13px;
  line-height: 1.7;
  margin: 12px 0;
}
.sp-section-title { font-size: 14px; color: #173c32; margin: 16px 0 8px; }
.sp-records { display: flex; flex-direction: column; gap: 8px; }
.sp-record-card { border: 1px solid #cfdbd5; border-radius: 8px; padding: 10px 12px; background: #fff; }
.sp-record-card.is-adopted { border-left: 4px solid #22a06b; background: #f4faf6; }
.sp-record-card.is-redirect { border-left: 4px solid #d9822b; background: #fffaf2; }
.sp-record-card.is-pending { border-left: 4px solid #c9a227; background: #fdfcf3; }
.sp-record-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; }
.sp-record-body { display: flex; flex-wrap: wrap; gap: 4px 16px; font-size: 12.5px; color: #344e40; }
.sp-redirect {
  margin-top: 6px;
  font-size: 12.5px;
  color: #9a5b00;
  background: #fdf3e0;
  border-radius: 6px;
  padding: 6px 10px;
  line-height: 1.6;
}
.sp-events { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.sp-events li { display: grid; grid-template-columns: 150px 96px 1fr; gap: 8px; font-size: 12px; line-height: 1.6; background: #fafcfb; border: 1px solid #e4ece7; border-radius: 6px; padding: 6px 10px; }
.sp-event-time { color: #7a8a82; white-space: nowrap; }
.sp-event-type { color: #173c32; font-weight: 700; white-space: nowrap; }
.sp-event-detail { color: #466157; }
@media (max-width: 720px) {
  .sp-events li { grid-template-columns: 1fr; gap: 2px; }
  .sp-field { flex-basis: 100%; }
}
</style>
