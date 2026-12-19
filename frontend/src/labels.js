// 서버 코드값 → 화면 문구와 색상 등급(tone)
// tone: ok(초록) / warn(노랑) / bad(빨강) / down(회색 줄무늬, 점검 불가) / none(연회색, 점검 이력 없음) / info(파랑)

export const SECTOR_STATUS = {
  normal: { label: '정상', tone: 'ok', hint: '점검 결과 위반 없음' },
  warning: { label: '경계', tone: 'warn', hint: '경계선 근접 또는 부재 의심' },
  violation: { label: '위반', tone: 'bad', hint: '위반 후보 또는 확정 위반 있음' },
  inspection_unavailable: { label: '점검 불가', tone: 'down', hint: '카메라 장애·지연으로 점검이 되지 않음 (위반 없음이 아님)' },
  no_inspection: { label: '점검 이력 없음', tone: 'none', hint: '아직 한 번도 점검하지 않음' },
}

export const JUDGMENT = {
  normal: { label: '정상', tone: 'ok' },
  boundary_warning: { label: '경계 근접', tone: 'warn' },
  absence_candidate: { label: '부재 의심', tone: 'warn' },
  violation_candidate: { label: '위반 후보', tone: 'bad' },
  violation_confirmed: { label: '위반 확정', tone: 'bad' },
  inspection_unavailable: { label: '점검 불가', tone: 'down' },
  no_inspection: { label: '점검 이력 없음', tone: 'none' },
}

export const CAMERA_STATE = {
  ok: { label: '점검 정상', tone: 'ok', hint: '최근 점검이 정상적으로 수행됨' },
  stale: { label: '점검 지연', tone: 'down', hint: '점검 주기보다 오래 점검되지 않음 (점검 불가로 취급)' },
  unavailable: { label: '장애·점검 불가', tone: 'down', hint: '카메라 또는 탐지 장애로 점검 불가' },
  never: { label: '점검 이력 없음', tone: 'none', hint: '아직 점검한 적 없음' },
}

export const EVENT_STATUS = {
  needs_check: { label: '확인 필요', tone: 'bad' },
  confirmed: { label: '위반 확인됨(조치 대기)', tone: 'bad' },
  in_use: { label: '사용 중(예외)', tone: 'info' },
  false_positive: { label: '오탐 종결', tone: 'none' },
  action_done: { label: '조치 완료', tone: 'ok' },
}

export const ACTION_TYPE = {
  in_use: { label: '사용 중', hint: '작업에 쓰는 중이라 일시 예외 처리 (유효시간 기본 30분)' },
  moving: { label: '이동 작업 중', hint: '운반·이동 중이라 일시 예외 처리' },
  misplaced: { label: '정위치 이탈 확인', hint: '실제 위반으로 확인. 조치 대기 상태로 전환' },
  false_positive: { label: '오탐', hint: '잘못 탐지됨. 알람 종결' },
  unverifiable: { label: '확인 불가', hint: '현장 확인 못 함. 계속 확인 필요' },
  action_done: { label: '조치 완료', hint: '정리·이동 등 조치 끝. 알람 종결' },
}

export const RULE = {
  KEEP_IN: { label: '있어야 함 (KEEP_IN)', short: '있어야 함' },
  KEEP_OUT: { label: '없어야 함 (KEEP_OUT)', short: '없어야 함' },
}

export const RISK = {
  low: { label: '낮음', tone: 'none' },
  medium: { label: '보통', tone: 'warn' },
  high: { label: '높음', tone: 'bad' },
}

export const FOLLOW_UP = {
  improved: '후속 점검 개선',
  recurred: '후속 점검 재발',
}

export function label(map, key) {
  return (map[key] && map[key].label) || key || '-'
}

export function tone(map, key) {
  return (map[key] && map[key].tone) || 'none'
}

export function fmtTime(iso) {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('ko-KR', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  })
}

export function fmtRate(r) {
  return r === null || r === undefined ? '-' : `${Math.round(r * 1000) / 10}%`
}

export function objectName(o) {
  return o.display_name || o.object_name ? `${o.display_name || o.object_name} (${o.class_name})` : o.class_name
}
