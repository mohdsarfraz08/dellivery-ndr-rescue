import { useEffect, useState } from 'react'

const API_BASE = 'http://127.0.0.1:8000'

const STATE_BADGE = {
  RESCUED: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
  ESCALATED: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
  OPTED_OUT: 'bg-zinc-600/30 text-zinc-300 border-zinc-500/40',
  RTO: 'bg-rose-500/20 text-rose-300 border-rose-500/40',
  AWAITING_INPUT: 'bg-sky-500/20 text-sky-300 border-sky-500/40',
  VALIDATING: 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40',
  INITIATED: 'bg-zinc-700/40 text-zinc-300 border-zinc-600',
}

export default function App() {
  const [kpis, setKpis] = useState(null)
  const [cases, setCases] = useState([])
  const [selectedId, setSelectedId] = useState(null)
  const [detail, setDetail] = useState(null)
  const [showSanitized, setShowSanitized] = useState(false)
  const [error, setError] = useState('')

  const loadOverview = async () => {
    try {
      const [kpiRes, caseRes] = await Promise.all([
        fetch(`${API_BASE}/kpis`),
        fetch(`${API_BASE}/cases`),
      ])
      if (!kpiRes.ok || !caseRes.ok) throw new Error('API unreachable')
      const [kpiData, caseData] = await Promise.all([kpiRes.json(), caseRes.json()])
      setKpis(kpiData)
      setCases(caseData)
      setError('')
    } catch {
      setError('Cannot reach FastAPI at http://127.0.0.1:8000')
    }
  }

  const loadCase = async (ndrId) => {
    setSelectedId(ndrId)
    const res = await fetch(`${API_BASE}/cases/${ndrId}`)
    if (res.ok) {
      setDetail(await res.json())
    }
  }

  const toggleTakeover = async () => {
    if (!detail?.case) return
    const next = !detail.case.human_takeover
    const res = await fetch(`${API_BASE}/cases/${detail.case.ndr_id}/takeover`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ active: next }),
    })
    if (res.ok) {
      await Promise.all([loadCase(detail.case.ndr_id), loadOverview()])
    }
  }

  useEffect(() => {
    let ignore = false

    const fetchOverview = async () => {
      try {
        const [kpiRes, caseRes] = await Promise.all([
          fetch(`${API_BASE}/kpis`),
          fetch(`${API_BASE}/cases`),
        ])
        if (!kpiRes.ok || !caseRes.ok) throw new Error('API unreachable')
        const [kpiData, caseData] = await Promise.all([kpiRes.json(), caseRes.json()])
        if (!ignore) {
          setKpis(kpiData)
          setCases(caseData)
          setError('')
        }
      } catch {
        if (!ignore) {
          setError('Cannot reach FastAPI at http://127.0.0.1:8000')
        }
      }
    }

    fetchOverview()
    const timer = setInterval(fetchOverview, 5000)
    return () => {
      ignore = true
      clearInterval(timer)
    }
  }, [])

  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100 flex flex-col">
      <header className="border-b border-zinc-800 px-6 py-4 flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold tracking-tight">Dellivery NDR Rescue Console</h1>
          <p className="text-xs text-zinc-400">Gurugram Ops Desk · Live Pilot</p>
        </div>
        <button
          onClick={loadOverview}
          className="text-xs px-3 py-1.5 rounded-md border border-zinc-700 hover:bg-zinc-800 transition"
        >
          Refresh
        </button>
      </header>

      {error && (
        <div className="bg-rose-950/60 border-b border-rose-800 px-6 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      <section className="grid grid-cols-2 md:grid-cols-6 gap-3 px-6 py-4 border-b border-zinc-800">
        {[
          ['Total', kpis?.total_cases ?? 0],
          ['Rescued', kpis?.rescued ?? 0],
          ['Escalated', kpis?.escalated ?? 0],
          ['Opted Out', kpis?.opted_out ?? 0],
          ['RTO', kpis?.rto ?? 0],
          ['Rescue Rate', `${kpis?.rescue_rate_pct ?? 0}%`],
        ].map(([label, value]) => (
          <div key={label} className="rounded-lg border border-zinc-800 bg-zinc-900/70 p-3">
            <div className="text-xs text-zinc-400">{label}</div>
            <div className="text-xl font-semibold mt-1">{value}</div>
          </div>
        ))}
      </section>

      <main className="flex-1 grid grid-cols-1 md:grid-cols-3 min-h-0">
        <aside className="border-r border-zinc-800 overflow-y-auto">
          <div className="px-4 py-2.5 text-xs font-medium text-zinc-400 border-b border-zinc-800">
            ACTIVE CASES ({cases.length})
          </div>
          {cases.length === 0 ? (
            <div className="p-6 text-xs text-zinc-500">
              No NDR cases yet. Send a test POST to <code>/webhook/chat</code> to populate.
            </div>
          ) : (
            cases.map((c) => (
              <button
                key={c.ndr_id}
                onClick={() => loadCase(c.ndr_id)}
                className={`w-full text-left px-4 py-3 border-b border-zinc-800/80 hover:bg-zinc-900 transition ${
                  selectedId === c.ndr_id ? 'bg-zinc-900' : ''
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm font-medium">{c.ndr_id}</span>
                  <span
                    className={`text-[10px] px-2 py-0.5 rounded-full border ${
                      STATE_BADGE[c.state] || STATE_BADGE.INITIATED
                    }`}
                  >
                    {c.state}
                  </span>
                </div>
                <div className="text-xs text-zinc-400 mt-1 flex items-center justify-between">
                  <span>{c.reason_code}</span>
                  {c.human_takeover ? (
                    <span className="text-amber-300">HUMAN</span>
                  ) : (
                    <span>{c.language || 'auto'}</span>
                  )}
                </div>
              </button>
            ))
          )}
        </aside>

        <section className="md:col-span-2 flex flex-col">
          {!detail ? (
            <div className="flex-1 flex items-center justify-center text-sm text-zinc-500">
              Select a case to inspect messages and PII redaction.
            </div>
          ) : (
            <>
              <div className="px-6 py-3 border-b border-zinc-800 flex items-center justify-between gap-4">
                <div>
                  <h2 className="text-sm font-semibold">{detail.case.ndr_id}</h2>
                  <p className="text-xs text-zinc-400">
                    {detail.case.reason_code} · Attempt {detail.case.attempt_no}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => setShowSanitized((v) => !v)}
                    className="text-xs px-3 py-1.5 rounded-md border border-zinc-700 hover:bg-zinc-800 transition"
                  >
                    {showSanitized ? 'Show Re-hydrated' : 'Show PII-Redacted'}
                  </button>
                  <button
                    onClick={toggleTakeover}
                    className={`text-xs px-3 py-1.5 rounded-md font-medium transition ${
                      detail.case.human_takeover
                        ? 'bg-emerald-600 hover:bg-emerald-500 text-white'
                        : 'bg-amber-600 hover:bg-amber-500 text-white'
                    }`}
                  >
                    {detail.case.human_takeover ? 'Resume Bot' : 'Human Takeover'}
                  </button>
                </div>
              </div>

              <div className="flex-1 overflow-y-auto p-6 space-y-3">
                {detail.messages.map((m) => (
                  <div
                    key={m.id}
                    className={`max-w-xl rounded-lg px-4 py-2.5 text-sm border ${
                      m.sender === 'bot'
                        ? 'ml-auto bg-zinc-900 border-zinc-700 text-zinc-100'
                        : 'mr-auto bg-zinc-800/80 border-zinc-700 text-zinc-200'
                    }`}
                  >
                    <div className="text-[10px] uppercase tracking-wider text-zinc-400 mb-1">
                      {m.sender} · {showSanitized ? 'sanitized' : 'display'}
                    </div>
                    <div>{showSanitized ? m.sanitized_text : m.display_text}</div>
                  </div>
                ))}
              </div>
            </>
          )}
        </section>
      </main>
    </div>
  )
}
