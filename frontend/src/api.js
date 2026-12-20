import { useCallback, useEffect, useState } from 'react'

export const API_BASE = (import.meta.env.VITE_API_BASE || 'http://localhost:8000').replace(/\/$/, '')

export class ApiError extends Error {
  constructor(message, { status = null, offline = false, detail = null } = {}) {
    super(message)
    this.status = status
    this.offline = offline
    this.detail = detail
  }
}

function detailText(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (typeof detail.message === 'string') return detail.message
  if (Array.isArray(detail)) {
    return detail.map((d) => `${(d.loc || []).slice(1).join('.')}: ${d.msg}`).join(' / ')
  }
  return JSON.stringify(detail)
}

export async function api(path, { method = 'GET', json, form } = {}) {
  const opts = { method, headers: {} }
  if (json !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(json)
  } else if (form) {
    opts.body = form
  }
  let res
  try {
    res = await fetch(API_BASE + path, opts)
  } catch {
    throw new ApiError('서버에 연결할 수 없습니다. 백엔드가 켜져 있는지 확인하세요.', { offline: true })
  }
  if (res.status === 204) return null
  let body = null
  try {
    body = await res.json()
  } catch {
    body = null
  }
  if (!res.ok) {
    const msg = detailText(body && body.detail) || res.statusText
    throw new ApiError(`요청 실패 (${res.status}): ${msg}`, { status: res.status, detail: body && body.detail })
  }
  return body
}

/** 증거 이미지 등 백엔드 상대 경로를 절대 URL로 */
export function assetUrl(path) {
  if (!path) return null
  return path.startsWith('http') ? path : API_BASE + path
}

/** GET 요청 상태(로딩·오류·데이터)를 관리한다. path가 null이면 요청하지 않는다. */
export function useApi(path) {
  const [state, setState] = useState({ data: null, loading: !!path, error: null })
  const [tick, setTick] = useState(0)
  const reload = useCallback(() => setTick((t) => t + 1), [])

  useEffect(() => {
    if (!path) return
    let alive = true
    setState((s) => ({ ...s, loading: true, error: null }))
    api(path)
      .then((data) => alive && setState({ data, loading: false, error: null }))
      .catch((error) => alive && setState((s) => ({ ...s, loading: false, error })))
    return () => {
      alive = false
    }
  }, [path, tick])

  return { ...state, reload }
}
