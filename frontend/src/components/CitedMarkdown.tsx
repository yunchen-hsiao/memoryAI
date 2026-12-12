import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import type { ChatSource } from '../lib/chatTypes';
import { linkCitations } from '../lib/chatTypes';

interface Props {
  content: string;
  sources: ChatSource[];
  onOpenSource: (source: ChatSource) => void;
}

/** Markdown whose [S1] markers become clickable chips that open the original memory. */
export default function CitedMarkdown({ content, sources, onOpenSource }: Props) {
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{
        a: ({ href, children }) => {
          const citation = href?.startsWith('#cite-') ? href.slice(6) : null;
          const source = citation ? sources.find(item => item.citation === citation) : undefined;
          if (source) {
            return (
              <button type="button" onClick={() => onOpenSource(source)}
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
    >{linkCitations(content)}</ReactMarkdown>
  );
}
