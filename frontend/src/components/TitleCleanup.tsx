import { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import { apiFetch, freshAuthHeader } from '../lib/api';

const API_BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000';

interface TitleCount { title: string; count: number }

interface TitleEvent {
  memory_id: string;
  date: string | null;
  topic: string;
  summary: string;
  excerpt: string;
  suggested: string[];
}

interface Row extends TitleEvent { names: string }

const splitNames = (value: string) => value.split(/[、,，]/).map(name => name.trim()).filter(Boolean);
/** 「王大明（資料庫教授）」 → 「王大明」 for the name suggestions list. */
const stripAliases = (label: string) => label.replace(/（[^（）]*(?:（[^（）]*）[^（）]*)*）$/, '').trim() || label;

/**
 * Split titles like 「教授」 that refer to several people. The AI proposes who each event
 * is about (real name, or 「教授（課名）」); the user edits and confirms.
 */
export default function TitleCleanup({ onClose }: { onClose: () => void }) {
  const [titles, setTitles] = useState<TitleCount[] | null>(null);
  const [title, setTitle] = useState<string | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [knownNames, setKnownNames] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [renameFrom, setRenameFrom] = useState('');
  const [renameTo, setRenameTo] = useState('');

  const post = async <T,>(path: string, body: unknown) => apiFetch<T>(`${API_BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...(await freshAuthHeader()) },
    body: JSON.stringify(body),
  });

  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    freshAuthHeader()
      .then(headers => apiFetch<{ titles: TitleCount[] }>(`${API_BASE}/api/people/titles`, { headers }))
      .then(data => { if (!cancelled) setTitles(data.titles); })
      .catch(() => { if (!cancelled) setMessage('無法讀取稱謂統計，請稍後再試。'); });
    return () => { cancelled = true; };
  }, [reloadKey]);

  const chooseTitle = async (chosen: string) => {
    setTitle(chosen);
    setRows([]);
    setMessage(null);
    setBusy(true);
    try {
      const data = await post<{ events: TitleEvent[]; known_names: string[] }>('/api/people/suggest', { title: chosen });
      setRows(data.events.map(event => ({ ...event, names: event.suggested.join('、') })));
      setKnownNames(data.known_names.map(stripAliases));
    } catch {
      setMessage('AI 建議產生失敗，請再試一次。');
    } finally {
      setBusy(false);
    }
  };

  const applyRename = () => {
    if (!renameFrom.trim() || !renameTo.trim()) return;
    setRows(previous => previous.map(row => ({
      ...row,
      names: splitNames(row.names).map(name => (name === renameFrom.trim() ? renameTo.trim() : name)).join('、'),
    })));
    setRenameFrom('');
    setRenameTo('');
  };

  const save = async () => {
    if (!title) return;
    setBusy(true);
    try {
      const result = await post<{ updated: number; new_names: string[]; aliases_saved: number }>('/api/people/assign', {
        title,
        assignments: rows.map(row => ({ memory_id: row.memory_id, names: splitNames(row.names), suggested: row.suggested })),
      });
      setMessage(`已更新 ${result.updated} 則記憶。` +
        (result.aliases_saved ? ` 記住了 ${result.aliases_saved} 個本名對應，之後匯入會直接用本名。` : '') +
        ' 人物檔案會在背景重新編譯。');
      setTitle(null);
      setRows([]);
      setTitles(null);
      setReloadKey(key => key + 1);
    } catch {
      setMessage('套用失敗，請稍後再試。');
    } finally {
      setBusy(false);
    }
  };

  const labels = Array.from(new Set(rows.flatMap(row => splitNames(row.names)))).sort();
  const panel = { backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-text)' };
  const input = { backgroundColor: 'var(--color-m-panel-alt)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-text)' };
  const muted = { color: 'var(--color-m-muted)' };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" style={{ backgroundColor: 'rgba(0,0,0,0.5)' }}
      role="dialog" aria-modal="true" aria-label="整理稱謂">
      <div className="w-full max-w-3xl max-h-[88vh] flex flex-col rounded-2xl" style={panel}>
        <div className="flex items-start justify-between gap-3 p-5" style={{ borderBottom: '1px solid var(--color-m-border)' }}>
          <div>
            <h3 className="text-lg font-semibold">整理稱謂：把「教授」「學姐」分成不同的人</h3>
            <p className="text-xs mt-1" style={muted}>
              AI 會先判斷每則記憶指的是誰：看得出本名就用本名，看不出來就用「教授（課名）」。你可以直接改成本名，
              多個人用「、」分隔。把「教授（資料庫）」改成本名後，系統會記住這個對應。
            </p>
          </div>
          <button onClick={onClose} aria-label="關閉" className="p-1 rounded hover:opacity-70"><X size={18} /></button>
        </div>

        <div className="p-5 overflow-y-auto custom-scrollbar space-y-4 text-sm">
          {message && <p className="rounded-lg p-3" style={input}>{message}</p>}

          {!title && titles && (
            titles.length === 0
              ? <p style={muted}>目前沒有需要整理的稱謂。</p>
              : <div className="flex flex-wrap gap-2">
                  {titles.map(item => (
                    <button key={item.title} onClick={() => chooseTitle(item.title)} disabled={busy}
                      className="px-3 py-1.5 rounded-lg hover:opacity-80 disabled:opacity-50" style={input}>
                      {item.title}（{item.count} 則）
                    </button>
                  ))}
                </div>
          )}

          {busy && <p style={muted}>AI 正在判斷每則記憶是哪一位，約需半分鐘…</p>}
          {!busy && !title && titles === null && !message && <p style={muted}>讀取中…</p>}

          {title && rows.length > 0 && !busy && (
            <>
              <div className="rounded-lg p-3 flex flex-wrap items-center gap-2" style={input}>
                <span>一次改名：</span>
                <select value={renameFrom} onChange={e => setRenameFrom(e.target.value)} className="rounded p-1" style={panel}>
                  <option value="">選擇名稱</option>
                  {labels.map(label => <option key={label} value={label}>{label}</option>)}
                </select>
                <span>改成</span>
                <input value={renameTo} onChange={e => setRenameTo(e.target.value)} list="title-cleanup-names"
                  placeholder="例如 王大明" className="rounded p-1 w-36" style={panel} />
                <button onClick={applyRename} className="px-2.5 py-1 rounded-md" style={panel}>套用到全部</button>
              </div>

              <datalist id="title-cleanup-names">
                {knownNames.map(name => <option key={name} value={name} />)}
              </datalist>

              <ul className="space-y-2">
                {rows.map((row, index) => (
                  <li key={row.memory_id} className="rounded-lg p-3 space-y-1.5" style={input}>
                    <div className="text-xs" style={muted}>{row.date}｜{row.topic}</div>
                    <p>{row.summary}</p>
                    {row.excerpt && <p className="text-xs" style={muted}>原文：{row.excerpt}</p>}
                    <input value={row.names} list="title-cleanup-names" aria-label={`${row.date} 的人物`}
                      onChange={e => setRows(previous => previous.map((item, i) => (i === index ? { ...item, names: e.target.value } : item)))}
                      className="w-full rounded p-1.5" style={panel} />
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>

        <div className="flex justify-end gap-2 p-4" style={{ borderTop: '1px solid var(--color-m-border)' }}>
          {title && <button onClick={() => { setTitle(null); setRows([]); }} disabled={busy}
            className="px-4 py-2 rounded-lg" style={input}>返回</button>}
          {title && rows.length > 0 && (
            <button onClick={save} disabled={busy} className="px-4 py-2 rounded-lg font-semibold disabled:opacity-50"
              style={{ backgroundColor: 'var(--color-m-accent1)', color: '#fff' }}>
              確認套用 {rows.length} 則
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
