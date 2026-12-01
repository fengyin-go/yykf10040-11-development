/** 统一请求封装：拼后端地址、抛网络错误、给页脚留一句可读的说明。 */
const API_BASE = import.meta.env.VITE_API_BASE ?? ''

/** 当前办理人（影像归属交接台选择后写入），通用模块请求也会带上 X-Actor。 */
export const ACTOR_STORAGE_KEY = 'workbench.actor'

export function currentActor(): string {
  try {
    return window.localStorage.getItem(ACTOR_STORAGE_KEY) ?? ''
  } catch {
    return ''
  }
}

export function request(path: string, init?: RequestInit): Promise<Response> {
  const url = path.startsWith('http') ? path : `${API_BASE}${path}`
  const actor = currentActor()
  const headers = new Headers(init?.headers)
  headers.set('Content-Type', 'application/json')
  if (actor && !headers.has('X-Actor')) headers.set('X-Actor', actor)
  return fetch(url, { ...init, headers }).catch((error: unknown) => {
    const detail = error instanceof Error ? error.message : '请求未送达'
    throw new Error(`接口请求失败：${detail}`)
  })
}

export async function fetchJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) {
    throw new Error(`接口返回 ${response.status}，数据未更新`)
  }
  return (await response.json()) as T
}
