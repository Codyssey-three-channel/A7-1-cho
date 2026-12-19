import { useEffect, useState } from 'react'
import { api, useApi, assetUrl } from '../api.js'
import { Badge, Loader, ProvisionalBadge } from '../components.jsx'
import {
  ACTION_TYPE, EVENT_STATUS, FOLLOW_UP, JUDGMENT, RISK, RULE, fmtTime, label, objectName,
} from '../labels.js'

const FILTERS = [
  { key: 'open', label: '조치 필요', status: 'needs_check,confirmed' },
  { key: 'in_use', label: '사용 중 예외', status: 'in_use' },
  { key: 'closed', label: '종결', status: 'action_done,false_positive' },
  { key: 'all', label: '전체', status: '' },
]
const CLOSED = ['action_done', 'false_positive']

function ActionForm({ event, onSaved }) {
  const [type, setType] = useState('')
  const [reason, setReason] = useState('')
  const [actor, setActor] = useState(event.manager || '')
  const [minutes, setMinutes] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  const needsTime = type === 'in_use' || type === 'moving'

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const body = {
        action_type: type,
        reason: reason.trim() || null,
        actor: actor.trim() || null,
        valid_minutes: minutes ? Number(minutes) : null,
      }
      const updated = await api(`/api/events/${event.id}/actions`, { method: 'POST', json: body })
      setType('')
      setReason('')
      setMinutes('')
      onSaved(updated)
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }

  if (CLOSED.includes(event.status)) {
    return <p className="muted">종결된 알람입니다. 추가 조치를 입력할 수 없습니다.</p>
  }

  return (
    <form className="action-form" onSubmit={submit}>
      <h3>조치 입력</h3>
      <fieldset className="choices">
        <legend>처리 종류</legend>
        {Object.entries(ACTION_TYPE).map(([k, v]) => (
          <label key={k} className={type === k ? 'choice selected' : 'choice'}>
            <input type="radio" name="action_type" value={k} checked={type === k} onChange={() => setType(k)} />
            <strong>{v.label}</strong>
            <span className="muted small">{v.hint}</span>
          </label>
        ))}
      </fieldset>
      <label>
        사유
        <textarea rows="2" maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="예: 3번 라인 부품 교체 작업 중" />
      </label>
      <div className="form-row">
        <label>
          처리자
          <input value={actor} maxLength={100} onChange={(e) => setActor(e.target.value)} />
        </label>
        <label>
          유효시간(분){needsTime ? ' · 비우면 30분' : ' · 선택'}
          <input type="number" min="1" max={7 * 24 * 60} value={minutes} onChange={(e) => setMinutes(e.target.value)} />
        </label>
      </div>
      <button type="submit" className="primary" disabled={!type || busy}>
        {busy ? '저장 중…' : '조치 저장'}
      </button>
      {error && <div className="notice notice-error">{error.message}</div>}
    </form>
  )
}

function EventDetail({ event, onSaved }) {
  return (
    <div className="card detail">
      <h2>
        알람 #{event.id} <Badge map={EVENT_STATUS} value={event.status} />
      </h2>
      {event.provisional && (
        <div className="provisional-note">
          <ProvisionalBadge /> 확정 전 잠정 알람입니다 (연속 {event.consecutive_count}회 관측). 고위험 구역이라 먼저
          알립니다.
        </div>
      )}
      <dl className="kv">
        <dt>판정</dt>
        <dd>
          <Badge map={JUDGMENT} value={event.judgment} />
          {event.judgment === 'violation_confirmed' && <span className="small"> 확정 {fmtTime(event.confirmed_at)}</span>}
        </dd>
        <dt>섹터·구역</dt>
        <dd>
          {event.sector_name} / {event.zone_name}
        </dd>
        <dt>규칙</dt>
        <dd>{label(RULE, event.rule)}</dd>
        <dt>위험도</dt>
        <dd>
          <Badge map={RISK} value={event.risk} />
        </dd>
        <dt>대상 객체</dt>
        <dd>{objectName(event)}</dd>
        <dt>담당자</dt>
        <dd>{event.manager || '-'}</dd>
        <dt>최초·최근 관측</dt>
        <dd>
          {fmtTime(event.first_seen_at)} ~ {fmtTime(event.last_seen_at)} (연속 {event.consecutive_count}회)
        </dd>
        {event.follow_up && (
          <>
            <dt>후속 점검</dt>
            <dd className={event.follow_up === 'recurred' ? 'tone-text-bad' : 'tone-text-ok'}>
              {FOLLOW_UP[event.follow_up] || event.follow_up}
            </dd>
          </>
        )}
      </dl>
      {event.evidence_url ? (
        <a href={assetUrl(event.evidence_url)} target="_blank" rel="noreferrer">
          <img className="evidence" src={assetUrl(event.evidence_url)} alt={`알람 #${event.id} 증거 이미지`} />
        </a>
      ) : (
        <p className="muted small">증거 이미지 없음</p>
      )}

      <h3>처리 이력</h3>
      {event.actions.length === 0 ? (
        <p className="muted small">아직 처리 기록 없음</p>
      ) : (
        <table className="compact">
          <thead>
            <tr>
              <th>시각</th>
              <th>처리</th>
              <th>처리자</th>
              <th>사유</th>
              <th>유효</th>
              <th>상태 변화</th>
            </tr>
          </thead>
          <tbody>
            {event.actions.map((a) => (
              <tr key={a.id}>
                <td>{fmtTime(a.created_at)}</td>
                <td>{label(ACTION_TYPE, a.action_type)}</td>
                <td>{a.actor || '-'}</td>
                <td className="small">{a.reason || '-'}</td>
                <td>{a.valid_until ? `~${fmtTime(a.valid_until)}` : '-'}</td>
                <td className="small">
                  {label(EVENT_STATUS, a.status_before)} → {label(EVENT_STATUS, a.status_after)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <ActionForm key={event.id} event={event} onSaved={onSaved} />
    </div>
  )
}

export default function Alarms({ sectorId, onSectorChange }) {
  const [filter, setFilter] = useState('open')
  const [provisionalOnly, setProvisionalOnly] = useState(false)
  const [selected, setSelected] = useState(null)
  const [savedMsg, setSavedMsg] = useState('')
  const sectors = useApi('/api/sectors')

  const params = new URLSearchParams()
  const status = FILTERS.find((f) => f.key === filter).status
  if (status) params.set('status', status)
  if (sectorId) params.set('sector_id', sectorId)
  if (provisionalOnly) params.set('provisional', 'true')
  params.set('limit', '200')
  const { data, loading, error, reload } = useApi(`/api/events?${params}`)

  // 목록이 바뀌면 선택 항목도 최신 내용으로 맞춘다
  useEffect(() => {
    if (!data || !selected) return
    const fresh = data.find((e) => e.id === selected.id)
    if (fresh) setSelected(fresh)
  }, [data]) // eslint-disable-line react-hooks/exhaustive-deps

  const onSaved = (updated) => {
    setSelected(updated)
    setSavedMsg(`알람 #${updated.id} 조치 저장됨 → ${label(EVENT_STATUS, updated.status)}`)
    reload()
  }

  return (
    <div>
      <div className="page-head">
        <h2>알람 처리</h2>
        <button type="button" onClick={reload}>
          새로고침
        </button>
      </div>
      <div className="filters">
        {FILTERS.map((f) => (
          <button
            key={f.key}
            type="button"
            className={filter === f.key ? 'chip active' : 'chip'}
            onClick={() => setFilter(f.key)}
          >
            {f.label}
          </button>
        ))}
        <select value={sectorId} onChange={(e) => onSectorChange(e.target.value)}>
          <option value="">전체 섹터</option>
          {(sectors.data || []).map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </select>
        <label className="inline">
          <input type="checkbox" checked={provisionalOnly} onChange={(e) => setProvisionalOnly(e.target.checked)} />
          고위험 잠정만
        </label>
      </div>
      {savedMsg && <div className="notice notice-ok">{savedMsg}</div>}
      <div className="split">
        <div className="card list">
          <Loader loading={loading} error={error} onRetry={reload}>
            {data && data.length === 0 && <p className="muted">해당 조건의 알람이 없습니다.</p>}
            {data && data.length > 0 && (
              <table className="compact clickable">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>구역·대상</th>
                    <th>판정</th>
                    <th>상태</th>
                    <th>최근 관측</th>
                  </tr>
                </thead>
                <tbody>
                  {data.map((e) => (
                    <tr
                      key={e.id}
                      className={selected && selected.id === e.id ? 'selected' : ''}
                      onClick={() => {
                        setSelected(e)
                        setSavedMsg('')
                      }}
                    >
                      <td>{e.id}</td>
                      <td>
                        {e.sector_name} / {e.zone_name}
                        <div className="muted small">
                          {objectName(e)} · 위험 {label(RISK, e.risk)}
                        </div>
                      </td>
                      <td>
                        <Badge map={JUDGMENT} value={e.judgment} />
                        {e.provisional && <ProvisionalBadge />}
                      </td>
                      <td>
                        <Badge map={EVENT_STATUS} value={e.status} />
                      </td>
                      <td className="small">{fmtTime(e.last_seen_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Loader>
        </div>
        {selected ? (
          <EventDetail event={selected} onSaved={onSaved} />
        ) : (
          <div className="card detail muted">왼쪽 목록에서 알람을 선택하세요.</div>
        )}
      </div>
    </div>
  )
}
