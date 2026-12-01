/** 影像归属交接 / 补证权限办理接口封装。 */
import { request } from './client'

export type WorkflowResult = {
  ok: boolean
  message: string
  duplicated?: boolean
  record?: Record<string, any> | null
  data?: Record<string, any> | null
}

export type ActorInfo = { id: string; name: string; role: string; aliases: string }

export type Board = {
  inspection_no: string
  round: Record<string, any>
  todo: RoundTodo
  items: Array<Record<string, any> & { permission: PermissionView }>
  handovers: Array<Record<string, any>>
  receipts: Array<Record<string, any>>
  postings: Array<Record<string, any>>
  signoffs: Array<Record<string, any>>
  archives: Array<Record<string, any>>
}

export type PermissionView = {
  item_code: string
  holder_actor: string
  holder_name: string
  status: string
  source: string
  grant_code: string | null
  granted_at: string | null
}

export type PhotoView = Record<string, any> & {
  code: string
  item_code: string
  kind: string
  uploader_actor: string
  uploader_name: string
  check_status: string
  receipt: null | {
    code: string
    receipt_status: string
    seal_no: string | null
    slip_status: string
    slip_no: string | null
    original_submitter_actor: string
    original_submitter_name: string
    file_registration: string
  }
  current_permission: PermissionView
}

export type RoundTodo = {
  round: Record<string, any>
  permissions: PermissionView[]
  grants: Array<Record<string, any>>
  photos: PhotoView[]
  pending_receipts: Array<Record<string, any>>
  handovers: Array<Record<string, any>>
  postings: Array<Record<string, any>>
  signoffs: Array<Record<string, any>>
}

async function postWorkflow(path: string, body: Record<string, unknown>): Promise<WorkflowResult> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  const payload = (await response.json()) as WorkflowResult
  return payload
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) {
    let detail = `接口返回 ${response.status}`
    try {
      const body = await response.json()
      detail = body?.detail ?? detail
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }
  return (await response.json()) as T
}

export function getActors(): Promise<{ items: ActorInfo[]; total: number }> {
  return getJson('/api/handover/actors')
}

export function getBoard(inspectionNo = 'I8'): Promise<Board> {
  return getJson(`/api/handover/board?inspection_no=${encodeURIComponent(inspectionNo)}`)
}

export function getRoundTodo(roundCode: string): Promise<RoundTodo> {
  return getJson(`/api/handover/rounds/${encodeURIComponent(roundCode)}/todo`)
}

export function getArchive(archiveNo: string): Promise<Record<string, any>> {
  return getJson(`/api/handover/archives/${encodeURIComponent(archiveNo)}`)
}

export function registerPhoto(body: {
  actor: string
  item_code: string
  code?: string
  kind?: string
  description?: string
  file_ref?: string
  shot_date?: string
}): Promise<WorkflowResult> {
  return postWorkflow('/api/handover/photos', { inspection_no: 'I8', ...body })
}

export function createHandover(body: {
  actor: string
  item_code: string
  to_actor: string
  from_actor?: string
  reason?: string
}): Promise<WorkflowResult> {
  return postWorkflow('/api/handover/handovers', { inspection_no: 'I8', ...body })
}

export function receiveOriginal(body: {
  actor: string
  photo_code?: string
  receipt_code?: string
  seal_no?: string
}): Promise<WorkflowResult> {
  return postWorkflow('/api/handover/receipts/receive', body)
}

export function postSlip(body: {
  actor: string
  photo_code?: string
  receipt_code?: string
  slip_no?: string
  slip_ref?: string
}): Promise<WorkflowResult> {
  return postWorkflow('/api/handover/receipts/slip', body)
}

export function submitSignoff(actor: string, note = ''): Promise<WorkflowResult> {
  return postWorkflow('/api/handover/signoff', { actor, inspection_no: 'I8', note })
}

export function archiveRound(actor: string): Promise<WorkflowResult> {
  return postWorkflow('/api/handover/archive', { actor, inspection_no: 'I8' })
}

/** 经通用模块入口提交（现场影像 / 工序验收），用于验证同一权限裁决在两个入口一致。 */
export async function genericCreate(
  moduleKey: 'photo_log' | 'inspection',
  actor: string,
  values: Record<string, string>,
): Promise<WorkflowResult> {
  const response = await request(`/api/${moduleKey}`, {
    method: 'POST',
    body: JSON.stringify({ actor, values }),
  })
  return (await response.json()) as WorkflowResult
}

/** 经通用模块动作入口办理（工序签认 / 影像台补传原联）。 */
export async function genericAction(
  moduleKey: 'photo_log' | 'inspection',
  entryId: number,
  action: string,
  actor: string,
  values: Record<string, string> = {},
): Promise<WorkflowResult> {
  const response = await request(`/api/${moduleKey}/${entryId}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, actor, values }),
  })
  return (await response.json()) as WorkflowResult
}

export async function listModuleRows(
  moduleKey: string,
): Promise<Array<Record<string, any>>> {
  const response = await request(`/api/${moduleKey}?size=200`)
  if (!response.ok) throw new Error('模块列表读取失败')
  const body = await response.json()
  return body.items ?? []
}
