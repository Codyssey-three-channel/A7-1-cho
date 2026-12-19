import { tone as toneOf, label as labelOf } from './labels.js'

export function Badge({ map, value, children, tone, title }) {
  const t = tone || (map ? toneOf(map, value) : 'none')
  return (
    <span className={`badge tone-${t}`} title={title || (map && map[value] && map[value].hint) || undefined}>
      {children || (map ? labelOf(map, value) : value)}
    </span>
  )
}

export function ProvisionalBadge() {
  return (
    <span className="badge provisional" title="고위험 구역 위반 후보. 연속 관측으로 확정되기 전 먼저 알린 잠정 알람">
      ⚠ 고위험 잠정
    </span>
  )
}

/** 로딩·오류 표시. 오류가 있으면 children 대신 안내를 보여준다. */
export function Loader({ loading, error, onRetry, children }) {
  if (error) {
    return (
      <div className={`notice ${error.offline ? 'notice-offline' : 'notice-error'}`}>
        <strong>{error.offline ? '백엔드 서버에 연결되지 않습니다.' : '데이터를 불러오지 못했습니다.'}</strong>
        <div>{error.message}</div>
        {error.offline && <div className="muted">백엔드 실행 후 다시 시도하세요. (기본 주소 http://localhost:8000)</div>}
        {onRetry && (
          <button type="button" onClick={onRetry}>
            다시 시도
          </button>
        )}
      </div>
    )
  }
  if (loading && !children) return <div className="notice">불러오는 중…</div>
  return (
    <>
      {loading && <div className="loading-line">불러오는 중…</div>}
      {children}
    </>
  )
}

export function Bar({ value, max, tone = 'info', text }) {
  const pct = max > 0 ? Math.min(100, (value / max) * 100) : 0
  return (
    <div className="bar" title={text ?? String(value)}>
      <div className={`bar-fill tone-${tone}`} style={{ width: `${pct}%` }} />
      <span className="bar-text">{text ?? value}</span>
    </div>
  )
}
