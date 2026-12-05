/** 桥面分幅放行专用接口封装：所有动作仍走统一 request（含 /api 代理）。 */
import { request } from './client'

export type Row = Record<string, any>

export interface ActionResponse {
  ok: boolean
  message: string
  [key: string]: any
}

async function postJson<T = ActionResponse>(path: string, body: unknown): Promise<T> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body ?? {}),
  })
  const data = (await response.json().catch(() => ({}))) as T & { detail?: string }
  if (!response.ok) {
    throw new Error(data?.detail ?? `接口返回 ${response.status}`)
  }
  return data
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error(`接口返回 ${response.status}，数据未更新`)
  return (await response.json()) as T
}

export interface SectionState {
  section_code: string
  幅面编号?: string
  section_name: string
  sort_order: number
  check_scope?: string
  findings_count: number
  passed_scopes: string[]
  blocked_scopes: { scope: string; conclusion: string }[]
  eligible: boolean
  traffic_status: string
  entry_permission: string
  reason: string
  effective_order_no?: string | null
}

export interface OrderBrief extends Row {
  id: number
  order_no: string
  application_no: string
  section_code: string
  section_name: string
  window_id: string
  window_name: string
  status: '候选' | '待签收' | '转下轮' | '已移交'
  candidate_seq: number
  guidance_allocated: boolean
  allocated_window_id?: string | null
  next_window_id?: string | null
  passed_scopes: string[]
  released_scopes: string[]
  signer?: string | null
  signed_at?: string | null
  signature_no?: string | null
  rounds: Row[]
  events: Row[]
  replay_count?: number
}

export interface WindowView {
  window_id: string
  window_name: string
  window_date: string
  window_type?: string
  guidance_capacity: number
  used_slots: number
  status: string
  note?: string
  orders: OrderBrief[]
}

export interface AcceptanceOverview {
  ok: boolean
  summary: {
    section_total: number
    released_count: number
    restricted_count: number
    effective_handover_count: number
    deferred_count: number
    pending_sign_count: number
    first_effective_order: OrderBrief | null
    deferred_sections: { section_code: string; section_name: string; order_no: string; next_window_id?: string }[]
    restricted_sections: { section_code: string; section_name: string; traffic_status: string; entry_permission: string; reason: string }[]
  }
  sections: SectionState[]
  windows: WindowView[]
  effective_handovers: OrderBrief[]
  deferred_orders: OrderBrief[]
  pending_sign_orders: OrderBrief[]
  checklist: Row[]
}

export interface ReleaseState {
  ok: boolean
  sections: SectionState[]
  findings: Row[]
  windows: WindowView[]
  orders: OrderBrief[]
  signatures: Row[]
  release_scopes: Row[]
  submissions: Row[]
  acceptance: AcceptanceOverview
}

function query(params: Record<string, string | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') search.set(key, value)
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

export const releaseApi = {
  state: () => getJson<ReleaseState>('/api/bridge-release/state'),
  acceptance: () => getJson<AcceptanceOverview>('/api/bridge-release/acceptance'),
  trace: (section?: string, orderId?: number) =>
    getJson<{ ok: boolean; orders: OrderBrief[]; signatures: Row[]; release_scopes: Row[] }>(
      `/api/bridge-release/trace${query({ section, order_id: orderId ? String(orderId) : undefined })}`,
    ),
  registerFinding: (body: Row) => postJson('/api/bridge-release/findings', body),
  registerApplication: (body: Row) => postJson('/api/bridge-release/applications', body),
  submitPartial: (body: Row) => postJson('/api/bridge-release/partial-handover', body),
  processWindow: (body: Row) => postJson('/api/bridge-release/process-window', body),
  signOrder: (id: number, body: Row) => postJson(`/api/bridge-release/orders/${id}/sign`, body),
}
