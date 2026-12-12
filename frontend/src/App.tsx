import { useState, useEffect, useRef, useCallback, lazy, Suspense } from 'react'
import type { Session } from '@supabase/supabase-js'
import './index.css'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Trash2, Menu, X, AlertCircle, Users, FileText } from 'lucide-react'
import { BrainIcon, DashboardIcon, TimelineIcon, UploadIcon, ShieldIcon, LogoutIcon, MoonIcon, SunIcon } from './components/Icons'
import AuthScreen from './components/AuthScreen'
import { supabase } from './supabase'
import { apiFetch } from './lib/api'
import ChatScopeBar from './components/ChatScopeBar'

// Charts and the force graph are large; load each tab's code only when it is opened.
const Dashboard = lazy(() => import('./components/Dashboard'))
const MemoryTimeline = lazy(() => import('./components/MemoryTimeline'))
const BatchImport = lazy(() => import('./components/BatchImport'))
const PeoplePage = lazy(() => import('./components/PeoplePage'))
const ReportsPage = lazy(() => import('./components/ReportsPage'))
import SourceViewer from './components/SourceViewer'
import type { ChatScope, ChatSource, RetrievalInfo } from './lib/chatTypes'
import { EMPTY_SCOPE, browserTimezone, isScopeActive, linkCitations } from './lib/chatTypes'

interface SummarizedEvent {
  summary: string;
  topic: string;
  keywords: string[];
  emotion_score: number;
  importance_weight: number;
  diary_date: string;
  diary_time: string;
  timezone?: string;
  exact_quote?: string;
  quote_verified?: boolean;
}

interface ChatResponse {
  reply?: string;
  sources?: ChatSource[];
  suggested_questions?: string[];
  retrieval?: RetrievalInfo;
}

interface SummarizeResponse {
  events?: SummarizedEvent[];
  context_update?: string | null;
}

const STARTER_PROMPTS = [
  '這個月發生了哪些重要的事？',
  '幫我整理最近一次情緒低落前後發生的事',
  '上個月我和誰互動最多？',
];

const CHAT_STORAGE_KEY = 'memoryai.chat.v1';

function loadStoredMessages(): ChatMessage[] {
  try {
    const raw = sessionStorage.getItem(CHAT_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

type ResponseMode = 'companion' | 'analysis' | 'strategy' | 'memory';
type ChatFeedbackType = 'liked' | 'too_neutral' | 'too_speculative' | 'wrong_memory';

interface ChatFeedbackOption {
  value: ChatFeedbackType;
  label: string;
}

const RESPONSE_MODE_OPTIONS: { value: ResponseMode; label: string }[] = [
  { value: 'companion', label: '陪我吐槽' },
  { value: 'analysis', label: '冷靜分析' },
  { value: 'strategy', label: '幫我想下一步' },
  { value: 'memory', label: '查記憶' },
];

const CHAT_FEEDBACK_OPTIONS: ChatFeedbackOption[] = [
  { value: 'liked', label: '這種語氣' },
  { value: 'too_neutral', label: '太中立' },
  { value: 'too_speculative', label: '太腦補' },
  { value: 'wrong_memory', label: '記錯了' },
];

interface ChatMessage {
  role: 'user' | 'ai' | 'error';
  content: string;
  sources?: ChatSource[];
  feedback?: ChatFeedbackType;
  suggestions?: string[];
  retrieval?: RetrievalInfo;
}

const API_BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000';

function App() {
  const [activeTab, setActiveTab] = useState<'chat' | 'dashboard' | 'timeline' | 'people' | 'reports' | 'import'>('dashboard')
  const [healthStatus, setHealthStatus] = useState<string>('Checking backend...')
  const [messages, setMessages] = useState<ChatMessage[]>(loadStoredMessages)
  const [chatScope, setChatScope] = useState<ChatScope>(EMPTY_SCOPE)
  const [openSource, setOpenSource] = useState<ChatSource | null>(null)
  const [pendingContextUpdate, setPendingContextUpdate] = useState<string | null>(null)
  const [responseMode, setResponseMode] = useState<ResponseMode>('analysis')
  const [input, setInput] = useState('')
  const [isLoading, setIsLoading] = useState(false)
  const [isSummarizing, setIsSummarizing] = useState(false)
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false)
  const [showPrivacyModal, setShowPrivacyModal] = useState(false)
  const [summarizedEvents, setSummarizedEvents] = useState<SummarizedEvent[] | null>(null)
  const [session, setSession] = useState<Session | null>(null)
  const [isAuthLoading, setIsAuthLoading] = useState(true)
  const [isDark, setIsDark] = useState(() => {
    const stored = localStorage.getItem('theme');
    return stored ? stored === 'dark' : true; // 預設深色
  })
  const messagesEndRef = useRef<HTMLDivElement>(null)

  // 套用主題至 HTML root
  useEffect(() => {
    const root = document.documentElement;
    if (isDark) {
      root.classList.remove('light');
      root.classList.add('dark');
    } else {
      root.classList.remove('dark');
      root.classList.add('light');
    }
    localStorage.setItem('theme', isDark ? 'dark' : 'light');
  }, [isDark])

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" })
  }

  useEffect(() => {
    if (activeTab === 'chat') {
      scrollToBottom()
    }
  }, [messages, isLoading, activeTab])

  useEffect(() => {
    fetch(`${API_BASE}/api/health`)
      .then(res => res.json())
      .then(data => setHealthStatus(data.message))
      .catch(() => setHealthStatus('Backend is offline'))

    supabase.auth.getSession().then(({ data: { session } }) => {
      setSession(session)
      setIsAuthLoading(false)
    })

    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((_event, session) => {
      setSession(session)
    })

    return () => subscription.unsubscribe()
  }, [])

  useEffect(() => {
    try {
      sessionStorage.setItem(CHAT_STORAGE_KEY, JSON.stringify(messages.slice(-60)))
    } catch {
      /* storage full or disabled: chat still works in memory */
    }
  }, [messages])

  const authHeaders = useCallback((): Record<string, string> => (
    session ? { 'Authorization': `Bearer ${session.access_token}` } : {}
  ), [session])

  const sendMessage = async (text: string) => {
    const content = text.trim()
    if (!content || isLoading) return;

    const userMsg: ChatMessage = { role: 'user', content }
    // Only role/content go back to the server; sources and UI flags stay local.
    const history = messages
      .filter(m => m.role !== 'error')
      .map(m => ({ role: m.role, content: m.content }))

    setMessages(prev => [...prev, userMsg])
    setInput('')
    setIsLoading(true)

    try {
      const data = await apiFetch<ChatResponse>(`${API_BASE}/api/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify({
          message: content,
          history,
          response_mode: responseMode,
          timezone: browserTimezone(),
          scope: isScopeActive(chatScope) ? chatScope : undefined,
        })
      })
      setMessages(prev => [...prev, {
        role: 'ai',
        content: data.reply || '無法取得回應',
        sources: Array.isArray(data.sources) ? data.sources : undefined,
        suggestions: Array.isArray(data.suggested_questions) ? data.suggested_questions : undefined,
        retrieval: data.retrieval,
      }])
    } catch {
      setMessages(prev => [...prev, { role: 'error', content: '無法取得回應，請稍後再試。' }])
    } finally {
      setIsLoading(false)
    }
  }

  const handleSend = () => sendMessage(input)

  const clearChat = () => {
    if (messages.length > 0 && !window.confirm('要清除目前的對話嗎？（已歸檔的記憶不受影響）')) return;
    setMessages([])
  }

  const handleFeedback = async (messageIndex: number, feedbackType: ChatFeedbackType) => {
    setMessages(previous => previous.map((message, index) => (
      index === messageIndex ? { ...message, feedback: feedbackType } : message
    )));

    try {
      await apiFetch<{ success: true }>(`${API_BASE}/api/chat/feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify({
          feedback_type: feedbackType,
          response_mode: responseMode
        })
      });
    } catch {
      setMessages(previous => previous.map((message, index) => (
        index === messageIndex && message.feedback === feedbackType
          ? { ...message, feedback: undefined }
          : message
      )));
      alert('回饋尚未儲存：請先執行資料庫 migration，或確認網路連線。');
    }
  };

  const handleSummarize = async () => {
    if (messages.length === 0) return;
    setIsSummarizing(true);

    try {
      const data = await apiFetch<SummarizeResponse>(`${API_BASE}/api/chat/summarize`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify({
          history: messages.filter(m => m.role !== 'error').map(m => ({ role: m.role, content: m.content })),
          timezone: browserTimezone(),
        })
      });
      if (data.events && data.events.length > 0) {
        setSummarizedEvents(data.events);
        setPendingContextUpdate(data.context_update || null);
      } else {
        alert('摘要失敗：AI 沒有產生可歸檔的事件。');
      }
    } catch {
      alert('摘要失敗，請稍後再試。');
    } finally {
      setIsSummarizing(false);
    }
  };

  const handleArchive = async () => {
    if (!summarizedEvents) return;

    // 只提取 user 的訊息作為原始日記紀錄
    const fullChatText = messages
      .filter(m => m.role === 'user')
      .map(m => m.content)
      .join('\n\n');

    const failedEventIndexes: number[] = [];
    let successCount = 0;

    for (const [index, event] of summarizedEvents.entries()) {
      try {
        await apiFetch<{ success: true }>(`${API_BASE}/api/memories`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...authHeaders() },
          body: JSON.stringify({
            diary_date: event.diary_date,
            diary_time: event.diary_time || null,
            topic: event.topic,
            summary: event.summary,
            emotion_score: event.emotion_score,
            importance_weight: event.importance_weight,
            keywords: event.keywords,
            content: event.exact_quote || fullChatText,
            timezone: event.timezone || null
          })
        });
        successCount += 1;
      } catch {
        failedEventIndexes.push(index);
      }
    }

    if (failedEventIndexes.length > 0) {
      const failedEvents = summarizedEvents.filter((_, index) => failedEventIndexes.includes(index));
      setSummarizedEvents(failedEvents);
      alert(`部分歸檔完成：成功 ${successCount} 個事件，失敗 ${failedEventIndexes.length} 個事件。失敗事件已保留在預覽中，修正後可再次儲存。`);
      return;
    }

    // 「前情提要」只在使用者確認並成功歸檔後才更新。
    if (pendingContextUpdate) {
      try {
        await apiFetch<{ success: true }>(`${API_BASE}/api/context/apply`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', ...authHeaders() },
          body: JSON.stringify({ context_update: pendingContextUpdate })
        });
      } catch {
        alert('記憶已歸檔，但前情提要更新失敗；下次歸檔時會再整合。');
      }
    }

    alert('✅ 對話已成功歸檔至大腦中！');
    setSummarizedEvents(null);
    setPendingContextUpdate(null);
    setMessages([]);
  };

  const updateEvent = (index: number, patch: Partial<SummarizedEvent>) => {
    setSummarizedEvents(previous => previous
      ? previous.map((event, i) => (i === index ? { ...event, ...patch } : event))
      : previous);
  };

  const handleLogout = async () => {
    await supabase.auth.signOut();
  };

  if (isAuthLoading) {
    return (
      <div className="flex items-center justify-center h-screen" style={{ backgroundColor: 'var(--color-m-base)', color: 'var(--color-m-muted)' }}>
        Loading...
      </div>
    );
  }

  if (!session) {
    return <AuthScreen isDark={isDark} onToggleTheme={() => setIsDark(d => !d)} />;
  }

  // 共用 inline style tokens
  const s = {
    base: { backgroundColor: 'var(--color-m-base)', color: 'var(--color-m-text)' },
    panel: { backgroundColor: 'var(--color-m-panel)' },
    header: { backgroundColor: 'var(--color-m-header)', borderBottom: '1px solid var(--color-m-border)' },
    border: { borderColor: 'var(--color-m-border)' },
    muted: { color: 'var(--color-m-muted)' },
    accent1: { color: 'var(--color-m-accent1)' },
    panelAlt: { backgroundColor: 'var(--color-m-panel-alt)' },
    userBubble: { backgroundColor: 'var(--color-m-user-bubble)', color: 'var(--color-m-text)' },
    aiBubble: { backgroundColor: 'var(--color-m-ai-bubble)', color: 'var(--color-m-text)', borderLeft: '3px solid var(--color-m-accent2)' },
    input: { backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-text)' },
    btnPrimary: { background: 'linear-gradient(135deg, var(--color-m-accent1), var(--color-m-accent2))', color: isDark ? '#1e2228' : '#fff' },
    navActive: { backgroundColor: 'var(--color-m-panel-alt)', color: 'var(--color-m-accent1)' },
    navInactive: { color: 'var(--color-m-muted)' },
  }

  const navBtnClass = () =>
    `flex items-center gap-2 px-4 py-2 rounded-md text-sm font-medium transition-all`;

  return (
    <div
      className="fixed inset-0 flex flex-col min-h-0 overflow-hidden font-sans"
      style={{ ...s.base, position: 'fixed', inset: 0, width: '100vw', height: '100dvh', overflow: 'hidden' }}
    >
      {/* ===== Header ===== */}
      <header className="p-3 flex justify-between items-center shadow-sm z-40 shrink-0" style={s.header}>
        <div className="flex items-center gap-4 lg:gap-6">
          <div className="flex items-center gap-3">
            {/* Mobile Hamburger */}
            <button
              onClick={() => setIsMobileMenuOpen(!isMobileMenuOpen)}
              className="lg:hidden p-2 -ml-1 rounded-md transition-colors"
              style={{ color: 'var(--color-m-muted)' }}
            >
              {isMobileMenuOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
            </button>
            <h1 className="text-xl font-bold">
              <span className="text-morandi-gradient">MemoryAI</span>
              <span className="text-sm font-normal ml-2 hidden sm:inline" style={s.muted}>心靈伴侶</span>
            </h1>
          </div>

          {/* Desktop Nav */}
          <nav className="hidden lg:flex items-center p-1 rounded-lg gap-1" style={{ backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)' }}>
            <button onClick={() => setActiveTab('dashboard')} className={navBtnClass()} style={activeTab === 'dashboard' ? s.navActive : s.navInactive}>
              <DashboardIcon size={16} /> 大腦儀表板
            </button>
            <button onClick={() => setActiveTab('timeline')} className={navBtnClass()} style={activeTab === 'timeline' ? s.navActive : s.navInactive}>
              <TimelineIcon size={16} /> 記憶時光機
            </button>
            <button onClick={() => setActiveTab('people')} className={navBtnClass()} style={activeTab === 'people' ? s.navActive : s.navInactive}>
              <Users size={16} /> 人物
            </button>
            <button onClick={() => setActiveTab('reports')} className={navBtnClass()} style={activeTab === 'reports' ? s.navActive : s.navInactive}>
              <FileText size={16} /> 報告
            </button>
            <button onClick={() => setActiveTab('import')} className={navBtnClass()} style={activeTab === 'import' ? s.navActive : s.navInactive}>
              <UploadIcon size={16} /> 批次匯入
            </button>
          </nav>

          <div className="hidden lg:flex items-center gap-2">
            <button
              onClick={() => setShowPrivacyModal(true)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium transition-all"
              style={{ color: 'var(--color-m-accent2)', border: '1px solid var(--color-m-border)' }}
            >
              <ShieldIcon size={14} /> 隱私防護中
            </button>
            {/* Theme Toggle */}
            <button
              onClick={() => setIsDark(d => !d)}
              className="p-2 rounded-md transition-all"
              style={{ color: 'var(--color-m-muted)', backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)' }}
              title={isDark ? '切換亮色模式' : '切換深色模式'}
            >
              {isDark ? <SunIcon size={16} /> : <MoonIcon size={16} />}
            </button>
            <button
              onClick={handleLogout}
              className="p-2 rounded-md transition-all"
              style={{ color: 'var(--color-m-muted)' }}
              title="登出"
            >
              <LogoutIcon size={18} />
            </button>
          </div>
        </div>

        {/* Right: Archive + Status */}
        <div className="flex items-center gap-3">
          <button
            onClick={handleSummarize}
            disabled={isSummarizing || messages.length === 0}
            className="text-sm px-4 py-2 rounded-lg border transition-all flex items-center gap-2 disabled:opacity-40 disabled:cursor-not-allowed"
            style={{ ...s.input, color: 'var(--color-m-accent2)' }}
          >
            {isSummarizing ? (
              <><div className="w-4 h-4 border-2 rounded-full animate-spin" style={{ borderColor: 'var(--color-m-border)', borderTopColor: 'var(--color-m-accent2)' }}></div> 歸檔中...</>
            ) : (
              <><span>📦</span> 歸檔對話</>
            )}
          </button>
          <span className={`text-xs px-2 py-1 rounded-full hidden sm:block`} style={{
            backgroundColor: healthStatus.includes('running') ? 'rgba(122,148,144,0.15)' : 'rgba(200,100,100,0.15)',
            color: healthStatus.includes('running') ? 'var(--color-m-accent2)' : '#c08080'
          }}>
            {healthStatus.includes('running') ? '連線正常' : '已斷線'}
          </span>
        </div>
      </header>

      {/* ===== Mobile Menu ===== */}
      {isMobileMenuOpen && (
        <div className="lg:hidden absolute top-[57px] left-0 right-0 z-50 p-4 flex flex-col gap-1 shadow-2xl" style={{ ...s.header, top: '57px' }}>
          {([
            { tab: 'chat', label: '記憶對話', Icon: BrainIcon },
            { tab: 'dashboard', label: '大腦儀表板', Icon: DashboardIcon },
            { tab: 'timeline', label: '記憶時光機', Icon: TimelineIcon },
            { tab: 'people', label: '人物管理', Icon: Users },
            { tab: 'reports', label: '一鍵報告', Icon: FileText },
            { tab: 'import', label: '批次匯入', Icon: UploadIcon },
          ] as const).map(({ tab, label, Icon }) => (
            <button
              key={tab}
              onClick={() => { setActiveTab(tab); setIsMobileMenuOpen(false); }}
              className="flex items-center gap-3 px-4 py-3 rounded-xl text-base font-medium transition-all text-left"
              style={activeTab === tab ? s.navActive : s.navInactive}
            >
              <Icon size={20} /> {label}
            </button>
          ))}
          <div className="h-px my-1" style={{ backgroundColor: 'var(--color-m-border)' }}></div>
          <button
            onClick={() => { setShowPrivacyModal(true); setIsMobileMenuOpen(false); }}
            className="flex items-center gap-3 px-4 py-3 rounded-xl text-base font-medium transition-all text-left"
            style={{ color: 'var(--color-m-accent2)' }}
          >
            <ShieldIcon size={20} /> 隱私與安全防護聲明
          </button>
          <button
            onClick={() => { setIsDark(d => !d); setIsMobileMenuOpen(false); }}
            className="flex items-center gap-3 px-4 py-3 rounded-xl text-base font-medium transition-all text-left"
            style={s.navInactive}
          >
            {isDark ? <SunIcon size={20} /> : <MoonIcon size={20} />}
            {isDark ? '切換至亮色模式' : '切換至深色模式'}
          </button>
          <button
            onClick={() => { handleLogout(); setIsMobileMenuOpen(false); }}
            className="flex items-center gap-3 px-4 py-3 rounded-xl text-base font-medium transition-all text-left"
            style={{ color: '#c08080' }}
          >
            <LogoutIcon size={20} /> 登出
          </button>
        </div>
      )}

      {/* ===== Main Content ===== */}
      <div className="flex-1 flex min-h-0 overflow-hidden flex-col lg:flex-row">
        {activeTab === 'import' ? (
          <div className="flex-1 min-h-0 overflow-y-auto w-full h-full">
            <Suspense fallback={<div className="p-6 text-sm" style={{ color: 'var(--color-m-muted)' }}>載入中...</div>}>
              <BatchImport />
            </Suspense>
          </div>
        ) : (
          <>
            {/* Left Panel: Dashboard / Timeline */}
            <div
              className={`flex-col min-h-0 border-r ${['dashboard', 'timeline', 'people', 'reports'].includes(activeTab) ? 'flex' : 'hidden lg:flex'} lg:w-[60%] h-full overflow-hidden`}
              style={{ borderColor: 'var(--color-m-border)', backgroundColor: 'var(--color-m-base)' }}
            >
              <Suspense fallback={<div className="p-6 text-sm" style={{ color: 'var(--color-m-muted)' }}>載入中...</div>}>
                {activeTab === 'timeline' ? <MemoryTimeline token={session?.access_token || null} />
                  : activeTab === 'people' ? <PeoplePage />
                  : activeTab === 'reports' ? <ReportsPage />
                  : <Dashboard token={session?.access_token || null} />}
              </Suspense>
            </div>

            {/* Right Panel: Chat */}
            <div className={`flex-col flex-1 min-h-0 ${activeTab === 'chat' ? 'flex' : 'hidden lg:flex'} h-full`} style={s.base}>
              <main className="flex-1 min-h-0 overflow-y-auto p-5 flex flex-col gap-5 custom-scrollbar">
                {messages.length === 0 && (
                  <div className="flex flex-col items-center justify-center h-full space-y-4" style={s.muted}>
                    <div className="w-16 h-16 rounded-full flex items-center justify-center animate-pulse" style={s.panel}>
                      <BrainIcon size={32} />
                    </div>
                    <p>準備好分享你的心情了嗎？</p>
                    <div className="flex flex-wrap justify-center gap-2 max-w-md text-xs">
                      {STARTER_PROMPTS.map(prompt => (
                        <button key={prompt} onClick={() => sendMessage(prompt)}
                          className="px-3 py-1.5 rounded-full hover:opacity-80 transition-opacity"
                          style={{ backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-text)' }}>
                          {prompt}
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {messages.map((msg, i) => (
                  <div key={i} className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                    <div className="max-w-[85%] lg:max-w-[75%]">
                      <div
                        className={`p-4 rounded-2xl leading-relaxed shadow-sm ${
                          msg.role === 'user' ? 'rounded-br-sm' :
                          msg.role === 'error' ? 'rounded-bl-sm' :
                          'rounded-bl-sm pl-5'
                        }`}
                        style={
                          msg.role === 'user' ? s.userBubble :
                          msg.role === 'error' ? { backgroundColor: 'rgba(180,80,80,0.15)', color: '#c09090', border: '1px solid rgba(180,80,80,0.3)' } :
                          s.aiBubble
                        }
                      >
                        {msg.role === 'ai' ? (
                          <div className="prose max-w-none prose-p:leading-relaxed prose-headings:text-[var(--color-m-text)] prose-strong:text-[var(--color-m-text)] prose-li:marker:text-[var(--color-m-muted)]" style={{ color: 'var(--color-m-text)' }}>
                            <ReactMarkdown
                              remarkPlugins={[remarkGfm]}
                              components={{
                                a: ({ href, children }) => {
                                  const citation = href?.startsWith('#cite-') ? href.slice(6) : null;
                                  const source = citation ? msg.sources?.find(item => item.citation === citation) : undefined;
                                  if (source) {
                                    return (
                                      <button type="button" onClick={() => setOpenSource(source)}
                                        title={`${source.date || ''} ${source.topic}`}
                                        className="mx-0.5 px-1.5 rounded text-[0.75em] font-semibold align-super no-underline hover:opacity-80"
                                        style={{ backgroundColor: 'var(--color-m-panel-alt)', color: 'var(--color-m-accent1)', border: '1px solid var(--color-m-border)' }}>
                                        {citation}
                                      </button>
                                    );
                                  }
                                  return <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>;
                                },
                              }}
                            >{linkCitations(msg.content)}</ReactMarkdown>
                          </div>
                        ) : (
                          msg.content
                        )}
                      </div>

                      {msg.role === 'ai' && msg.sources && msg.sources.length > 0 && (
                        <details
                          className="mt-2 rounded-xl px-3 py-2 text-xs"
                          style={{ backgroundColor: 'var(--color-m-panel-alt)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-muted)' }}
                        >
                          <summary className="cursor-pointer select-none font-medium" style={{ color: 'var(--color-m-accent2)' }}>
                            參考了 {msg.sources.length} 段記憶證據
                          </summary>
                          <ol className="mt-3 space-y-2.5">
                            {msg.sources.map(source => (
                              <li
                                key={`${source.citation}-${source.memory_id}`}
                                className="rounded-lg p-2.5 cursor-pointer hover:opacity-90"
                                style={{ backgroundColor: 'var(--color-m-panel)', borderLeft: '3px solid var(--color-m-accent1)' }}
                                onClick={() => setOpenSource(source)}
                                title="點擊查看完整原文"
                              >
                                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 font-medium">
                                  <span style={{ color: 'var(--color-m-accent1)' }}>[{source.citation}]</span>
                                  <span>{source.date || '日期未記錄'}{source.diary_time ? ` ${source.diary_time}` : ''}</span>
                                  <span style={{ color: 'var(--color-m-accent2)' }}>{source.topic}</span>
                                </div>
                                <p className="mt-1 leading-relaxed" style={{ color: 'var(--color-m-text)' }}>
                                  {source.excerpt || source.summary || '（此記憶沒有可顯示的文字片段）'}
                                </p>
                              </li>
                            ))}
                          </ol>
                        </details>
                      )}
                      {msg.role === 'ai' && msg.retrieval?.scope?.label && (
                        <p className="mt-1.5 text-[11px]" style={{ color: 'var(--color-m-muted)' }}>
                          範圍：{msg.retrieval.scope.label}
                          {msg.retrieval.scope.in_scope_count != null ? `（共 ${msg.retrieval.scope.in_scope_count} 則記憶）` : ''}
                          {msg.retrieval.scope.truncated ? '，事件太多，只提供了較重要的部分' : ''}
                        </p>
                      )}
                      {msg.role === 'ai' && i === messages.length - 1 && msg.suggestions && msg.suggestions.length > 0 && !isLoading && (
                        <div className="mt-2 flex flex-wrap gap-1.5 text-xs">
                          {msg.suggestions.map(question => (
                            <button key={question} onClick={() => sendMessage(question)}
                              className="px-2.5 py-1 rounded-full text-left hover:opacity-80"
                              style={{ backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-accent2)', color: 'var(--color-m-text)' }}>
                              {question}
                            </button>
                          ))}
                        </div>
                      )}
                      {msg.role === 'ai' && (
                        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px]" style={{ color: 'var(--color-m-muted)' }}>
                          {msg.feedback ? (
                            <span className="px-2 py-1 rounded-md" style={{ backgroundColor: 'var(--color-m-panel-alt)', color: 'var(--color-m-accent2)' }}>
                              已記錄：{CHAT_FEEDBACK_OPTIONS.find(option => option.value === msg.feedback)?.label}
                            </span>
                          ) : (
                            <>
                              <span className="mr-1">這則回覆：</span>
                              {CHAT_FEEDBACK_OPTIONS.map(option => (
                                <button
                                  key={option.value}
                                  onClick={() => handleFeedback(i, option.value)}
                                  className="px-2 py-1 rounded-md transition-colors hover:opacity-80"
                                  style={{ backgroundColor: 'var(--color-m-panel-alt)', border: '1px solid var(--color-m-border)' }}
                                >
                                  {option.label}
                                </button>
                              ))}
                            </>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                ))}

                {isLoading && (
                  <div className="flex justify-start">
                    <div className="p-4 rounded-2xl rounded-bl-sm flex items-center gap-2 pl-5" style={s.aiBubble}>
                      {[0, 150, 300].map(delay => (
                        <div key={delay} className="w-2 h-2 rounded-full animate-bounce" style={{ backgroundColor: 'var(--color-m-accent1)', animationDelay: `${delay}ms` }}></div>
                      ))}
                      <span className="ml-2 text-sm" style={s.muted}>大腦檢索中...</span>
                    </div>
                  </div>
                )}
                <div ref={messagesEndRef} />
              </main>

              <footer className="p-4 shrink-0" style={{ borderTop: '1px solid var(--color-m-border)', backgroundColor: 'var(--color-m-header)' }}>
                <ChatScopeBar
                  apiBase={API_BASE}
                  token={session?.access_token || null}
                  scope={chatScope}
                  disabled={isLoading}
                  onChange={setChatScope}
                />
                <div className="flex flex-wrap items-center gap-1.5 mb-2 text-xs" style={{ color: 'var(--color-m-muted)' }}>
                  <span className="mr-1">這次想要：</span>
                  {RESPONSE_MODE_OPTIONS.map(option => (
                    <button
                      key={option.value}
                      onClick={() => setResponseMode(option.value)}
                      disabled={isLoading}
                      className="px-2.5 py-1 rounded-md transition-all disabled:opacity-50"
                      style={responseMode === option.value
                        ? { backgroundColor: 'var(--color-m-accent1)', color: '#fff' }
                        : { backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-muted)' }
                      }
                    >
                      {option.label}
                    </button>
                  ))}
                  {messages.length > 0 && (
                    <button onClick={clearChat} disabled={isLoading} className="ml-auto px-2.5 py-1 rounded-md disabled:opacity-50"
                      style={{ backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-muted)' }}>
                      清除對話
                    </button>
                  )}
                </div>
                <div className="flex gap-3 w-full">
                  <textarea
                    rows={5}
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.shiftKey) {
                        e.preventDefault();
                        handleSend();
                      }
                    }}
                    disabled={isLoading}
                    placeholder="告訴我今天發生了什麼事... (按 Enter 發送，Shift+Enter 換行)"
                    className="flex-1 rounded-xl px-5 py-3 focus:outline-none transition-all disabled:opacity-50 resize-none custom-scrollbar"
                    style={{
                      ...s.input,
                      outline: 'none',
                    }}
                    onFocus={e => e.target.style.borderColor = 'var(--color-m-accent1)'}
                    onBlur={e => e.target.style.borderColor = 'var(--color-m-border)'}
                  />
                  <button
                    onClick={handleSend}
                    disabled={isLoading || !input.trim()}
                    className="rounded-xl px-5 py-3 font-medium transition-all transform active:scale-95 disabled:opacity-40 disabled:active:scale-100 flex items-center justify-center"
                    style={s.btnPrimary}
                  >
                    發送
                  </button>
                </div>
              </footer>
            </div>
          </>
        )}
      </div>

      {/* ===== Archive Preview Modal ===== */}
      {summarizedEvents && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4" style={{ backgroundColor: 'rgba(0,0,0,0.6)', backdropFilter: 'blur(4px)' }}>
          <div className="rounded-2xl p-6 w-full max-w-4xl shadow-2xl flex flex-col max-h-[90vh]" style={s.panel}>
            <h3 className="text-2xl font-bold mb-2 flex items-center gap-2" style={{ color: 'var(--color-m-text)' }}>
              <span>💾</span> 預覽並確認歸檔
            </h3>
            <p className="mb-6 text-sm" style={s.muted}>AI 已自動將你們的對話切分為 {summarizedEvents.length} 個獨立事件。您可以自由修改內容再儲存。</p>

            <div className="flex-1 overflow-y-auto pr-2 custom-scrollbar space-y-6">
              {summarizedEvents.map((event, idx) => (
                <div key={idx} className="rounded-xl p-5 space-y-4" style={{ backgroundColor: 'var(--color-m-panel-alt)', border: '1px solid var(--color-m-border)' }}>
                  <div className="flex flex-col sm:flex-row justify-between sm:items-center pb-3 gap-2" style={{ borderBottom: '1px solid var(--color-m-border)' }}>
                    <div className="flex items-center gap-3">
                      <h4 className="text-lg font-semibold" style={s.accent1}>事件 {idx + 1}</h4>
                      <button
                        onClick={() => { if (window.confirm('確定要刪除這個事件嗎？')) { setSummarizedEvents(summarizedEvents.filter((_, i) => i !== idx)); } }}
                        className="p-1.5 rounded-lg transition-colors"
                        style={{ backgroundColor: 'var(--color-m-hover)', color: 'var(--color-m-muted)' }}
                        title="刪除此事件"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    </div>
                    <div className="flex gap-2 sm:gap-4">
                      <input type="date" value={event.diary_date} onChange={(e) => updateEvent(idx, { diary_date: e.target.value })} className="rounded p-1.5 text-sm focus:outline-none" style={s.input} />
                      <input type="time" value={event.diary_time} onChange={(e) => updateEvent(idx, { diary_time: e.target.value })} className="rounded p-1.5 text-sm focus:outline-none" style={s.input} />
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                    <div className="col-span-2">
                      <label className="block text-xs font-medium mb-1" style={s.muted}>主題 (Topic)</label>
                      <input type="text" value={event.topic} onChange={(e) => updateEvent(idx, { topic: e.target.value })} className="w-full rounded p-2 focus:outline-none" style={s.input} />
                    </div>
                    <div>
                      <label className="block text-xs font-medium mb-1" style={s.muted}>情緒分數 (0-100)</label>
                      <input type="number" value={isNaN(event.emotion_score) ? 0 : event.emotion_score} onChange={(e) => updateEvent(idx, { emotion_score: Math.max(0, Math.min(100, parseInt(e.target.value) || 0)) })} className="w-full rounded p-2 focus:outline-none" style={s.input} />
                    </div>
                  </div>

                  <div>
                    <label className="block text-xs font-medium mb-1" style={s.muted}>關鍵字 (用逗號分隔)</label>
                    <input type="text" value={event.keywords.join(', ')} onChange={(e) => updateEvent(idx, { keywords: e.target.value.split(/[,，、]/).map(k => k.trim()).filter(Boolean) })} className="w-full rounded p-2 focus:outline-none" style={s.input} />
                  </div>

                  <div>
                    <label className="block text-xs font-medium mb-1" style={s.muted}>摘要總結</label>
                    <textarea value={event.summary} onChange={(e) => updateEvent(idx, { summary: e.target.value })} className="w-full h-20 rounded p-2 focus:outline-none resize-none custom-scrollbar" style={s.input} />
                  </div>

                  {event.exact_quote && (
                    <div>
                      <label className="block text-xs font-medium mb-1" style={s.muted}>
                        原文片段{event.quote_verified === false ? '（AI 沒有逐字引用，已改用最接近的原始段落）' : ''}
                      </label>
                      <p className="text-sm rounded p-2 whitespace-pre-wrap" style={{ ...s.input, opacity: 0.85 }}>{event.exact_quote}</p>
                    </div>
                  )}
                </div>
              ))}

              {pendingContextUpdate !== null && (
                <div className="rounded-xl p-5 space-y-2" style={{ backgroundColor: 'var(--color-m-panel-alt)', border: '1px dashed var(--color-m-border)' }}>
                  <label className="block text-sm font-semibold" style={s.accent1}>前情提要更新（確認歸檔後才會儲存，可修改）</label>
                  <textarea value={pendingContextUpdate} onChange={(e) => setPendingContextUpdate(e.target.value)} maxLength={2000} className="w-full h-28 rounded p-2 text-sm focus:outline-none resize-none custom-scrollbar" style={s.input} />
                </div>
              )}
            </div>

            <div className="flex justify-end gap-3 mt-6 pt-4" style={{ borderTop: '1px solid var(--color-m-border)' }}>
              <button onClick={() => { setSummarizedEvents(null); setPendingContextUpdate(null); }} className="px-5 py-2.5 rounded-xl transition-colors" style={{ color: 'var(--color-m-muted)', backgroundColor: 'var(--color-m-panel-alt)' }}>
                取消
              </button>
              <button onClick={handleArchive} className="px-5 py-2.5 font-bold rounded-xl transition-colors" style={s.btnPrimary}>
                確定歸檔並清空對話
              </button>
            </div>
          </div>
        </div>
      )}

      {openSource && (
        <SourceViewer
          apiBase={API_BASE}
          token={session?.access_token || null}
          source={openSource}
          onClose={() => setOpenSource(null)}
        />
      )}

      {/* ===== Privacy Modal ===== */}
      {showPrivacyModal && (
        <div className="fixed inset-0 flex items-center justify-center p-4 z-[60]" style={{ backgroundColor: 'rgba(0,0,0,0.6)', backdropFilter: 'blur(4px)' }}>
          <div className="rounded-2xl w-full max-w-lg shadow-2xl overflow-hidden flex flex-col" style={s.panel}>
            <div className="px-6 py-4 flex justify-between items-center" style={{ borderBottom: '1px solid var(--color-m-border)', backgroundColor: 'var(--color-m-panel-alt)' }}>
              <h3 className="text-lg font-bold flex items-center gap-2" style={{ color: 'var(--color-m-text)' }}>
                <ShieldIcon size={20} /> 隱私與資料安全聲明
              </h3>
              <button onClick={() => setShowPrivacyModal(false)} className="p-1 rounded-lg transition-colors" style={{ color: 'var(--color-m-muted)' }}>
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-6 overflow-y-auto custom-scrollbar text-sm leading-relaxed space-y-4" style={{ color: 'var(--color-m-text)' }}>
              <p>我們重視您的個人隱私與資料安全。為了讓直接查看資料庫的人讀不到您的記憶與日記內容，我們採取了以下措施：</p>
              <div className="p-4 rounded-xl space-y-2" style={{ backgroundColor: 'var(--color-m-panel-alt)', border: '1px solid var(--color-m-border)' }}>
                <h4 className="font-bold flex items-center gap-2" style={{ color: 'var(--color-m-accent1)' }}>
                  <span className="w-1.5 h-1.5 rounded-full inline-block" style={{ backgroundColor: 'var(--color-m-accent1)' }}></span>
                  伺服器端應用層加密 (Application-Level Encryption)
                </h4>
                <p style={s.muted}>日記原文、摘要、關鍵字、前情提要與人物側寫在寫入資料庫前會先加密，資料庫裡只看得到亂碼。解密金鑰只存在後端伺服器，因此這不是端到端加密：能存取後端伺服器的人仍然可以解密。人名本身以明文保存，用來比對人物。</p>
              </div>
              <div className="p-4 rounded-xl space-y-2" style={{ backgroundColor: 'var(--color-m-panel-alt)', border: '1px solid var(--color-m-border)' }}>
                <h4 className="font-bold flex items-center gap-2" style={{ color: 'var(--color-m-accent2)' }}>
                  <span className="w-1.5 h-1.5 rounded-full inline-block" style={{ backgroundColor: 'var(--color-m-accent2)' }}></span>
                  AI 僅作分析用途
                </h4>
                <p style={s.muted}>當您聊天、歸檔、匯入日記或編譯核心人物時，相關內容會解密後送到 AI 服務（Cohere、Google Gemini）處理。分析結果只供您的帳號存取。</p>
              </div>
              <p className="text-xs text-center pt-2" style={s.muted}>感謝您的信任，MemoryAI 致力於提供一個安全可靠的數位大腦環境。</p>
            </div>

            <div className="px-6 py-4 flex justify-end" style={{ borderTop: '1px solid var(--color-m-border)', backgroundColor: 'var(--color-m-panel-alt)' }}>
              <button onClick={() => setShowPrivacyModal(false)} className="px-5 py-2 font-bold rounded-xl transition-colors" style={s.btnPrimary}>
                我了解了
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ===== Backend Offline Modal ===== */}
      {healthStatus === 'Backend is offline' && (
        <div className="fixed inset-0 flex items-center justify-center p-4 z-[70]" style={{ backgroundColor: 'rgba(0,0,0,0.6)', backdropFilter: 'blur(4px)' }}>
          <div className="rounded-2xl w-full max-w-sm sm:max-w-md overflow-hidden flex flex-col" style={{ ...s.panel, border: '1px solid rgba(192,128,128,0.4)' }}>
            <div className="px-6 py-4 flex items-center gap-3" style={{ borderBottom: '1px solid var(--color-m-border)', backgroundColor: 'rgba(192,100,100,0.08)' }}>
              <div className="p-2 rounded-full" style={{ backgroundColor: 'rgba(192,100,100,0.15)' }}>
                <AlertCircle className="w-6 h-6" style={{ color: '#c08080' }} />
              </div>
              <h3 className="text-lg font-bold" style={{ color: 'var(--color-m-text)' }}>大腦核心連線中斷</h3>
            </div>
            <div className="p-6 text-sm leading-relaxed space-y-4" style={{ color: 'var(--color-m-text)' }}>
              <p>我們暫時無法連線至後端伺服器 (Backend Offline)。</p>
              <p style={s.muted}>伺服器可能因為閒置過久而進入了自動休眠狀態，或者正在重新啟動中。</p>
              <div className="p-4 rounded-xl" style={{ backgroundColor: 'var(--color-m-panel-alt)', border: '1px solid var(--color-m-border)' }}>
                <p className="font-medium mb-1" style={{ color: 'var(--color-m-accent2)' }}>💡 解決方式：</p>
                <p style={s.muted}>目前無法寫入或檢索記憶。請聯絡系統管理員為您喚醒伺服器或進行除錯，以恢復正常功能。</p>
              </div>
            </div>
            <div className="px-6 py-4 flex justify-end" style={{ borderTop: '1px solid var(--color-m-border)' }}>
              <button onClick={() => setHealthStatus('Dismissed')} className="px-5 py-2 rounded-xl transition-colors font-medium" style={{ backgroundColor: 'var(--color-m-panel-alt)', color: 'var(--color-m-muted)', border: '1px solid var(--color-m-border)' }}>
                我知道了
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default App
