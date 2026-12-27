import { useCallback, useEffect, useRef, useState } from 'react'

const API_BASE = ''

function Icon({ name, size = 18 }) {
  const paths = {
    inbox: <><path d="M4 4h16v16H4z"/><path d="M4 13h4l2 3h4l2-3h4"/></>,
    refresh: <><path d="M20 11a8 8 0 1 0-2.34 5.66"/><path d="M20 4v7h-7"/></>,
    search: <><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></>,
    shield: <><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10"/><path d="m9 12 2 2 4-4"/></>,
    user: <><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></>,
    phone: <path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6A19.79 19.79 0 0 1 2.12 4.18 2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.12.9.33 1.78.62 2.63a2 2 0 0 1-.45 2.11L8 9.73a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.85.29 1.73.5 2.63.62A2 2 0 0 1 22 16.92z"/>,
    pin: <><path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0z"/><circle cx="12" cy="10" r="2"/></>,
    package: <><path d="M16.5 9.4 7.55 4.24"/><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><path d="M3.29 7 12 12l8.71-5"/><path d="M12 22V12"/></>,
    dots: <><circle cx="5" cy="12" r="1" fill="currentColor"/><circle cx="12" cy="12" r="1" fill="currentColor"/><circle cx="19" cy="12" r="1" fill="currentColor"/></>,
    paperclip: <path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/>,
    send: <><path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/></>,
  }
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>
}

const stateClass = (state) => ({
  RESCUED: 'state-rescued',
  ESCALATED: 'state-escalated',
  OPTED_OUT: 'state-muted',
  RTO: 'state-rto',
  AWAITING_INPUT: 'state-awaiting',
  VALIDATING: 'state-awaiting',
  INITIATED: 'state-muted',
}[state] || 'state-muted')

function CustomerChat() {
  const [awb, setAwb] = useState('')
  const [conversationId, setConversationId] = useState('')
  const [messages, setMessages] = useState([])
  const [error, setError] = useState('')

  const refresh = useCallback(async (id = conversationId) => {
    if (!id) return
    const res = await fetch(`${API_BASE}/api/chat/${id}`)
    if (res.ok) setMessages((await res.json()).messages)
  }, [conversationId])

  useEffect(() => {
    if (!conversationId) return
    const timer = setInterval(() => refresh(conversationId), 4000)
    return () => clearInterval(timer)
  }, [conversationId, refresh])

  const submit = async (event) => {
    event.preventDefault()
    const value = awb.trim()
    if (!value) return
    setError('')
    try {
      if (!conversationId) {
        const res = await fetch(`${API_BASE}/api/chat/start`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ awb: value }),
        })
        if (!res.ok) throw new Error('Could not find that AWB')
        const data = await res.json()
        setConversationId(data.conversation_id)
        setMessages(data.messages)
      } else {
        await fetch(`${API_BASE}/api/chat/${conversationId}/messages`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: value }),
        })
        await refresh(conversationId)
      }
      setAwb('')
    } catch (requestError) {
      setError(requestError.message)
    }
  }

  return (
    <main className="customer-chat-shell">
      <section className="customer-chat-card">
        <header className="customer-chat-header">
          <div className="login-brand">D</div>
          <div><h1>Delivery support</h1><p>We will help with your failed delivery</p></div>
        </header>
        <div className="customer-chat-messages">
          {messages.length === 0 ? (
            <div className="customer-chat-intro"><h2>Start your delivery chat</h2><p>Enter the AWB number shown on your shipment.</p></div>
          ) : messages.map((message, index) => (
            <div key={`${message.sender}-${index}`} className={`customer-message ${message.sender === 'customer' ? 'customer' : 'assistant'}`}>
              {message.text}
            </div>
          ))}
        </div>
        {error && <div className="customer-chat-error">{error}</div>}
        <form className="customer-chat-composer" onSubmit={submit}>
          <input
            value={awb}
            onChange={(e) => setAwb(e.target.value)}
            placeholder={conversationId ? 'Type your reply' : 'Enter your AWB number'}
          />
          <button type="submit">{conversationId ? 'Send' : 'Continue'}</button>
        </form>
      </section>
    </main>
  )
}

export default function App() {
  const [authenticated, setAuthenticated] = useState(
    () => Boolean(sessionStorage.getItem('console_password')),
  )
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [loginError, setLoginError] = useState('')
  const [kpis, setKpis] = useState(null)
  const [cases, setCases] = useState([])
  const [selectedId, setSelectedId] = useState(null)
  const [detail, setDetail] = useState(null)
  const [showSanitized, setShowSanitized] = useState(false)
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('All')
  const [draft, setDraft] = useState('')
  const messagesRef = useRef(null)
  const draftRef = useRef(null)
  const hasSelectedCase = useRef(false)
  const [reasonFilter, setReasonFilter] = useState('All')
  const [languageFilter, setLanguageFilter] = useState('All')

  const consoleHeaders = () => ({
    'Content-Type': 'application/json',
    'X-Admin-Password': sessionStorage.getItem('console_password') || '',
  })

  const login = async (event) => {
    event.preventDefault()
    setLoginError('')
    try {
      const res = await fetch(`${API_BASE}/api/admin/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password }),
      })
      if (!res.ok) throw new Error('Invalid admin credentials')
      sessionStorage.setItem('console_password', password)
      setAuthenticated(true)
      setPassword('')
    } catch (error) {
      setLoginError(error.message)
    }
  }

  const logout = () => {
    sessionStorage.removeItem('console_password')
    setAuthenticated(false)
    setDetail(null)
    setCases([])
  }

  const loadOverview = async () => {
    try {
      const [kpiRes, caseRes] = await Promise.all([
        fetch(`${API_BASE}/kpis`, { headers: consoleHeaders() }),
        fetch(`${API_BASE}/cases`, { headers: consoleHeaders() }),
      ])
      if (kpiRes.status === 401 || caseRes.status === 401) {
        logout()
        return
      }
      if (!kpiRes.ok || !caseRes.ok) throw new Error('API unreachable')
      const [kpiData, caseData] = await Promise.all([kpiRes.json(), caseRes.json()])
      setKpis(kpiData)
      setCases(caseData)
      setError('')
    } catch {
      setError('Cannot reach FastAPI at http://127.0.0.1:8000')
    }
  }

  const loadCase = useCallback(async (ndrId) => {
    setSelectedId(ndrId)
    hasSelectedCase.current = true
    setDraft('')
    const res = await fetch(`${API_BASE}/cases/${ndrId}`, { headers: consoleHeaders() })
    if (res.ok) setDetail(await res.json())
  }, [])

  const toggleTakeover = async () => {
    if (!detail?.case) return
    const next = !detail.case.human_takeover
    setDetail((current) => current ? {
      ...current,
      case: { ...current.case, human_takeover: next },
    } : current)
    const res = await fetch(`${API_BASE}/cases/${detail.case.ndr_id}/takeover`, {
      method: 'POST',
      headers: consoleHeaders(),
      body: JSON.stringify({ active: next }),
    })
    if (res.ok) {
      await Promise.all([loadCase(detail.case.ndr_id), loadOverview()])
    } else {
      setDetail((current) => current ? {
        ...current,
        case: { ...current.case, human_takeover: !next },
      } : current)
      setError('Could not update human takeover')
    }
  }

  useEffect(() => {
    if (!authenticated) return
    let ignore = false
    const fetchOverview = async () => {
      try {
        const [kpiRes, caseRes] = await Promise.all([
          fetch(`${API_BASE}/kpis`, { headers: consoleHeaders() }),
          fetch(`${API_BASE}/cases`, { headers: consoleHeaders() }),
        ])
        if (kpiRes.status === 401 || caseRes.status === 401) {
          logout()
          return
        }
        if (!kpiRes.ok || !caseRes.ok) throw new Error('API unreachable')
        const [kpiData, caseData] = await Promise.all([kpiRes.json(), caseRes.json()])
        if (!ignore) {
          setKpis(kpiData)
          setCases(caseData)
          setError('')
          if (!hasSelectedCase.current && caseData.length) loadCase(caseData[0].ndr_id)
        }
      } catch {
        if (!ignore) setError('Cannot reach FastAPI at http://127.0.0.1:8000')
      }
    }
    fetchOverview()
    const timer = setInterval(fetchOverview, 5000)
    return () => { ignore = true; clearInterval(timer) }
  }, [authenticated, loadCase])

  useEffect(() => {
    if (messagesRef.current) {
      messagesRef.current.scrollTop = messagesRef.current.scrollHeight
    }
  }, [detail?.messages, detail?.case?.ndr_id])

  useEffect(() => {
    if (detail?.case?.human_takeover) {
      draftRef.current?.focus()
    }
  }, [detail?.case?.human_takeover])

  const filteredCases = cases.filter((c) => {
    const matchesQuery = `${c.ndr_id} ${c.reason_code} ${c.customer_name || ''}`.toLowerCase().includes(query.toLowerCase())
    const matchesFilter = filter === 'All'
      || (filter === 'Escalated' && c.state === 'ESCALATED')
      || (filter === 'Rescued' && c.state === 'RESCUED')
      || (filter === 'Human' && c.human_takeover)
    const matchesReason = reasonFilter === 'All' || c.reason_code === reasonFilter
    const matchesLanguage = languageFilter === 'All'
      || (c.language || 'auto').toLowerCase() === languageFilter.toLowerCase()
    return matchesQuery && matchesFilter && matchesReason && matchesLanguage
  })

  const sendDraft = async (event) => {
    event.preventDefault()
    if (!draft.trim()) return
    const message = draft.trim()
    const res = await fetch(`${API_BASE}/cases/${detail.case.ndr_id}/messages`, {
      method: 'POST',
      headers: consoleHeaders(),
      body: JSON.stringify({ message }),
    })
    if (res.ok) {
      setDraft('')
      await loadCase(detail.case.ndr_id)
    } else {
      setError('Could not send the agent reply')
    }
  }

  if (window.location.pathname === '/chat') {
    return <CustomerChat />
  }

  if (!authenticated) {
    return (
      <main className="login-shell">
        <form className="login-card" onSubmit={login}>
          <div className="login-brand">D</div>
          <p className="eyebrow">Gurugram Ops Desk</p>
          <h1>Sign in to console</h1>
          <label>Username<input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" /></label>
          <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" /></label>
          {loginError && <div className="login-error">{loginError}</div>}
          <button type="submit">Sign in</button>
        </form>
      </main>
    )
  }

  return (
    <div className="app-shell">
      <aside className="case-panel">
        <div className="case-panel-header">
          <div>
            <p className="eyebrow">Support inbox</p>
            <h1>Conversations</h1>
          </div>
          <div className="header-actions">
            <button className="icon-button" onClick={loadOverview} title="Refresh"><Icon name="refresh" /></button>
            <button className="logout-button" onClick={logout}>Logout</button>
          </div>
        </div>

        <label className="search-box">
          <Icon name="search" size={16} />
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search conversations" />
        </label>

        <div className="filter-row" aria-label="Conversation filters">
          {['All', 'Escalated', 'Rescued', 'Human'].map((name) => (
            <button key={name} className={filter === name ? 'active' : ''} onClick={() => setFilter(name)}>
              {name}
              {name === 'All' && <span>{cases.length}</span>}
            </button>
          ))}
        </div>
        <div className="advanced-filters">
          <select value={reasonFilter} onChange={(e) => setReasonFilter(e.target.value)} aria-label="Filter by reason">
            <option value="All">All reasons</option>
            {[...new Set(cases.map((c) => c.reason_code).filter(Boolean))].sort().map((reason) => (
              <option key={reason} value={reason}>{reason.replaceAll('_', ' ')}</option>
            ))}
          </select>
          <select value={languageFilter} onChange={(e) => setLanguageFilter(e.target.value)} aria-label="Filter by language">
            <option value="All">All languages</option>
            {[...new Set(cases.map((c) => c.language || 'auto').filter(Boolean))].sort().map((language) => (
              <option key={language} value={language}>{language}</option>
            ))}
          </select>
        </div>

        {error && <div className="error-banner">{error}</div>}

        <div className="case-list">
          {filteredCases.length === 0 ? (
            <div className="empty-list">No conversations match this view.</div>
          ) : filteredCases.map((c) => (
            <button
              key={c.ndr_id}
              className={`case-item ${selectedId === c.ndr_id ? 'selected' : ''}`}
              onClick={() => loadCase(c.ndr_id)}
            >
              <div className="case-avatar">{(c.customer_name || c.ndr_id).charAt(0).toUpperCase()}</div>
              <div className="case-copy">
                <div className="case-line">
                  <strong>{c.customer_name || c.ndr_id}</strong>
                  <span className={`state-dot ${stateClass(c.state)}`} />
                </div>
                <div className="case-subline">
                  <span>{c.reason_code?.replaceAll('_', ' ').toLowerCase()}</span>
                  {c.human_takeover && <b>Human</b>}
                </div>
                <div className="case-id">{c.ndr_id}</div>
              </div>
            </button>
          ))}
        </div>
      </aside>

      <main className="chat-panel">
        <section className="dashboard-strip" aria-label="Delivery overview">
          <div><span>Total cases</span><strong>{kpis?.total_cases ?? 0}</strong></div>
          <div><span>Rescued</span><strong>{kpis?.rescued ?? 0}</strong></div>
          <div><span>Escalated</span><strong>{kpis?.escalated ?? 0}</strong></div>
          <div><span>Rescue rate</span><strong>{kpis?.rescue_rate_pct ?? 0}%</strong></div>
          <div><span>Avg. resolve</span><strong>{kpis?.avg_resolve_minutes ?? 0}m</strong></div>
        </section>
        {!detail ? (
          <div className="chat-empty">
            <div className="empty-icon"><Icon name="inbox" size={24} /></div>
            <h2>Select a conversation</h2>
            <p>Choose a case from the inbox to view the delivery chat.</p>
          </div>
        ) : (
          <>
            <header className="chat-header">
              <div className="chat-contact">
                <div className="case-avatar large">{(detail.case.customer_name || 'C').charAt(0).toUpperCase()}</div>
                <div>
                  <h2>{detail.case.customer_name || detail.case.ndr_id}</h2>
                  <p><span className={`state-dot ${stateClass(detail.case.state)}`} /> {detail.case.state?.replaceAll('_', ' ')}</p>
                </div>
              </div>
              <div className="chat-actions">
                <button className="privacy-button" onClick={() => setShowSanitized((v) => !v)}>
                  <Icon name="shield" size={16} />
                  {showSanitized ? 'Original view' : 'PII redacted'}
                </button>
                <button
                  className={`takeover-button ${detail.case.human_takeover ? 'resume' : ''}`}
                  onClick={toggleTakeover}
                >
                  {detail.case.human_takeover ? 'Resume bot' : 'Human takeover'}
                </button>
              </div>
            </header>

            <div className="messages" ref={messagesRef}>
              <div className="date-divider"><span>Current conversation</span></div>
              {detail.messages.map((m) => (
                <div key={m.id} className={`message-row ${m.sender !== 'customer' ? 'outgoing' : 'incoming'}`}>
                  {m.sender === 'customer' && <div className="message-avatar">{(detail.case.customer_name || 'C').charAt(0).toUpperCase()}</div>}
                  <div className="message-wrap">
                    <div className="message-bubble">
                      {showSanitized ? m.sanitized_text : m.display_text}
                    </div>
                    <div className="message-meta">
                      {{ bot: 'Dellivery assistant', agent: 'Support agent' }[m.sender] || 'Customer'}
                      {showSanitized && <span> · redacted</span>}
                    </div>
                  </div>
                </div>
              ))}
            </div>

            <form className="composer" onSubmit={sendDraft}>
              <input
                ref={draftRef}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                placeholder={detail.case.human_takeover ? 'Write a reply...' : 'Enable human takeover to reply'}
                disabled={!detail.case.human_takeover}
              />
              <button type="submit" className="send-button" title="Send reply" disabled={!detail.case.human_takeover || !draft.trim()}>
                <Icon name="send" size={17} />
              </button>
            </form>
          </>
        )}
      </main>

      {detail && (
        <aside className="context-panel">
          <div className="context-header">
            <h3>Case details</h3>
          </div>
          <div className="customer-card">
            <div className="case-avatar profile">{(detail.case.customer_name || 'C').charAt(0).toUpperCase()}</div>
            <h3>{detail.case.customer_name || 'Customer'}</h3>
            <p>{detail.case.customer_phone || 'Phone not available'}</p>
          </div>

          <div className="context-section">
            <h4>Delivery</h4>
            <div className="detail-row"><Icon name="package" size={16} /><div><span>Shipment</span><strong>{detail.case.awb || detail.case.ndr_id}</strong></div></div>
            <div className="detail-row"><Icon name="phone" size={16} /><div><span>Attempts</span><strong>{detail.case.attempt_no || 1}</strong></div></div>
            <div className="detail-row"><Icon name="pin" size={16} /><div><span>Address</span><strong>{detail.case.address_line1 || 'Not provided'}</strong></div></div>
          </div>

          <div className="context-section">
            <h4>Conversation</h4>
            <div className="info-grid">
              <div><span>Language</span><strong>{detail.case.language || 'Auto'}</strong></div>
              <div><span>Status</span><strong className={stateClass(detail.case.state)}>{detail.case.state?.replaceAll('_', ' ')}</strong></div>
              <div><span>Reason</span><strong>{detail.case.reason_code?.replaceAll('_', ' ')}</strong></div>
            </div>

            <div className="context-section timeline-section">
              <h4>Shipment timeline</h4>
              {detail.messages.map((message) => (
                <div className="timeline-row" key={message.id}>
                  <span className={`timeline-dot ${message.sender}`} />
                  <div>
                    <strong>{message.sender === 'agent' ? 'Support agent' : message.sender === 'bot' ? 'Dellivery assistant' : 'Customer'}</strong>
                    <p>{message.display_text}</p>
                    {message.created_at && <time>{message.created_at}</time>}
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="kpi-strip">
            <div><span>Rescue rate</span><strong>{kpis?.rescue_rate_pct ?? 0}%</strong></div>
            <div><span>Escalated</span><strong>{kpis?.escalated ?? 0}</strong></div>
          </div>
        </aside>
      )}
    </div>
  )
}
