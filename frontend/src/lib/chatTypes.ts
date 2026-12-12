export interface ChatSource {
  citation: string;
  memory_id: string;
  date: string | null;
  diary_time: string | null;
  topic: string;
  summary: string;
  excerpt: string;
}

export interface ChatScope {
  people: string[];
  date_from: string | null;
  date_to: string | null;
}

export interface RetrievalInfo {
  mode: string;
  source_count: number;
  available_source_count?: number;
  mentioned_entities: string[];
  entities_from_previous_turn?: boolean;
  scope?: {
    people: string[];
    date_from: string | null;
    date_to: string | null;
    label: string | null;
    in_scope_count: number | null;
    truncated: boolean;
  };
}

export const EMPTY_SCOPE: ChatScope = { people: [], date_from: null, date_to: null };

export function isScopeActive(scope: ChatScope): boolean {
  return scope.people.length > 0 || Boolean(scope.date_from) || Boolean(scope.date_to);
}

export function browserTimezone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone;
  } catch {
    return undefined;
  }
}

/** Turn [S1] markers into markdown links the chat renderer shows as clickable chips. */
export function linkCitations(markdown: string): string {
  return markdown.replace(/\[(S\d+)\](?!\()/g, '[$1](#cite-$1)');
}
