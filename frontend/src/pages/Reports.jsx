import { useState } from 'react'
import { useApi } from '../api.js'
import { Bar, Loader } from '../components.jsx'
import QueryPanel from './QueryPanel.jsx'
import {
  ACTION_TYPE, EVENT_STATUS, FOLLOW_UP, JUDGMENT, RISK, fmtRate, fmtTime, label, objectName, tone,
} from '../labels.js'

const PERIODS = [
  { key: 'daily', label: '일간 (24시간)' },
  { key: 'weekly', label: '주간 (7일)' },
  { key: 'monthly', label: '월간 (30일)' },
]

function Kpi({ title, value, sub, toneName }) {
  return (
    <div className={`kpi ${toneName ? `border-${toneName}` : ''}`}>
      <div className="muted small">{title}</div>
      <div className="num">{value}</div>
      {sub && <div className="muted small">{sub}</div>}
    </div>
  )
}

/** 코드값별 건수를 가로 막대로 */
function Breakdown({ title, counts, map }) {
  const entries = Object.entries(counts || {}).sort((a, b) => b[1] - a[1])
  const max = Math.max(0, ...entries.map((e) => e[1]))
  return (
    <div className="card">
      <h3>{title}</h3>
      {entries.length === 0 ? (
        <p className="muted small">기록 없음</p>
      ) : (
        <table className="compact bars">
          <tbody>
            {entries.map(([k, v]) => (
              <tr key={k}>
                <td className="bar-label">{map ? label(map, k) : k}</td>
                <td>
                  <Bar value={v} max={max} tone={map && map[k] && map[k].tone ? tone(map, k) : 'info'} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}

function bucketLabel(iso, period) {
  const d = new Date(iso)
  return period === 'daily' ? `${d.getHours()}시` : `${d.getMonth() + 1}/${d.getDate()}`
}

function Trend({ trend, period }) {
  const max = Math.max(1, ...trend.map((t) => Math.max(t.inspections, t.events)))
  return (
    <div className="card">
      <h3>추이 ({period === 'daily' ? '시간별' : '일별'})</h3>
      <div className="legend small">
        <span className="swatch tone-info" /> 점검 <span className="swatch tone-bad" /> 이벤트{' '}
        <span className="swatch tone-ok" /> 종결
      </div>
      <div className="trend">
        {trend.map((t) => (
          <div
            key={t.start}
            className="trend-col"
            title={`${fmtTime(t.start)} 점검 ${t.inspections} · 이벤트 ${t.events} · 종결 ${t.resolved}`}
          >
            <div className="trend-bars">
              <div className="tbar tone-info" style={{ height: `${(t.inspections / max) * 100}%` }} />
              <div className="tbar tone-bad" style={{ height: `${(t.events / max) * 100}%` }} />
              <div className="tbar tone-ok" style={{ height: `${(t.resolved / max) * 100}%` }} />
            </div>
            <div className="trend-label">{bucketLabel(t.start, period)}</div>
          </div>
        ))}
      </div>
    </div>
  )
}

export default function Reports() {
  const [period, setPeriod] = useState('daily')
  const [sectorId, setSectorId] = useState('')
  const sectors = useApi('/api/sectors')
  const qs = new URLSearchParams({ period })
  if (sectorId) qs.set('sector_id', sectorId)
  const { data, loading, error, reload } = useApi(`/api/reports?${qs}`)

  return (
    <div>
      <div className="page-head">
        <h2>보고서</h2>
        <div className="filters">
          {PERIODS.map((p) => (
            <button
              key={p.key}
              type="button"
              className={period === p.key ? 'chip active' : 'chip'}
              onClick={() => setPeriod(p.key)}
            >
              {p.label}
            </button>
          ))}
          <select value={sectorId} onChange={(e) => setSectorId(e.target.value)}>
            <option value="">전체 섹터</option>
            {(sectors.data || []).map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </div>
      </div>
      <Loader loading={loading} error={error} onRetry={reload}>
        {data && (
          <>
            <p className="muted small">
              기간 {fmtTime(data.start)} ~ {fmtTime(data.end)}
            </p>
            <div className="kpis">
              <Kpi
                title="점검 건수"
                value={data.inspections.total}
                sub={`그중 점검 불가 ${data.inspections.unavailable}건`}
                toneName={data.inspections.unavailable ? 'down' : null}
              />
              <Kpi
                title="이벤트(알람) 건수"
                value={data.events.total}
                sub={`고위험 ${data.events.high_risk} · 잠정 ${data.events.provisional}`}
                toneName={data.events.total ? 'bad' : null}
              />
              <Kpi title="조치율" value={fmtRate(data.action_rate)} sub="처리 기록이 1건 이상 있는 비율" />
              <Kpi title="종결률" value={fmtRate(data.resolution_rate)} sub="조치 완료 또는 오탐으로 닫힌 비율" />
              <Kpi title="오탐률" value={fmtRate(data.false_positive_rate)} />
              <Kpi title="담당자 조치 기록" value={data.actions.total} />
            </div>

            <Trend trend={data.trend} period={data.period} />

            <div className="grid">
              <Breakdown title="점검 결과별" counts={data.inspections.by_status} map={JUDGMENT} />
              <Breakdown title="이벤트 판정별" counts={data.events.by_judgment} map={JUDGMENT} />
              <Breakdown title="이벤트 처리 상태별" counts={data.events.by_status} map={EVENT_STATUS} />
              <Breakdown title="조치 종류별" counts={data.actions.by_type} map={ACTION_TYPE} />
            </div>

            {Object.keys(data.follow_up).length > 0 && (
              <p className="small">
                조치 후 후속 점검:{' '}
                {Object.entries(data.follow_up)
                  .map(([k, v]) => `${FOLLOW_UP[k] || k} ${v}건`)
                  .join(' · ')}
              </p>
            )}

            <div className="card">
              <h3>섹터별</h3>
              <SectorTable rows={data.by_sector} />
            </div>

            <div className="card">
              <h3>반복 위반 (같은 구역·대상 2건 이상, 오탐 제외)</h3>
              {data.repeat_violations.length === 0 ? (
                <p className="muted small">반복 위반 없음</p>
              ) : (
                <table className="compact">
                  <thead>
                    <tr>
                      <th>섹터</th>
                      <th>구역</th>
                      <th>대상</th>
                      <th>위험도</th>
                      <th>건수</th>
                      <th>최근 관측</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.repeat_violations.map((r) => {
                      const max = data.repeat_violations[0].count
                      return (
                        <tr key={`${r.zone_id}-${r.object_id}`}>
                          <td>{r.sector_name}</td>
                          <td>{r.zone_name}</td>
                          <td>{objectName(r)}</td>
                          <td>{label(RISK, r.risk)}</td>
                          <td className="bar-cell">
                            <Bar value={r.count} max={max} tone="bad" text={`${r.count}건`} />
                          </td>
                          <td className="small">{fmtTime(r.last_seen_at)}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              )}
            </div>
          </>
        )}
      </Loader>
      <QueryPanel />
    </div>
  )
}

function SectorTable({ rows }) {
  const maxIns = Math.max(0, ...rows.map((r) => r.inspections))
  const maxEv = Math.max(0, ...rows.map((r) => r.events))
  return (
    <table className="compact">
      <thead>
        <tr>
          <th>섹터</th>
          <th>점검</th>
          <th>점검 불가</th>
          <th>이벤트</th>
          <th>미처리</th>
          <th>조치율</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.sector_id}>
            <td>{r.sector_name}</td>
            <td className="bar-cell">
              <Bar value={r.inspections} max={maxIns} tone="info" />
            </td>
            <td className={r.unavailable_inspections ? 'tone-text-down strong' : ''}>{r.unavailable_inspections}</td>
            <td className="bar-cell">
              <Bar value={r.events} max={maxEv} tone="bad" />
            </td>
            <td className={r.unresolved ? 'tone-text-bad strong' : ''}>{r.unresolved}</td>
            <td className="bar-cell">
              <Bar value={r.action_rate ?? 0} max={1} tone="ok" text={fmtRate(r.action_rate)} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
