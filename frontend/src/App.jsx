import { useState } from 'react'
import { useApi, API_BASE } from './api.js'
import Dashboard from './pages/Dashboard.jsx'
import Alarms from './pages/Alarms.jsx'
import Reports from './pages/Reports.jsx'
import ZoneSetup from './pages/ZoneSetup.jsx'

const TABS = [
  { key: 'dashboard', label: '대시보드' },
  { key: 'alarms', label: '알람 처리' },
  { key: 'reports', label: '보고서' },
  { key: 'zones', label: '구역 설정' },
]

function HealthBadge() {
  const { data, error } = useApi('/api/health')
  if (error) return <span className="health tone-bad">서버 연결 안 됨</span>
  if (!data) return <span className="health">서버 확인 중…</span>
  if (data.status === 'ok') return <span className="health tone-ok">서버 정상 · 탐지기 {data.detector}</span>
  return (
    <span className="health tone-warn">
      서버 일부 이상 (DB {data.db}, 탐지기 {data.detector_ok ? '정상' : '오류'})
    </span>
  )
}

export default function App() {
  const [tab, setTab] = useState('dashboard')
  const [alarmSector, setAlarmSector] = useState('')

  const openAlarms = (sectorId) => {
    setAlarmSector(sectorId ? String(sectorId) : '')
    setTab('alarms')
  }

  return (
    <div className="app">
      <header className="topbar">
        <h1>안전선 점검 관리</h1>
        <nav className="tabs">
          {TABS.map((t) => (
            <button
              key={t.key}
              type="button"
              className={tab === t.key ? 'tab active' : 'tab'}
              onClick={() => setTab(t.key)}
            >
              {t.label}
            </button>
          ))}
        </nav>
        <HealthBadge />
      </header>
      <main>
        {tab === 'dashboard' && <Dashboard onOpenAlarms={openAlarms} />}
        {tab === 'alarms' && <Alarms sectorId={alarmSector} onSectorChange={setAlarmSector} />}
        {tab === 'reports' && <Reports />}
        {tab === 'zones' && <ZoneSetup />}
      </main>
      <footer className="muted small">API: {API_BASE}</footer>
    </div>
  )
}
