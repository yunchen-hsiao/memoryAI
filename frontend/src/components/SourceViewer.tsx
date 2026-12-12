import { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import { apiFetch, freshAuthHeader } from '../lib/api';
import type { ChatSource } from '../lib/chatTypes';

interface FullMemory {
  id: string;
  diary_date: string | null;
  diary_time: string | null;
  topic: string;
  summary: string;
  content: string;
  keywords: string[];
  emotion_score: number | null;
}

interface Props {
  apiBase: string;
  token: string | null;
  source: ChatSource;
  onClose: () => void;
}

/** Opens the full original text behind a citation, like clicking a source in NotebookLM. */
export default function SourceViewer({ apiBase, token, source, onClose }: Props) {
  const [memory, setMemory] = useState<FullMemory | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    freshAuthHeader()
      .then(headers => apiFetch<{ memory: FullMemory }>(`${apiBase}/api/memories/${source.memory_id}`, {
        headers: Object.keys(headers).length ? headers : (token ? { Authorization: `Bearer ${token}` } : {}),
      }))
      .then(data => { if (!cancelled) setMemory(data.memory); })
      .catch(() => { if (!cancelled) setError('無法載入原文，以下顯示摘錄。'); });
    return () => { cancelled = true; };
  }, [apiBase, token, source.memory_id]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const text = memory?.content || source.excerpt || source.summary;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" style={{ backgroundColor: 'rgba(0,0,0,0.5)' }}
      onClick={onClose} role="dialog" aria-modal="true" aria-label={`來源 ${source.citation}`}>
      <div className="w-full max-w-xl max-h-[80vh] overflow-y-auto rounded-2xl p-5 custom-scrollbar"
        style={{ backgroundColor: 'var(--color-m-panel)', border: '1px solid var(--color-m-border)', color: 'var(--color-m-text)' }}
        onClick={event => event.stopPropagation()}>
        <div className="flex items-start justify-between gap-3 mb-3">
          <div>
            <p className="text-xs font-medium" style={{ color: 'var(--color-m-accent1)' }}>[{source.citation}]</p>
            <h3 className="text-lg font-semibold">{memory?.topic || source.topic}</h3>
            <p className="text-xs" style={{ color: 'var(--color-m-muted)' }}>
              {source.date || '日期未記錄'}{source.diary_time ? ` ${source.diary_time}` : ''}
              {memory?.emotion_score != null ? `｜情緒 ${memory.emotion_score}` : ''}
            </p>
          </div>
          <button onClick={onClose} aria-label="關閉" className="p-1 rounded hover:opacity-70"><X size={18} /></button>
        </div>
        {error && <p className="text-xs mb-2" style={{ color: 'var(--color-m-muted)' }}>{error}</p>}
        <p className="text-sm mb-3 leading-relaxed" style={{ color: 'var(--color-m-muted)' }}>摘要：{memory?.summary || source.summary}</p>
        <div className="rounded-lg p-3 text-sm leading-relaxed whitespace-pre-wrap"
          style={{ backgroundColor: 'var(--color-m-panel-alt)', borderLeft: '3px solid var(--color-m-accent1)' }}>
          {text || '（這則記憶沒有原文）'}
        </div>
        {memory?.keywords && memory.keywords.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-1.5 text-xs">
            {memory.keywords.map(keyword => (
              <span key={keyword} className="px-2 py-0.5 rounded" style={{ backgroundColor: 'var(--color-m-panel-alt)' }}>{keyword}</span>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
