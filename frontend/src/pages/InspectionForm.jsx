import { useState } from 'react'
import { api, assetUrl } from '../api.js'
import { Badge } from '../components.jsx'
import { JUDGMENT, fmtTime, label } from '../labels.js'

const VIDEO_RE = /\.(mp4|avi|mov|mkv|webm|m4v)$/i

function InspectionResult({ insp }) {
  return (
    <div className="result">
      <div className="result-head">
        점검 #{insp.id} · {fmtTime(insp.captured_at)} · 판정 <Badge map={JUDGMENT} value={insp.status} />
        {insp.detector_name && <span className="muted small"> 탐지기 {insp.detector_name}</span>}
      </div>
      {insp.status === 'inspection_unavailable' && (
        <div className="notice notice-offline">
          점검 불가로 기록되었습니다. 위반이 없다는 뜻이 아닙니다. {insp.error && `사유: ${insp.error}`}
        </div>
      )}
      {insp.zone_results.length > 0 && (
        <table className="compact">
          <thead>
            <tr>
              <th>구역 ID</th>
              <th>대상 ID</th>
              <th>판정</th>
              <th>근거</th>
              <th>알람</th>
            </tr>
          </thead>
          <tbody>
            {insp.zone_results.map((z, i) => (
              <tr key={i}>
                <td>{z.zone_id}</td>
                <td>{z.object_id}</td>
                <td>
                  <Badge map={JUDGMENT} value={z.status} />
                </td>
                <td className="small">{z.reason}</td>
                <td>{z.event_id ? `#${z.event_id}` : '-'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <details>
        <summary>탐지 {insp.detections.length}건</summary>
        <table className="compact">
          <thead>
            <tr>
              <th>객체</th>
              <th>신뢰도</th>
              <th>접지점</th>
              <th>구역</th>
              <th>판정</th>
            </tr>
          </thead>
          <tbody>
            {insp.detections.map((d) => (
              <tr key={d.id}>
                <td>{d.class_name}</td>
                <td>{d.confidence.toFixed(2)}</td>
                <td>{d.ground_point.map((v) => v.toFixed(3)).join(', ')}</td>
                <td>{d.zone_id ?? '-'}</td>
                <td>{label(JUDGMENT, d.judgment)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
      {insp.evidence_url && (
        <img className="evidence" src={assetUrl(insp.evidence_url)} alt={`점검 #${insp.id} 증거 이미지`} />
      )}
    </div>
  )
}

/** 이미지(또는 동영상) 업로드 점검 실행 */
export default function InspectionForm({ cameras, onDone }) {
  const [cameraId, setCameraId] = useState('')
  const [file, setFile] = useState(null)
  const [interval, setInterval_] = useState(1)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [result, setResult] = useState(null)

  const isVideo = file && (file.type.startsWith('video/') || VIDEO_RE.test(file.name))

  const submit = async (e) => {
    e.preventDefault()
    if (!cameraId || !file) return
    setBusy(true)
    setError(null)
    setResult(null)
    const form = new FormData()
    form.append('camera_id', cameraId)
    try {
      let out
      if (isVideo) {
        form.append('video', file)
        form.append('interval_sec', String(interval))
        out = await api('/api/inspections/video', { method: 'POST', form })
      } else {
        form.append('image', file)
        out = await api('/api/inspections', { method: 'POST', form })
      }
      setResult({ video: isVideo, out })
      onDone && onDone()
    } catch (err) {
      setError(err)
    } finally {
      setBusy(false)
    }
  }

  const last = result && (result.video ? result.out.inspections[result.out.inspections.length - 1] : result.out)

  return (
    <section className="card">
      <h2>점검 실행 (이미지·동영상 업로드)</h2>
      <form className="form-row" onSubmit={submit}>
        <label>
          카메라
          <select value={cameraId} onChange={(e) => setCameraId(e.target.value)} required>
            <option value="">선택</option>
            {cameras.map((c) => (
              <option key={c.id} value={c.id}>
                {c.sector_name ? `${c.sector_name} / ` : ''}
                {c.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          파일
          <input
            type="file"
            accept="image/*,video/*"
            onChange={(e) => setFile(e.target.files[0] || null)}
            required
          />
        </label>
        {isVideo && (
          <label>
            프레임 간격(초)
            <input
              type="number"
              min="0.1"
              step="0.1"
              value={interval}
              onChange={(e) => setInterval_(e.target.value)}
            />
          </label>
        )}
        <button type="submit" className="primary" disabled={busy || !cameraId || !file}>
          {busy ? '점검 중…' : '점검 실행'}
        </button>
      </form>
      {error && <div className="notice notice-error">{error.message}</div>}
      {result && result.video && (
        <div className="result-head">
          동영상 {result.out.processed_frames}프레임 점검 완료 (전체 {result.out.total_frames}프레임, {result.out.fps.toFixed(1)}fps) ·{' '}
          {Object.entries(result.out.status_counts).map(([k, v]) => (
            <span key={k}>
              <Badge map={JUDGMENT} value={k} /> {v}{' '}
            </span>
          ))}
          <div className="muted small">아래는 마지막 프레임 결과</div>
        </div>
      )}
      {last && <InspectionResult insp={last} />}
    </section>
  )
}
