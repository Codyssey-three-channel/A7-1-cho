import { useEffect } from 'react'
import { useApi, assetUrl } from '../api.js'
import { Badge, Loader, ProvisionalBadge } from '../components.jsx'
import {
  SECTOR_STATUS, CAMERA_STATE, JUDGMENT, RULE, RISK, fmtTime, label, objectName,
} from '../labels.js'
import InspectionForm from './InspectionForm.jsx'

const REFRESH_MS = 30000

/** 카메라 한 줄: 점검 불가와 위반 없음을 문장으로 분명히 구분 */
function cameraVerdict(cam) {
  const state = cam.inspection_state
  if (state === 'unavailable') return { text: '점검 불가: 위반 여부를 알 수 없음', tone: 'down' }
  if (state === 'stale') return { text: '점검 지연: 최신 상태를 알 수 없음', tone: 'down' }
  if (state === 'never') return { text: '아직 점검 안 함', tone: 'none' }
  const st = cam.latest_inspection && cam.latest_inspection.status
  if (st === 'normal') return { text: '점검됨: 위반 없음', tone: 'ok' }
  if (st === 'inspection_unavailable') return { text: '최근 점검 실패: 위반 여부를 알 수 없음', tone: 'down' }
  return { text: `점검됨: ${label(JUDGMENT, st)}`, tone: JUDGMENT[st] ? JUDGMENT[st].tone : 'none' }
}

function CameraRow({ cam }) {
  const v = cameraVerdict(cam)
  const insp = cam.latest_inspection
  return (
    <li className="cam-row">
      <div className="cam-head">
        <strong>{cam.name}</strong>
        <Badge map={CAMERA_STATE} value={cam.inspection_state} />
      </div>
      <div className={`verdict tone-text-${v.tone}`}>{v.text}</div>
      <div className="muted small">
        마지막 점검 {fmtTime(cam.last_inspected_at)} · 구역 {cam.zone_count}개
        {insp && insp.evidence_url && (
          <>
            {' · '}
            <a href={assetUrl(insp.evidence_url)} target="_blank" rel="noreferrer">
              최근 점검 이미지
            </a>
          </>
        )}
      </div>
      {cam.last_error && <div className="small tone-text-down">오류: {cam.last_error}</div>}
    </li>
  )
}

function SectorCard({ sector, onOpenAlarms }) {
  const st = SECTOR_STATUS[sector.status] || { label: sector.status, tone: 'none' }
  return (
    <section className={`card sector-card border-${st.tone}`}>
      <div className={`sector-status tone-${st.tone}`} title={st.hint}>
        {st.label}
      </div>
      <h2>{sector.name}</h2>
      {sector.description && <p className="muted small">{sector.description}</p>}
      <p className="small">{st.hint}</p>

      <div className="counts">
        <button type="button" className="count" onClick={() => onOpenAlarms(sector.id)} title="알람 처리 화면으로">
          <span className={`num ${sector.unresolved_count ? 'tone-text-bad' : ''}`}>{sector.unresolved_count}</span>
          <span>미확인·조치 대기</span>
        </button>
        <div className="count">
          <span className={`num ${sector.provisional_count ? 'tone-text-bad' : ''}`}>{sector.provisional_count}</span>
          <span>고위험 잠정 알람</span>
        </div>
        <div className="count">
          <span className="num">{sector.in_use_count}</span>
          <span>사용 중 예외</span>
        </div>
        <div className="count">
          <span className={`num ${sector.unavailable_camera_count ? 'tone-text-down' : ''}`}>
            {sector.unavailable_camera_count}/{sector.camera_count}
          </span>
          <span>점검 불가 카메라</span>
        </div>
      </div>
      {sector.provisional_count > 0 && (
        <div className="provisional-note">
          <ProvisionalBadge /> 고위험 구역 위반 후보가 있습니다. 확정 전이지만 먼저 현장을 확인하세요.
        </div>
      )}

      <h3>카메라</h3>
      {sector.cameras.length === 0 ? (
        <p className="muted small">등록된 카메라 없음</p>
      ) : (
        <ul className="plain">
          {sector.cameras.map((c) => (
            <CameraRow key={c.id} cam={c} />
          ))}
        </ul>
      )}

      <h3>구역</h3>
      {sector.zones.length === 0 ? (
        <p className="muted small">등록된 구역 없음</p>
      ) : (
        <table className="compact">
          <thead>
            <tr>
              <th>구역</th>
              <th>상태</th>
              <th>규칙·대상</th>
              <th>위험도</th>
              <th>미확인</th>
            </tr>
          </thead>
          <tbody>
            {sector.zones.map((z) => (
              <tr key={z.id}>
                <td>
                  {z.name}
                  <div className="muted small">담당 {z.manager || '-'}</div>
                </td>
                <td>
                  <Badge map={JUDGMENT} value={z.status} />
                  {z.provisional_count > 0 && <ProvisionalBadge />}
                </td>
                <td className="small">
                  {RULE[z.rule] ? RULE[z.rule].short : z.rule}
                  <div className="muted">{z.objects.map(objectName).join(', ') || '대상 없음'}</div>
                </td>
                <td>
                  <Badge map={RISK} value={z.risk} />
                </td>
                <td className={z.unresolved_count ? 'tone-text-bad strong' : ''}>{z.unresolved_count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

function Totals({ totals, sectors }) {
  const count = (s) => sectors.filter((x) => x.status === s).length
  return (
    <div className="summary">
      {['violation', 'warning', 'inspection_unavailable', 'no_inspection', 'normal'].map((s) => (
        <div key={s} className={`summary-item tone-${SECTOR_STATUS[s].tone}`} title={SECTOR_STATUS[s].hint}>
          <span className="num">{count(s)}</span>
          <span>{SECTOR_STATUS[s].label}</span>
        </div>
      ))}
      <div className="summary-item plain-item">
        <span className="num">{totals.unresolved_count || 0}</span>
        <span>미확인 알람</span>
      </div>
      <div className="summary-item plain-item">
        <span className="num">{totals.provisional_count || 0}</span>
        <span>고위험 잠정</span>
      </div>
    </div>
  )
}

export default function Dashboard({ onOpenAlarms }) {
  const { data, loading, error, reload } = useApi('/api/dashboard')

  useEffect(() => {
    const t = setInterval(reload, REFRESH_MS)
    return () => clearInterval(t)
  }, [reload])

  const cameras = data ? data.sectors.flatMap((s) => s.cameras.map((c) => ({ ...c, sector_name: s.name }))) : []

  return (
    <div>
      <div className="page-head">
        <h2>현장 현황</h2>
        <span className="muted small">
          {data && `기준 ${fmtTime(data.generated_at)} · 30초마다 갱신`}
        </span>
        <button type="button" onClick={reload}>
          새로고침
        </button>
      </div>
      <div className="legend small">
        <Badge tone="ok">정상</Badge> 점검됨, 위반 없음 · <Badge tone="warn">경계</Badge> 경계선 근접·부재 의심 ·{' '}
        <Badge tone="bad">위반</Badge> 위반 후보·확정 · <Badge tone="down">점검 불가</Badge> 장애로 점검 못 함(위반 없음 아님) ·{' '}
        <Badge tone="none">점검 이력 없음</Badge>
      </div>
      <Loader loading={loading} error={error} onRetry={reload}>
        {data && (
          <>
            <Totals totals={data.totals} sectors={data.sectors} />
            {data.sectors.length === 0 && <p className="notice">등록된 섹터가 없습니다. 구역 설정에서 추가하세요.</p>}
            <div className="grid">
              {data.sectors.map((s) => (
                <SectorCard key={s.id} sector={s} onOpenAlarms={onOpenAlarms} />
              ))}
            </div>
          </>
        )}
      </Loader>
      {data && <InspectionForm cameras={cameras} onDone={reload} />}
    </div>
  )
}
