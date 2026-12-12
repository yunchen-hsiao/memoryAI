import { useEffect, useState } from 'react';
import { FileText, Trash2, Download, Copy } from 'lucide-react';
import { apiFetch, freshAuthHeader } from '../lib/api';
import type { ChatSource } from '../lib/chatTypes';
import CitedMarkdown from './CitedMarkdown';
import SourceViewer from './SourceViewer';

const API_BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000';

type Kind = 'person' | 'period';

interface ReportSummary { id: string; kind: Kind; title: string; created_at: string }

interface Report {
  id: string | null;
  kind: Kind;
  title: string;
  content: string;
  sources: ChatSource[];
  event_count?: number;
  truncated?: boolean;
  created_at?: string;
}

const iso = (date: Date) => {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 10);
};

function quickRanges(): { label: string; from: string; to: string }[] {
  const now = new Date();
  const y = now.getFullYear();
  const m = now.getMonth();
  return [
    { label: '這個月', from: iso(new Date(y, m, 1)), to: iso(now) },
    { label: '上個月', from: iso(new Date(y, m - 1, 1)), to: iso(new Date(y, m, 0)) },
    { label: '最近三個月', from: iso(new Date(y, m - 2, 1)), to: iso(now) },
    { label: '今年', from: iso(new Date(y, 0, 1)), to: iso(now) },
    { label: '去年', from: iso(new Date(y - 1, 0, 1)), to: iso(new Date(y - 1, 11, 31)) },
  ];
}

/** One-click reports: a cited briefing about one person or one period, saved for later. */
export default function ReportsPage() {
  const [kind, setKind] = useState<Kind>('person');
  const [people, setPeople] = useState<string[]>([]);
  const [person, setPerson] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [saved, setSaved] = useState<ReportSummary[]>([]);
  const [report, setReport] = useState<Report | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [openSource, setOpenSource] = useState<ChatSource | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    freshAuthHeader().then(headers => Promise.all([
      apiFetch<{ entities: { name: string }[] }>(`${API_BASE}/api/entities`, { headers }),
      apiFetch<{ reports: ReportSummary[] }>(`${API_BASE}/api/reports`, { headers }).catch(() => ({ reports: [] })),
    ])).then(([entities, reports]) => {
      if (cancelled) return;
      setPeople(entities.entities.map(e => e.name));
      setSaved(reports.reports);
    }).catch(() => { if (!cancelled) setError('無法載入人物或報告清單。'); });
    return () => { cancelled = true; };
  }, [reloadKey]);

  const generate = async () => {
    setBusy(true);
    setError(null);
    try {
      const data = await apiFetch<Report & { saved: boolean }>(`${API_BASE}/api/reports`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(await freshAuthHeader()) },
        body: JSON.stringify({
          kind,
          person: kind === 'person' ? person : null,
          date_from: dateFrom || null,
          date_to: dateTo || null,
        }),
      });
      setReport(data);
      if (!data.saved) setError('報告已產生，但還沒辦法儲存：請先在 Supabase 執行 migration 20261212_people_and_reports.sql。');
      setReloadKey(key => key + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : '報告產生失敗，請稍後再試。');
    } finally {
      setBusy(false);
    }
  };

  const openSaved = async (id: string) => {
    setError(null);
    try {
      setReport(await apiFetch<Report>(`${API_BASE}/api/reports/${id}`, { headers: await freshAuthHeader() }));
    } catch {
      setError('無法開啟這份報告。');
    }
  };

  const remove = async (id: string) => {
    if (!window.confirm('要刪除這份報告嗎？（記憶本身不受影響）')) return;
    await apiFetch(`${API_BASE}/api/reports/${id}`, { method: 'DELETE', headers: await freshAuthHeader() });
    if (report?.id === id) setReport(null);
    setReloadKey(key => key + 1);
  };

  const markdownWithSources = (r: Report) => `# ${r.title}\n\n${r.content}\n\n---\n## 來源\n` +
    r.sources.map(s => `- [${s.citation}] ${s.date || ''} ${s.topic}：${s.summary}`).join('\n');

  const download = (r: Report) => {
    const blob = new Blob([markdownWithSources(r)], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `${r.title.replace(/[\\/:*?"<>|（）()～]/g, ' ').trim()}.md`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const canGenerate = !busy && (kind === 'person' ? Boolean(person) : Boolean(dateFrom || dateTo));
  const panel = { backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)' };
  const field = { backgroundColor: 'var(--color-m-panel-alt)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-text)' };
  const muted = { color: 'var(--color-m-muted)' };
  const toggle = (active: boolean) => active
    ? { backgroundColor: 'var(--color-m-accent1)', color: '#fff' }
    : { ...field, color: 'var(--color-m-muted)' };

  return (
    <div className="h-full min-h-0 overflow-y-auto p-6 space-y-5 custom-scrollbar" style={{ backgroundColor: 'var(--color-m-base)', color: 'var(--color-m-text)' }}>
      <div className="flex items-center gap-2">
        <FileText size={26} style={{ color: 'var(--color-m-accent1)' }} />
        <h2 className="text-xl sm:text-2xl font-bold">一鍵報告</h2>
      </div>
      <p className="text-sm" style={muted}>選一個人或一段時間，AI 會讀完範圍內的所有記憶，整理成附引用的報告。點報告裡的 [S1] 可以看到原文。</p>

      <div className="rounded-2xl p-5 space-y-4 text-sm" style={panel}>
        <div className="flex gap-2">
          <button onClick={() => setKind('person')} className="px-3 py-1.5 rounded-lg" style={toggle(kind === 'person')}>人物關係報告</button>
          <button onClick={() => setKind('period')} className="px-3 py-1.5 rounded-lg" style={toggle(kind === 'period')}>期間回顧</button>
        </div>

        {kind === 'person' && (
          <label className="flex flex-wrap items-center gap-2">人物
            <select value={person} onChange={e => setPerson(e.target.value)} className="rounded p-1.5 min-w-40" style={field}>
              <option value="">選擇人物</option>
              {people.map(name => <option key={name} value={name}>{name}</option>)}
            </select>
          </label>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <span>{kind === 'person' ? '期間（選填）' : '期間'}</span>
          <input type="date" value={dateFrom} onChange={e => setDateFrom(e.target.value)} className="rounded p-1.5" style={field} />
          <span>～</span>
          <input type="date" value={dateTo} onChange={e => setDateTo(e.target.value)} className="rounded p-1.5" style={field} />
          {quickRanges().map(range => (
            <button key={range.label} onClick={() => { setDateFrom(range.from); setDateTo(range.to); }}
              className="px-2 py-1 rounded-md text-xs" style={field}>{range.label}</button>
          ))}
          {(dateFrom || dateTo) && (
            <button onClick={() => { setDateFrom(''); setDateTo(''); }} className="px-2 py-1 rounded-md text-xs" style={field}>清除</button>
          )}
        </div>

        <button onClick={generate} disabled={!canGenerate} className="px-5 py-2 rounded-xl font-semibold disabled:opacity-40"
          style={{ backgroundColor: 'var(--color-m-accent1)', color: '#fff' }}>
          {busy ? 'AI 正在整理，約需 30～60 秒…' : '產生報告'}
        </button>
        {error && <p className="rounded-lg p-3" style={field}>{error}</p>}
      </div>

      {report && (
        <article className="rounded-2xl p-6 space-y-4" style={panel}>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="text-xl font-bold">{report.title}</h3>
              <p className="text-xs mt-1" style={muted}>
                {report.event_count != null ? `根據 ${report.event_count} 則記憶` : ''}
                {report.truncated ? '（記憶太多，只提供了較重要的部分）' : ''}
                {report.created_at ? `｜${report.created_at.slice(0, 16).replace('T', ' ')}` : ''}
                ｜引用 {report.sources.length} 則
              </p>
            </div>
            <div className="flex gap-2 text-xs">
              <button onClick={() => navigator.clipboard?.writeText(markdownWithSources(report))}
                className="flex items-center gap-1 px-2.5 py-1.5 rounded-md" style={field}><Copy size={14} /> 複製</button>
              <button onClick={() => download(report)} className="flex items-center gap-1 px-2.5 py-1.5 rounded-md" style={field}>
                <Download size={14} /> 下載 .md
              </button>
            </div>
          </div>
          <div className="prose max-w-none prose-p:leading-relaxed prose-headings:text-[var(--color-m-text)] prose-strong:text-[var(--color-m-text)] prose-li:marker:text-[var(--color-m-muted)]" style={{ color: 'var(--color-m-text)' }}>
            <CitedMarkdown content={report.content} sources={report.sources} onOpenSource={setOpenSource} />
          </div>
          {report.sources.length > 0 && (
            <details className="text-xs rounded-xl p-3" style={field}>
              <summary className="cursor-pointer" style={{ color: 'var(--color-m-accent2)' }}>來源（{report.sources.length}）</summary>
              <ol className="mt-2 space-y-1.5">
                {report.sources.map(source => (
                  <li key={source.citation} className="cursor-pointer hover:opacity-80" onClick={() => setOpenSource(source)}>
                    <span style={{ color: 'var(--color-m-accent1)' }}>[{source.citation}]</span> {source.date} {source.topic}：{source.summary}
                  </li>
                ))}
              </ol>
            </details>
          )}
        </article>
      )}

      <section className="rounded-2xl p-5 space-y-2 text-sm" style={panel}>
        <h3 className="font-semibold">已儲存的報告</h3>
        {saved.length === 0 && <p style={muted}>還沒有報告。</p>}
        {saved.map(item => (
          <div key={item.id} className="flex items-center justify-between gap-2 rounded-lg px-3 py-2" style={field}>
            <button onClick={() => openSaved(item.id)} className="text-left flex-1 hover:opacity-80">
              {item.title}
              <span className="ml-2 text-xs" style={muted}>{item.created_at?.slice(0, 10)}</span>
            </button>
            <button onClick={() => remove(item.id)} aria-label={`刪除 ${item.title}`} className="p-1 hover:opacity-70" style={muted}>
              <Trash2 size={15} />
            </button>
          </div>
        ))}
      </section>

      {openSource && (
        <SourceViewer apiBase={API_BASE} token={null} source={openSource} onClose={() => setOpenSource(null)} />
      )}
    </div>
  );
}
