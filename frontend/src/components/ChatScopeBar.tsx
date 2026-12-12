import { useEffect, useState } from 'react';
import { apiFetch } from '../lib/api';
import type { ChatScope } from '../lib/chatTypes';
import { EMPTY_SCOPE, isScopeActive } from '../lib/chatTypes';

interface EntityOption {
  name: string;
  relationship: string;
}

interface Props {
  apiBase: string;
  token: string | null;
  scope: ChatScope;
  disabled?: boolean;
  onChange: (scope: ChatScope) => void;
}

/**
 * NotebookLM-style source selection: limit the AI to chosen people and/or a date range.
 * With a scope set, every event inside it is given to the AI as a dated timeline.
 */
export default function ChatScopeBar({ apiBase, token, scope, disabled, onChange }: Props) {
  const [open, setOpen] = useState(false);
  const [entities, setEntities] = useState<EntityOption[]>([]);

  useEffect(() => {
    if (!token || !open || entities.length > 0) return;
    let cancelled = false;
    apiFetch<{ entities: EntityOption[] }>(`${apiBase}/api/entities`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then(data => { if (!cancelled) setEntities(data.entities || []); })
      .catch(() => { /* scope picker stays usable with dates only */ });
    return () => { cancelled = true; };
  }, [apiBase, token, open, entities.length]);

  const togglePerson = (name: string) => {
    const people = scope.people.includes(name)
      ? scope.people.filter(person => person !== name)
      : [...scope.people, name];
    onChange({ ...scope, people });
  };

  const active = isScopeActive(scope);
  const summary = [
    scope.people.length ? scope.people.join('、') : null,
    scope.date_from || scope.date_to ? `${scope.date_from || '最早'} ～ ${scope.date_to || '今天'}` : null,
  ].filter(Boolean).join('｜');

  const chip = { backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-muted)' };
  const inputStyle = { backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-text)' };

  return (
    <div className="mb-2 text-xs" style={{ color: 'var(--color-m-muted)' }}>
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={() => setOpen(value => !value)}
          disabled={disabled}
          aria-expanded={open}
          className="px-2.5 py-1 rounded-md transition-all disabled:opacity-50"
          style={active ? { backgroundColor: 'var(--color-m-accent2)', color: '#fff' } : chip}
        >
          {active ? `只看：${summary}` : '來源範圍：全部記憶'} {open ? '▴' : '▾'}
        </button>
        {active && (
          <button type="button" onClick={() => onChange(EMPTY_SCOPE)} disabled={disabled}
            className="px-2 py-1 rounded-md hover:opacity-80" style={chip}>
            清除
          </button>
        )}
      </div>

      {open && (
        <div className="mt-2 p-3 rounded-xl space-y-3" style={{ backgroundColor: 'var(--color-m-panel-alt)', border: '1px solid var(--color-m-border)' }}>
          <div>
            <p className="mb-1.5">人物（可多選）</p>
            {entities.length === 0 ? (
              <p className="opacity-70">尚無核心人物，先到儀表板「重新編譯核心人物網」。</p>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                {entities.map(entity => {
                  const selected = scope.people.includes(entity.name);
                  return (
                    <button key={entity.name} type="button" onClick={() => togglePerson(entity.name)}
                      title={entity.relationship || undefined} aria-pressed={selected}
                      className="px-2 py-1 rounded-md"
                      style={selected ? { backgroundColor: 'var(--color-m-accent1)', color: '#fff' } : chip}>
                      {entity.name}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-1.5">從
              <input type="date" value={scope.date_from || ''} style={inputStyle} className="rounded p-1"
                onChange={e => onChange({ ...scope, date_from: e.target.value || null })} />
            </label>
            <label className="flex items-center gap-1.5">到
              <input type="date" value={scope.date_to || ''} style={inputStyle} className="rounded p-1"
                onChange={e => onChange({ ...scope, date_to: e.target.value || null })} />
            </label>
          </div>
          <p className="opacity-70">設定範圍後，AI 只會根據範圍內的記憶回答，並依時間順序整理。沒設定時，問題裡寫「上個月」「8月」也會自動套用日期範圍。</p>
        </div>
      )}
    </div>
  );
}
