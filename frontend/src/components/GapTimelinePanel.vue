<template>
  <section class="gt-panel" data-testid="gap-timeline-panel">
    <h3 class="gt-title">水质空缺时间轴（补采采纳值口径）</h3>
    <p class="gt-desc">
      选择站点与日期查看分时段水质时间轴：上午缺口由补采工作单回填后，
      时间轴在空缺处<strong>只计入本次被采纳的那一份记录</strong>；
      原班迟报等未获采用的记录仍保留在时段原始记录中，并标注转向的工单与对应记录；
      下午等其它时段读数不受上午补采影响。
    </p>

    <form class="gt-form" data-testid="timeline-form" @submit.prevent="runQuery">
      <label class="gt-field">
        <span>站点编号 / 名称</span>
        <input v-model="station" data-testid="timeline-station" placeholder="如 stat_a61" autocomplete="off" />
      </label>
      <label class="gt-field">
        <span>日期</span>
        <input v-model="date" type="date" data-testid="timeline-date" />
      </label>
      <label class="gt-field">
        <span>监测项</span>
        <select v-model="item" data-testid="timeline-item">
          <option v-for="it in itemOptions" :key="it" :value="it">{{ it }}</option>
        </select>
      </label>
      <button class="btn primary" type="submit" data-testid="timeline-query" :disabled="loading">
        {{ loading ? '查询中…' : '查询时间轴' }}
      </button>
    </form>

    <p v-if="error" class="error-text" data-testid="timeline-error">{{ error }}</p>

    <div v-if="timeline" data-testid="timeline-result">
      <div class="gt-axis">
        <article
          v-for="slot in timeline.slots"
          :key="`${slot.date}-${slot.slot}-${slot.field}`"
          class="gt-slot"
          :class="{ 'is-gap': !slot.gap_filled, 'is-adopted': slot.adopted }"
          :data-testid="`timeline-slot-${slot.slot}`"
          :data-slot="slot.slot"
          :data-value="slot.value ?? ''"
        >
          <div class="gt-slot-head">
            <span class="gt-slot-name">{{ slot.slot }}</span>
            <span class="gt-slot-date">{{ slot.date || '日期未知' }}</span>
          </div>
          <div class="gt-slot-value" data-testid="timeline-slot-value">
            <template v-if="slot.value">{{ slot.value }}</template>
            <template v-else><span class="gt-missing">空缺</span></template>
          </div>
          <div class="gt-slot-meta">
            采用记录 #{{ slot.record_id ?? '—' }} · {{ slot.source }}
          </div>
          <div v-if="slot.order_no" class="gt-slot-order">
            补采工单 {{ slot.order_no }}（{{ slot.order_status }}）
          </div>
          <ul class="gt-raw" data-testid="timeline-raw-records">
            <li
              v-for="record in slot.raw_records"
              :key="record.record_id"
              :class="{ 'is-redirect': record.adopted === false, 'is-adopted-li': record.adopted === true }"
              :data-testid="`timeline-raw-${record.record_id}`"
            >
              <span class="gt-raw-id">#{{ record.record_id }}</span>
              <span class="gt-raw-value">{{ record.value || record.水温读数 || '—' }}</span>
              <span class="gt-badge" :class="adoptClass(record.adopted)">{{ adoptLabel(record.adopted) }}</span>
              <span v-if="record.redirect_to" class="gt-redirect" data-testid="timeline-redirect">
                转向 {{ record.redirect_to.order_no }} 记录#{{ record.redirect_to.record_id }}（{{ record.redirect_to.value }}）
              </span>
            </li>
            <li v-if="!slot.raw_records.length" class="gt-muted">该时段暂无任何记录</li>
          </ul>
        </article>
      </div>

      <div v-if="bars.length" class="gt-chart" data-testid="timeline-chart" aria-label="时间轴采纳值柱状图">
        <div v-for="bar in bars" :key="`${bar.label}-${bar.record_id}`" class="gt-bar-col">
          <div class="gt-bar-track">
            <div
              class="gt-bar-fill"
              :class="{ adopted: bar.adopted }"
              :style="{ height: `${bar.height}px` }"
              :title="`${bar.label}：${bar.rawValue ?? bar.value}`"
            ></div>
          </div>
          <span class="gt-bar-value">{{ bar.value }}</span>
          <span class="gt-bar-label">{{ bar.slot }}</span>
        </div>
      </div>

      <p class="gt-note" data-testid="timeline-note">{{ timeline.note }}</p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { supplementApi, type GapTimeline } from '@/api/supplement'

const itemOptions = ['水温', '盐度', '溶解氧', 'pH', '浊度']

function todayStr(): string {
  const d = new Date()
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  return `${d.getFullYear()}-${mm}-${dd}`
}

const station = ref('stat_a61')
const date = ref(todayStr())
const item = ref('水温')
const loading = ref(false)
const error = ref('')
const timeline = ref<GapTimeline | null>(null)

const bars = computed(() => {
  if (!timeline.value) return []
  const points = timeline.value.series.filter((p) => typeof p.value === 'number')
  if (!points.length) return []
  const values = points.map((p) => p.value as number)
  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = max - min || 1
  return points.map((p) => ({
    ...p,
    rawValue: p.raw_value,
    height: 36 + ((p.value as number) - min) / span * 110,
  }))
})

async function runQuery(): Promise<void> {
  if (!station.value.trim()) {
    error.value = '请填写站点编号或名称'
    return
  }
  loading.value = true
  error.value = ''
  try {
    timeline.value = await supplementApi.timeline({
      station: station.value.trim(),
      date: date.value,
      item: item.value,
    })
  } catch (e) {
    timeline.value = null
    error.value = e instanceof Error ? e.message : '时间轴读取失败'
  } finally {
    loading.value = false
  }
}

function adoptClass(adopted: boolean | null | undefined): string {
  if (adopted === true) return 'ok'
  if (adopted === false) return 'bad'
  return 'warn'
}

function adoptLabel(adopted: boolean | null | undefined): string {
  if (adopted === true) return '工单采纳'
  if (adopted === false) return '未采用·转向'
  return '普通记录'
}

onMounted(() => {
  void runQuery()
})
</script>

<style scoped>
.gt-panel {
  background: linear-gradient(135deg, #eef4fb 0%, #f7faff 100%);
  border: 1px solid #b9cde4;
  border-radius: 12px;
  padding: 18px;
  margin-bottom: 16px;
}
.gt-title { margin: 0 0 6px; font-size: 16px; color: #16324f; border-bottom: 2px solid #3b7bbf; padding-bottom: 6px; }
.gt-desc { margin: 0 0 14px; font-size: 12.5px; line-height: 1.7; color: #44566b; }
.gt-form { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; background: #fff; border: 1px solid #cfd9e6; border-radius: 10px; padding: 14px; margin-bottom: 12px; }
.gt-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #50607a; min-width: 150px; flex: 1 1 150px; }
.gt-field input, .gt-field select { font: inherit; border: 1px solid #9fb2c8; border-radius: 6px; padding: 8px; background: #fff; color: #16283d; }
.gt-axis { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; margin-bottom: 16px; }
.gt-slot { background: #fff; border: 1px solid #cfd9e6; border-radius: 10px; padding: 12px 14px; display: flex; flex-direction: column; gap: 6px; }
.gt-slot.is-gap { border-style: dashed; border-color: #d9822b; background: #fffaf2; }
.gt-slot.is-adopted { border-left: 4px solid #22a06b; }
.gt-slot-head { display: flex; justify-content: space-between; align-items: baseline; }
.gt-slot-name { font-size: 15px; font-weight: 700; color: #16324f; }
.gt-slot-date { font-size: 11px; color: #7a8aa0; }
.gt-slot-value { font: 600 26px/1.2 'IBM Plex Mono', monospace; color: #16324f; }
.gt-missing { color: #d9822b; font-size: 20px; }
.gt-slot-meta { font-size: 12px; color: #50607a; }
.gt-slot-order { font-size: 12px; color: #1d4ed8; background: #e3edff; border-radius: 6px; padding: 3px 8px; width: fit-content; }
.gt-raw { list-style: none; margin: 6px 0 0; padding: 8px 0 0; border-top: 1px dashed #d8e0ea; display: flex; flex-direction: column; gap: 4px; }
.gt-raw li { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 12px; color: #33455c; }
.gt-raw li.is-redirect { background: #fff3e0; border-radius: 6px; padding: 4px 6px; }
.gt-raw li.is-adopted-li { background: #e7f4ec; border-radius: 6px; padding: 4px 6px; }
.gt-raw-id { font-family: monospace; color: #7a8aa0; }
.gt-raw-value { font-weight: 700; }
.gt-badge { padding: 1px 8px; border-radius: 10px; font-size: 10.5px; border: 1px solid transparent; }
.gt-badge.ok { background: #e7f4ec; color: #1d6b43; border-color: #9fcfb2; }
.gt-badge.bad { background: #fdecea; color: #b42318; border-color: #f0b4ad; }
.gt-badge.warn { background: #eef1f5; color: #50607a; border-color: #cfd9e6; }
.gt-redirect { width: 100%; color: #9a5b00; font-size: 11.5px; }
.gt-muted { color: #8a97a8; }
.gt-chart { display: flex; align-items: flex-end; gap: 18px; height: 200px; padding: 18px 12px 34px; background: #fff; border: 1px solid #cfd9e6; border-radius: 10px; margin-bottom: 10px; overflow-x: auto; }
.gt-bar-col { display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 4px; min-width: 56px; height: 100%; }
.gt-bar-track { flex: 1; display: flex; align-items: flex-end; width: 28px; }
.gt-bar-fill { width: 100%; border-radius: 5px 5px 0 0; background: linear-gradient(180deg, #4f93d6, #2f6fb3); min-height: 6px; transition: height 0.4s ease; }
.gt-bar-fill.adopted { background: linear-gradient(180deg, #34c07f, #1d8a57); }
.gt-bar-value { font-size: 12px; font-weight: 700; color: #16324f; }
.gt-bar-label { font-size: 12px; color: #50607a; }
.gt-note { font-size: 12px; color: #50607a; line-height: 1.7; margin: 6px 0 0; }
@media (max-width: 720px) {
  .gt-field { flex-basis: 100%; }
  .gt-chart { gap: 10px; }
}
</style>
