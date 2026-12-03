/** 站点补采工作单前端接口：缺项筛选、幂等派发、领单、凭单提交、缺口时间轴。 */
import { request } from './client'

export type GapLink = {
  role?: string
  adopted?: boolean | null
  disposition?: string
  order_id?: number
  order_no?: string
  submitted_at?: string
  record_value?: string
  target?: string
  can_fill?: boolean
  note?: string
  redirect_to?: RedirectInfo | null
}

export type RedirectInfo = {
  order_id: number
  order_no: string
  record_id: number
  value: string
  adopted_by?: string
  at?: string
}

export type BriefRecord = {
  record_id: number
  监测站点: string
  监测时间: string
  水温读数?: string
  盐度读数?: string
  status?: string
  value?: string
  gap_link?: GapLink | null
  adopted?: boolean | null
  disposition?: string
  redirect_to?: RedirectInfo | null
  remark?: string
}

export type OrderBrief = {
  id: number
  order_no: string
  status: string
  station_token: string
  station_code?: string
  station_name?: string
  date: string
  slot: string
  item: string
  field: string
  target_text: string
  assignee?: string | null
  adopted_record_id?: number | null
  adopted_value?: string | null
  created_at?: string
  closed_at?: string | null
}

export type GapSlot = {
  gap_key: string
  station_token: string
  station_code: string
  station_name: string
  station_id?: number | null
  sea_area?: string
  date: string | null
  slot: string
  item: string
  field: string
  unit: string
  status: '空缺' | '已覆盖'
  effective: BriefRecord | null
  records: BriefRecord[]
  active_order: OrderBrief | null
  order: OrderBrief | null
}

export type GapReport = {
  ok: boolean
  station: {
    token: string
    resolved: boolean
    station_id?: number | null
    station_code: string
    station_name: string
    sea_area: string
    aliases: string[]
    water_quality_records: number
  }
  query: { date?: string | null; slot?: string | null; item: string; field: string }
  slots: GapSlot[]
  gaps: GapSlot[]
  total_slots: number
  total_gaps: number
  active_order_count: number
}

export type OrderRecordRef = {
  record_id: number
  role: string
  adopted: boolean | null
  value: string
  field?: string
  reporter?: string
  submitted_at: string
  source?: string
  disposition?: string
  redirect_to?: RedirectInfo | null
}

export type OrderEvent = { at: string; type: string; actor?: string; detail: string }

export type SupplementOrder = OrderBrief & {
  entity: string
  pending: boolean
  abnormal: boolean
  station_id?: number | null
  sea_area: string
  aliases: string[]
  unit: string
  reason: string
  actor: string
  assignee: string | null
  assignee_role: string
  created_at: string
  dispatched_at: string
  claimed_at: string | null
  closed_at: string | null
  records: OrderRecordRef[]
  events: OrderEvent[]
  remark?: string
}

export type OrderListResult = { items: SupplementOrder[]; total: number; page: number; size: number }

export type OrderActionResult = {
  ok: boolean
  message: string
  order?: SupplementOrder
  record?: BriefRecord
  duplicated?: boolean
}

export type TimelineSlot = {
  date: string | null
  slot: string
  label: string
  item: string
  field: string
  unit: string
  value: string | null
  numeric: number | null
  record_id: number | null
  adopted: boolean
  source: string
  order_no?: string | null
  order_status?: string | null
  gap_filled: boolean
  raw_records: BriefRecord[]
}

export type GapTimeline = {
  ok: boolean
  station: string
  station_code: string
  station_name: string
  date?: string | null
  item: string
  field: string
  unit: string
  slots: TimelineSlot[]
  series: { date: string | null; slot: string; label: string; value: number | null; raw_value?: string; record_id: number; adopted: boolean }[]
  excluded_records: BriefRecord[]
  note: string
}

async function parseJson<T>(response: Response): Promise<T> {
  const data = (await response.json().catch(() => ({}))) as Record<string, unknown>
  if (!response.ok) {
    const detail = (data.detail as string) || `接口返回 ${response.status}`
    throw new Error(detail)
  }
  return data as T
}

async function getJson<T>(path: string): Promise<T> {
  return parseJson<T>(await request(path))
}

async function postJson<T>(path: string, body: Record<string, unknown>): Promise<T> {
  return parseJson<T>(
    await request(path, { method: 'POST', body: JSON.stringify(body) }),
  )
}

export const supplementApi = {
  meta: () =>
    getJson<{
      slots: string[]
      routine_slots: string[]
      items: { label: string; field: string; unit: string }[]
      statuses: string[]
      workflow: string[]
    }>('/api/supplement/meta'),

  queryGaps: (params: Record<string, string>) => {
    const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '')).toString()
    return getJson<GapReport>(`/api/supplement/gaps?${query}`)
  },

  listOrders: (params: Record<string, string | number> = {}) => {
    const query = new URLSearchParams(
      Object.entries(params)
        .filter(([, v]) => v !== '' && v !== undefined && v !== null)
        .map(([k, v]) => [k, String(v)]),
    ).toString()
    return getJson<OrderListResult>(`/api/supplement/orders?${query}`)
  },

  getOrder: (id: number) => getJson<SupplementOrder>(`/api/supplement/orders/${id}`),

  dispatch: (body: {
    station: string
    date?: string
    slot?: string
    item?: string
    actor?: string
    reason?: string
    remark?: string
  }) => postJson<OrderActionResult>('/api/supplement/orders', body),

  claim: (id: number, assignee: string, actor?: string) =>
    postJson<OrderActionResult>(`/api/supplement/orders/${id}/claim`, { assignee, actor }),

  submitRecord: (
    id: number,
    values: Record<string, unknown>,
    reporter?: string,
    remark?: string,
  ) => postJson<OrderActionResult>(`/api/supplement/orders/${id}/submit`, { values, reporter, remark }),

  timeline: (params: Record<string, string>) => {
    const query = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '')).toString()
    return getJson<GapTimeline>(`/api/supplement/timeline?${query}`)
  },
}
