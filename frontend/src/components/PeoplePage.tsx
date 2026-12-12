import { useEffect, useMemo, useState } from 'react';
import { Users, Lock } from 'lucide-react';
import { apiFetch, freshAuthHeader } from '../lib/api';
import TitleCleanup from './TitleCleanup';

const API_BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000';

interface Person {
  name: string;
  relationship: string;
  description: string;
  aliases: string[];
  profile_locked: boolean;
  updated_at: string | null;
  event_count: number;
  last_date: string | null;
}

interface Overview {
  people: Person[];
  candidates: { name: string; count: number }[];
  excluded: string[];
}

type Panel = { name: string; mode: 'edit' | 'merge' } | null;

const splitList = (value: string) => value.split(/[、,，]/).map(item => item.trim()).filter(Boolean);

/** Manage the core people list: rename, merge, aliases, manual profiles, not-a-person. */
export default function PeoplePage() {
  const [data, setData] = useState<Overview | null>(null);
  const [query, setQuery] = useState('');
  const [panel, setPanel] = useState<Panel>(null);
  const [draft, setDraft] = useState({ relationship: '', description: '', aliases: '', locked: false, target: '' });
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [newName, setNewName] = useState('');
  const [showTitles, setShowTitles] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    freshAuthHeader()
      .then(headers => apiFetch<Overview>(`${API_BASE}/api/people`, { headers }))
      .then(result => { if (!cancelled) setData(result); })
      .catch(() => { if (!cancelled) setNotice('無法載入人物清單。'); });
    return () => { cancelled = true; };
  }, [reloadKey]);

  const call = async (method: string, path: string, body: unknown, success: string) => {
    setBusy(true);
    setNotice(null);
    try {
      await apiFetch(`${API_BASE}${path}`, {
        method,
        headers: { 'Content-Type': 'application/json', ...(await freshAuthHeader()) },
        body: JSON.stringify(body),
      });
      setNotice(success);
      setPanel(null);
      setReloadKey(key => key + 1);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '操作失敗，請稍後再試。');
    } finally {
      setBusy(false);
    }
  };

  const openPanel = (person: Person, mode: 'edit' | 'merge') => {
    setPanel({ name: person.name, mode });
    setDraft({
      relationship: person.relationship,
      description: person.description,
      aliases: person.aliases.join('、'),
      locked: person.profile_locked,
      target: '',
    });
  };

  const saveEdit = async (person: Person) => {
    setBusy(true);
    try {
      const headers = { 'Content-Type': 'application/json', ...(await freshAuthHeader()) };
      await apiFetch(`${API_BASE}/api/people/profile`, {
        method: 'PUT', headers,
        body: JSON.stringify({ name: person.name, relationship: draft.relationship, description: draft.description, locked: draft.locked }),
      });
      await apiFetch(`${API_BASE}/api/people/aliases`, {
        method: 'PUT', headers, body: JSON.stringify({ name: person.name, aliases: splitList(draft.aliases) }),
      });
      setNotice(`已更新 ${person.name}。`);
      setPanel(null);
      setReloadKey(key => key + 1);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : '儲存失敗。');
    } finally {
      setBusy(false);
    }
  };

  const people = useMemo(() => (data?.people || []).filter(person =>
    !query || person.name.includes(query) || person.aliases.some(alias => alias.includes(query))
    || person.relationship.includes(query)), [data, query]);

  const panelStyle = { backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)' };
  const field = { backgroundColor: 'var(--color-m-panel-alt)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-text)' };
  const muted = { color: 'var(--color-m-muted)' };
  const small = 'px-2.5 py-1 rounded-md text-xs hover:opacity-80 disabled:opacity-40';

  return (
    <div className="h-full min-h-0 overflow-y-auto p-6 space-y-5 custom-scrollbar" style={{ backgroundColor: 'var(--color-m-base)', color: 'var(--color-m-text)' }}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Users size={26} style={{ color: 'var(--color-m-accent1)' }} />
          <h2 className="text-xl sm:text-2xl font-bold">人物管理</h2>
        </div>
        <button onClick={() => setShowTitles(true)} className="px-3 py-1.5 rounded-lg text-sm" style={field}>整理稱謂（教授、學姐…）</button>
      </div>
      <p className="text-sm" style={muted}>
        合併同一個人的不同寫法、修正誤判、手動寫人物檔案。鎖定的檔案不會被「重新編譯核心人物網」覆蓋。
        改名或合併會更新所有相關記憶，人數多時可能需要一分鐘。
      </p>

      {notice && <p className="rounded-lg p-3 text-sm" style={field}>{notice}</p>}

      <div className="flex flex-wrap gap-2 text-sm">
        <input value={query} onChange={e => setQuery(e.target.value)} placeholder="搜尋人物、別名或關係"
          className="rounded-lg p-2 flex-1 min-w-48" style={field} />
        <input value={newName} onChange={e => setNewName(e.target.value)} placeholder="新增人物名稱"
          className="rounded-lg p-2 w-40" style={field} />
        <button disabled={busy || !newName.trim()} className="px-3 py-2 rounded-lg disabled:opacity-40"
          style={{ backgroundColor: 'var(--color-m-accent1)', color: '#fff' }}
          onClick={() => { void call('POST', '/api/people', { name: newName.trim() }, `已新增 ${newName.trim()}，人物檔案會在背景編譯。`); setNewName(''); }}>
          新增
        </button>
      </div>

      {!data && !notice && <p style={muted}>載入中…</p>}

      <ul className="space-y-3">
        {people.map(person => (
          <li key={person.name} className="rounded-2xl p-4 space-y-2" style={panelStyle}>
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <div className="flex items-center gap-2">
                  <span className="text-lg font-semibold">{person.name}</span>
                  {person.profile_locked && <span title="已鎖定，不會被自動覆蓋"><Lock size={14} style={muted} /></span>}
                  <span className="text-xs px-2 py-0.5 rounded-full" style={field}>{person.event_count} 則</span>
                </div>
                <p className="text-sm" style={muted}>
                  {person.relationship || '尚未編譯關係'}{person.last_date ? `｜最近：${person.last_date}` : ''}
                </p>
                {person.aliases.length > 0 && (
                  <p className="text-xs mt-1" style={muted}>別名：{person.aliases.join('、')}</p>
                )}
              </div>
              <div className="flex flex-wrap gap-1.5">
                <button className={small} style={field} disabled={busy} onClick={() => openPanel(person, 'edit')}>編輯</button>
                <button className={small} style={field} disabled={busy} onClick={() => openPanel(person, 'merge')}>改名／合併</button>
                <button className={small} style={field} disabled={busy}
                  onClick={() => call('POST', '/api/people/rebuild-profile', { name: person.name }, `已排入 ${person.name} 的重新側寫。`)}>
                  重新側寫
                </button>
                <button className={small} style={{ ...field, color: '#c08080' }} disabled={busy}
                  onClick={() => { if (window.confirm(`「${person.name}」不是人物？之後不會再被當成人物建檔。`)) void call('POST', '/api/people/exclude', { name: person.name }, `已把「${person.name}」標為非人物。`); }}>
                  不是人物
                </button>
              </div>
            </div>

            {panel?.name === person.name && panel.mode === 'edit' && (
              <div className="space-y-2 text-sm pt-2">
                <label className="block">關係
                  <input value={draft.relationship} onChange={e => setDraft({ ...draft, relationship: e.target.value })}
                    maxLength={300} className="w-full rounded p-2 mt-1" style={field} />
                </label>
                <label className="block">人物檔案
                  <textarea value={draft.description} onChange={e => setDraft({ ...draft, description: e.target.value })}
                    maxLength={3000} className="w-full h-28 rounded p-2 mt-1 resize-y" style={field} />
                </label>
                <label className="block">別名（用「、」分隔，例如：小宸、資料庫教授）
                  <input value={draft.aliases} onChange={e => setDraft({ ...draft, aliases: e.target.value })}
                    className="w-full rounded p-2 mt-1" style={field} />
                </label>
                <label className="flex items-center gap-2">
                  <input type="checkbox" checked={draft.locked} onChange={e => setDraft({ ...draft, locked: e.target.checked })} />
                  鎖定：重新編譯時保留我寫的內容
                </label>
                <div className="flex gap-2">
                  <button className="px-3 py-1.5 rounded-lg" style={{ backgroundColor: 'var(--color-m-accent1)', color: '#fff' }}
                    disabled={busy} onClick={() => saveEdit(person)}>儲存</button>
                  <button className="px-3 py-1.5 rounded-lg" style={field} onClick={() => setPanel(null)}>取消</button>
                </div>
              </div>
            )}

            {panel?.name === person.name && panel.mode === 'merge' && (
              <div className="space-y-2 text-sm pt-2">
                <p style={muted}>
                  輸入新名稱就是改名；選一個已存在的人物就會合併，「{person.name}」的記憶全部歸到對方，並成為對方的別名。
                </p>
                <div className="flex flex-wrap gap-2">
                  <input value={draft.target} onChange={e => setDraft({ ...draft, target: e.target.value })} list="people-names"
                    placeholder="新名稱或要合併到的人物" className="rounded p-2 flex-1 min-w-48" style={field} />
                  <datalist id="people-names">
                    {(data?.people || []).filter(p => p.name !== person.name).map(p => <option key={p.name} value={p.name} />)}
                  </datalist>
                  <button className="px-3 py-1.5 rounded-lg disabled:opacity-40" disabled={busy || !draft.target.trim()}
                    style={{ backgroundColor: 'var(--color-m-accent1)', color: '#fff' }}
                    onClick={() => call('POST', '/api/people/merge', { source: person.name, target: draft.target.trim() },
                      `已把「${person.name}」改成／合併到「${draft.target.trim()}」。`)}>
                    {busy ? '處理中…' : '確定'}
                  </button>
                  <button className="px-3 py-1.5 rounded-lg" style={field} onClick={() => setPanel(null)}>取消</button>
                </div>
              </div>
            )}
          </li>
        ))}
      </ul>

      {data && data.candidates.length > 0 && (
        <section className="rounded-2xl p-4 space-y-2 text-sm" style={panelStyle}>
          <h3 className="font-semibold">常出現但還不是人物的關鍵字</h3>
          <p className="text-xs" style={muted}>是人就按「加入」，不是人（地點、課程、專案）就按「不是人物」。</p>
          <div className="flex flex-wrap gap-2">
            {data.candidates.map(candidate => (
              <span key={candidate.name} className="flex items-center gap-1.5 rounded-lg px-2 py-1" style={field}>
                {candidate.name}<span className="text-xs" style={muted}>{candidate.count}</span>
                <button className="text-xs underline" disabled={busy}
                  onClick={() => call('POST', '/api/people', { name: candidate.name }, `已加入 ${candidate.name}。`)}>加入</button>
                <button className="text-xs underline" style={muted} disabled={busy}
                  onClick={() => call('POST', '/api/people/exclude', { name: candidate.name }, `已把「${candidate.name}」標為非人物。`)}>不是人物</button>
              </span>
            ))}
          </div>
        </section>
      )}

      {data && data.excluded.length > 0 && (
        <section className="rounded-2xl p-4 space-y-2 text-sm" style={panelStyle}>
          <h3 className="font-semibold">已標為非人物</h3>
          <div className="flex flex-wrap gap-2">
            {data.excluded.map(name => (
              <span key={name} className="flex items-center gap-1.5 rounded-lg px-2 py-1" style={field}>
                {name}
                <button className="text-xs underline" disabled={busy}
                  onClick={() => call('POST', '/api/people/include', { name }, `已復原「${name}」。`)}>復原</button>
              </span>
            ))}
          </div>
        </section>
      )}

      {showTitles && <TitleCleanup onClose={() => { setShowTitles(false); setReloadKey(key => key + 1); }} />}
    </div>
  );
}
