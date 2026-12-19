import { useEffect, useRef, useState } from 'react'
import { api, useApi, assetUrl } from '../api.js'
import { Badge, Loader } from '../components.jsx'
import { RISK, RULE, label, objectName } from '../labels.js'

const round = (v) => Math.round(Math.min(1, Math.max(0, v)) * 10000) / 10000

/** 이미지 위 클릭으로 점 4개를 찍는 편집기. 좌표는 0~1 정규화 */
function PolygonEditor({ imageUrl, points, onChange, zones }) {
  const ref = useRef(null)
  const onClick = (e) => {
    if (points.length >= 4) return
    const r = ref.current.getBoundingClientRect()
    onChange([...points, [round((e.clientX - r.left) / r.width), round((e.clientY - r.top) / r.height)]])
  }
  const toStr = (pts) => pts.map((p) => p.join(',')).join(' ')
  return (
    <div className={`canvas ${points.length < 4 ? 'picking' : ''}`} ref={ref} onClick={onClick}>
      {imageUrl ? <img src={imageUrl} alt="카메라 화면" draggable="false" /> : <div className="canvas-empty">이미지 없음 (빈 화면 기준으로 좌표 지정)</div>}
      <svg viewBox="0 0 1 1" preserveAspectRatio="none">
        {zones.map((z) => (
          <polygon key={z.id} points={toStr(z.polygon)} className={`zone-poly rule-${z.rule}`} />
        ))}
        {points.length >= 2 && (
          <polygon points={toStr(points)} className={points.length === 4 ? 'draft-poly done' : 'draft-poly'} />
        )}
      </svg>
      {zones.map((z) => (
        <span key={z.id} className="zone-tag" style={{ left: `${z.polygon[0][0] * 100}%`, top: `${z.polygon[0][1] * 100}%` }}>
          {z.name}
        </span>
      ))}
      {points.map((p, i) => (
        <span key={i} className="pt" style={{ left: `${p[0] * 100}%`, top: `${p[1] * 100}%` }}>
          {i + 1}
        </span>
      ))}
    </div>
  )
}

/** "suitcase:부품 박스, chair:운반 대차" → [{class_name, display_name}] */
function parseObjects(text) {
  return text
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
    .map((s) => {
      const [c, ...rest] = s.split(':')
      return { class_name: c.trim(), display_name: rest.join(':').trim() || null }
    })
    .filter((o) => o.class_name)
}

function MiniCreate({ title, placeholder, onCreate }) {
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  return (
    <form
      className="form-row"
      onSubmit={async (e) => {
        e.preventDefault()
        setBusy(true)
        setErr(null)
        try {
          await onCreate(name.trim())
          setName('')
        } catch (x) {
          setErr(x)
        } finally {
          setBusy(false)
        }
      }}
    >
      <input value={name} onChange={(e) => setName(e.target.value)} placeholder={placeholder} maxLength={100} required />
      <button type="submit" disabled={busy || !name.trim()}>
        {title}
      </button>
      {err && <span className="small tone-text-bad">{err.message}</span>}
    </form>
  )
}

export default function ZoneSetup() {
  const sectors = useApi('/api/sectors')
  const [sectorId, setSectorId] = useState('')
  const cameras = useApi(sectorId ? `/api/cameras?sector_id=${sectorId}` : null)
  const [cameraId, setCameraId] = useState('')
  const zones = useApi(cameraId ? `/api/zones?camera_id=${cameraId}` : null)
  const latest = useApi(cameraId ? `/api/inspections?camera_id=${cameraId}&limit=10` : null)

  const [localImg, setLocalImg] = useState(null)
  const [points, setPoints] = useState([])
  const [form, setForm] = useState({ name: '', rule: 'KEEP_OUT', risk: 'medium', manager: '', interval: 30, objects: '' })
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)

  // 첫 섹터·카메라 자동 선택
  useEffect(() => {
    if (!sectorId && sectors.data && sectors.data.length) setSectorId(String(sectors.data[0].id))
  }, [sectors.data, sectorId])
  useEffect(() => {
    const list = cameras.data || []
    if (!list.some((c) => String(c.id) === cameraId)) setCameraId(list.length ? String(list[0].id) : '')
  }, [cameras.data]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    setPoints([])
    setLocalImg(null)
  }, [cameraId])
  useEffect(() => () => localImg && URL.revokeObjectURL(localImg), [localImg])

  const evidence = (latest.data || []).find((i) => i.evidence_url)
  const imageUrl = localImg || (evidence ? assetUrl(evidence.evidence_url) : null)
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }))

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setMsg(null)
    try {
      const zone = await api('/api/zones', {
        method: 'POST',
        json: {
          sector_id: Number(sectorId),
          camera_id: Number(cameraId),
          name: form.name.trim(),
          polygon: points,
          rule: form.rule,
          risk: form.risk,
          manager: form.manager.trim() || null,
          inspection_interval_sec: Number(form.interval) || 30,
        },
      })
      const objs = parseObjects(form.objects)
      for (const o of objs) {
        await api('/api/objects', { method: 'POST', json: { zone_id: zone.id, ...o } })
      }
      setMsg({ ok: true, text: `구역 "${zone.name}" 저장됨 (대상 객체 ${objs.length}개)` })
      setPoints([])
      setForm((f) => ({ ...f, name: '', objects: '' }))
      zones.reload()
    } catch (err) {
      setMsg({ ok: false, text: err.message })
    } finally {
      setBusy(false)
    }
  }

  const removeZone = async (z) => {
    if (!window.confirm(`구역 "${z.name}"을(를) 삭제할까요?`)) return
    try {
      await api(`/api/zones/${z.id}`, { method: 'DELETE' })
      setMsg({ ok: true, text: `구역 "${z.name}" 삭제됨` })
      zones.reload()
    } catch (err) {
      setMsg({ ok: false, text: err.status === 409 ? '알람 이력이 있는 구역은 삭제할 수 없습니다.' : err.message })
    }
  }

  const cam = (cameras.data || []).find((c) => String(c.id) === cameraId)

  return (
    <div>
      <div className="page-head">
        <h2>구역 설정</h2>
      </div>
      <Loader loading={sectors.loading} error={sectors.error} onRetry={sectors.reload}>
        {sectors.data && (
          <div className="split">
            <div>
              <section className="card">
                <h3>섹터</h3>
                <select value={sectorId} onChange={(e) => setSectorId(e.target.value)}>
                  {sectors.data.length === 0 && <option value="">섹터 없음</option>}
                  {sectors.data.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </select>
                <MiniCreate
                  title="섹터 추가"
                  placeholder="새 섹터 이름"
                  onCreate={async (name) => {
                    const s = await api('/api/sectors', { method: 'POST', json: { name } })
                    await sectors.reload()
                    setSectorId(String(s.id))
                  }}
                />
                <h3>카메라</h3>
                {cameras.error && <div className="notice notice-error">{cameras.error.message}</div>}
                <select value={cameraId} onChange={(e) => setCameraId(e.target.value)} disabled={!sectorId}>
                  {(cameras.data || []).length === 0 && <option value="">카메라 없음</option>}
                  {(cameras.data || []).map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name} {c.status === 'unavailable' ? '(장애)' : ''}
                    </option>
                  ))}
                </select>
                {sectorId && (
                  <MiniCreate
                    title="카메라 추가"
                    placeholder="새 카메라 이름"
                    onCreate={async (name) => {
                      const c = await api('/api/cameras', { method: 'POST', json: { sector_id: Number(sectorId), name } })
                      cameras.reload()
                      setCameraId(String(c.id))
                    }}
                  />
                )}
                {cam && cam.last_error && <p className="small tone-text-down">최근 오류: {cam.last_error}</p>}
              </section>

              <section className="card">
                <h3>등록된 구역</h3>
                <Loader loading={zones.loading} error={zones.error} onRetry={zones.reload}>
                  {zones.data && zones.data.length === 0 && <p className="muted small">이 카메라에 구역이 없습니다.</p>}
                  {zones.data && zones.data.length > 0 && (
                    <table className="compact">
                      <thead>
                        <tr>
                          <th>구역</th>
                          <th>규칙</th>
                          <th>위험도</th>
                          <th>담당</th>
                          <th />
                        </tr>
                      </thead>
                      <tbody>
                        {zones.data.map((z) => (
                          <tr key={z.id}>
                            <td>
                              {z.name}
                              <div className="muted small">{z.objects.map(objectName).join(', ') || '대상 없음'}</div>
                            </td>
                            <td className="small">{label(RULE, z.rule)}</td>
                            <td>
                              <Badge map={RISK} value={z.risk} />
                            </td>
                            <td>{z.manager || '-'}</td>
                            <td>
                              <button type="button" className="link" onClick={() => removeZone(z)}>
                                삭제
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </Loader>
              </section>
            </div>

            <section className="card">
              <h3>새 구역 그리기</h3>
              <p className="small">
                화면을 클릭해 꼭짓점 4개를 순서대로 찍으세요. 바닥 접지점 기준으로 판정하므로 바닥 영역을 둘러싸게 지정합니다.
                {' '}
                <span className="muted">
                  배경: {localImg ? '직접 고른 이미지' : evidence ? `최근 점검 #${evidence.id} 이미지` : '없음'}
                </span>
              </p>
              <div className="form-row">
                <label>
                  배경 이미지 바꾸기
                  <input
                    type="file"
                    accept="image/*"
                    onChange={(e) => {
                      const f = e.target.files[0]
                      setLocalImg(f ? URL.createObjectURL(f) : null)
                    }}
                  />
                </label>
                <button type="button" onClick={() => setPoints((p) => p.slice(0, -1))} disabled={!points.length}>
                  마지막 점 취소
                </button>
                <button type="button" onClick={() => setPoints([])} disabled={!points.length}>
                  다시 찍기
                </button>
              </div>
              <PolygonEditor imageUrl={imageUrl} points={points} onChange={setPoints} zones={zones.data || []} />
              <p className="small">
                점 {points.length}/4 {points.length > 0 && <span className="muted">· {points.map((p) => `(${p[0]}, ${p[1]})`).join(' ')}</span>}
              </p>

              <form className="zone-form" onSubmit={submit}>
                <label>
                  구역 이름
                  <input value={form.name} onChange={set('name')} maxLength={100} required placeholder="예: B 프레스 안전구역" />
                </label>
                <fieldset className="choices horizontal">
                  <legend>규칙</legend>
                  {Object.entries(RULE).map(([k, v]) => (
                    <label key={k} className={form.rule === k ? 'choice selected' : 'choice'}>
                      <input type="radio" name="rule" value={k} checked={form.rule === k} onChange={set('rule')} />
                      {v.label}
                    </label>
                  ))}
                </fieldset>
                <div className="form-row">
                  <label>
                    위험도
                    <select value={form.risk} onChange={set('risk')}>
                      {Object.entries(RISK).map(([k, v]) => (
                        <option key={k} value={k}>
                          {v.label}
                          {k === 'high' ? ' (위반 후보 즉시 잠정 알람)' : ''}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    담당자
                    <input value={form.manager} onChange={set('manager')} maxLength={100} />
                  </label>
                  <label>
                    점검 주기(초)
                    <input type="number" min="1" value={form.interval} onChange={set('interval')} />
                  </label>
                </div>
                <label>
                  대상 객체 (탐지 클래스:표시 이름, 쉼표로 구분)
                  <input value={form.objects} onChange={set('objects')} placeholder="suitcase:부품 박스, chair:운반 대차" />
                </label>
                <button type="submit" className="primary" disabled={busy || points.length !== 4 || !cameraId || !form.name.trim()}>
                  {busy ? '저장 중…' : points.length !== 4 ? `점 ${4 - points.length}개 더 찍어야 저장 가능` : '구역 저장'}
                </button>
                {msg && <div className={`notice ${msg.ok ? 'notice-ok' : 'notice-error'}`}>{msg.text}</div>}
              </form>
            </section>
          </div>
        )}
      </Loader>
    </div>
  )
}
