import { useState } from 'react'
import { api, useApi } from '../api.js'

/** 자연어 질문 → 생성 SQL → 결과 표. 백엔드 POST /api/query (읽기 전용 실행) */
export default function QueryPanel() {
  const info = useApi('/api/query/info')
  const [question, setQuestion] = useState('')
  const [running, setRunning] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)

  const run = async (q) => {
    const text = (q ?? question).trim()
    if (!text || running) return
    setQuestion(text)
    setRunning(true)
    setError(null)
    try {
      setResult(await api('/api/query', { method: 'POST', json: { question: text } }))
    } catch (e) {
      setResult(null)
      setError(e)
    } finally {
      setRunning(false)
    }
  }

  const onSubmit = (e) => {
    e.preventDefault()
    run()
  }

  const mode = info.data && info.data.mode
  const failedSql = error && error.detail && error.detail.sql

  return (
    <div className="card query-panel">
      <div className="query-head">
        <h3>질문으로 조회</h3>
        {mode && (
          <span className={`badge ${mode === 'llm' ? 'tone-info' : 'tone-none'}`}>
            {mode === 'llm' ? `LLM 연결 · ${info.data.model}` : '모의 변환 (API 키 없음)'}
          </span>
        )}
        <span className="muted small">읽기 전용 · 최대 {info.data ? info.data.max_rows : '…'}행</span>
      </div>
      <form className="query-form" onSubmit={onSubmit}>
        <input
          type="text"
          value={question}
          maxLength={500}
          placeholder="예: 지난주 A라인 통로 위반 몇 건이야"
          onChange={(e) => setQuestion(e.target.value)}
        />
        <button type="submit" className="primary" disabled={running || !question.trim()}>
          {running ? '조회 중…' : '조회'}
        </button>
      </form>
      {info.data && (
        <div className="filters">
          {info.data.examples.map((ex) => (
            <button key={ex} type="button" className="chip small" disabled={running} onClick={() => run(ex)}>
              {ex}
            </button>
          ))}
        </div>
      )}

      {error && (
        <div className={`notice ${error.offline ? 'notice-offline' : 'notice-error'}`}>
          <div>{error.message}</div>
          {failedSql && (
            <>
              <div className="small">생성된 SQL (실행하지 않음)</div>
              <pre className="sql">{failedSql}</pre>
            </>
          )}
        </div>
      )}

      {result && <QueryResult result={result} />}
    </div>
  )
}

function QueryResult({ result }) {
  return (
    <div className="query-result">
      {result.explanation && <p className="small">해석: {result.explanation}</p>}
      <div className="small muted">생성된 SQL</div>
      <pre className="sql">{result.sql}</pre>
      <p className="small muted">
        {result.row_count}행 · {result.elapsed_ms}ms
        {result.truncated && (
          <span className="tone-text-warn strong"> · 상한 {result.max_rows}행에서 잘림</span>
        )}
      </p>
      {result.row_count === 0 ? (
        <p className="muted small">결과 없음</p>
      ) : (
        <div className="list">
          <table className="compact">
            <thead>
              <tr>
                {result.columns.map((c, i) => (
                  <th key={`${c}-${i}`}>{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {result.rows.map((row, ri) => (
                <tr key={ri}>
                  {row.map((v, ci) => (
                    <td key={ci} className="small">
                      {v === null ? <span className="muted">-</span> : String(v)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
