/**
 * Typed client for the Saidkeep backend.
 *
 * Every shape here mirrors a Pydantic response model in
 * `backend/routes/meetings.py`. Keeping the fetch calls in one module means
 * the base URL and the error convention are decided once, not per component.
 */

const BASE = import.meta.env.VITE_API_URL ?? '';

export type MeetingStatus = 'processing' | 'analyzing' | 'completed' | 'failed' | 'queued' | string;

export type VerificationStatus =
  | 'verified'
  | 'low_confidence'
  | 'unsupported'
  | 'unverified'
  | string;

export interface MeetingSummary {
  id: string;
  org_id: string;
  title: string;
  status: MeetingStatus;
  source: string;
  visibility: string;
  language: string | null;
  scheduled_start: string | null;
  actual_start: string | null;
  actual_end: string | null;
  audio_duration_seconds: number | null;
  created_at: string | null;
}

export type MeetingSort = 'newest' | 'oldest' | 'title';

export interface MeetingListEntry extends MeetingSummary {
  gist: string | null;
  item_counts: Record<'decisions' | 'actions' | 'risks' | 'commitments', number>;
}

export interface MeetingDetail extends MeetingSummary {
  description: string | null;
  summary: string | null;
  template_id: string | null;
  sentiment_score: number | null;
  processing_error: string | null;
  consent_confirmed_at: string | null;
  consent_note: string | null;
  updated_at: string | null;
  closed_at: string | null;
}

export interface ExtractedItem {
  id: string;
  title: string;
  kind?: string | null;
  description: string | null;
  status: string | null;
  severity: string | null;
  priority: string | null;
  owner_name?: string | null;
  source_segment_id: string | null;
  source_segment_text: string | null;
  source_start_ms: number | null;
  source_end_ms: number | null;
  extraction_confidence: number | null;
  verification_status: VerificationStatus;
  verification_score: number | null;
  /** Set when this decision supersedes an earlier one — shown as "revisited". */
  supersedes_id: string | null;
}

export interface Topic {
  id: string;
  label: string;
  start_ms: number | null;
  end_ms: number | null;
  salience: number | null;
  keywords: string[];
}

export interface MeetingIntelligence {
  meeting_id: string;
  meeting_status: MeetingStatus;
  topics: Topic[];
  decisions: ExtractedItem[];
  action_items: ExtractedItem[];
  risks: ExtractedItem[];
  commitments: ExtractedItem[];
}

export interface PriorCommitmentMatch {
  record_id: string;
  prior_id: string;
  prior_kind: string;
  prior_text: string;
  prior_status: string;
  prior_meeting_id: string;
  prior_meeting_title: string | null;
  prior_meeting_date: string | null;
  days_ago: number | null;
  owner_id: string | null;
  owner_name: string | null;
  evidence_id: string | null;
  start_ms: number | null;
  score: number;
  source: 'retrieval' | 'ledger';
}

export interface MeetingMemory {
  meeting_id: string;
  items: PriorCommitmentMatch[];
}

export interface StatLink {
  path: string;
  query: Record<string, string>;
}

export interface Stat {
  label: string;
  value: number;
  link: StatLink;
  tone: 'neutral' | 'good' | 'warn' | 'destructive';
}

export interface PersonActivity {
  person_id: string;
  name: string | null;
  meetings: number;
  decisions: number;
  commitments: number;
  total: number;
  link: StatLink;
}

export interface RiskSummary {
  id: string;
  title: string;
  severity: string | null;
  meeting_id: string | null;
  meeting_title: string | null;
  evidence_id: string | null;
  start_ms: number | null;
  verification_status: string | null;
  source_language?: string | null;
  title_translation?: string | null;
  title_translation_language?: string | null;
}

export interface ExtractionQuality {
  total_items: number;
  verified: number;
  low_confidence: number;
  unsupported: number;
  unverified: number;
  /** Null when nothing has been extracted — a rate over zero items is not a rate. */
  verified_rate: number | null;
  mean_confidence: number | null;
  has_unverified: boolean;
  link: StatLink;
}

export interface Dashboard {
  org_id: string;
  period_days: number;
  period_start: string;
  meetings_in_period: number;
  decisions_approved: Stat;
  decisions_pending: Stat;
  decisions_reversed: Stat;
  overdue_commitments: Stat;
  open_risks: Stat;
  top_risks: RiskSummary[];
  most_active_people: PersonActivity[];
  extraction_quality: ExtractionQuality;
}

export interface CommitmentItem {
  id: string;
  kind: string;
  text: string;
  status: string;
  owner_id: string | null;
  owner_name: string | null;
  due_date: string | null;
  overdue: boolean;
  days_overdue: number | null;
  meeting_id: string | null;
  meeting_title: string | null;
  evidence_id: string | null;
  verification_status: string | null;
  start_ms: number | null;
}

export interface CommitmentList {
  items: CommitmentItem[];
  total: number;
  overdue_count: number;
}

type ActionStatus = 'open' | 'in_progress' | 'blocked' | 'done' | 'cancelled';
type NoteStatus = 'open' | 'resolved' | 'withdrawn';

type LedgerStatusByKind = {
  decision: 'proposed' | 'agreed' | 'deferred' | 'reversed' | 'superseded';
  action_item: ActionStatus;
  poruchenie: ActionStatus;
  risk: 'open' | 'mitigating' | 'accepted' | 'closed';
  commitment: 'pending' | 'kept' | 'broken' | 'renegotiated';
  concession: NoteStatus;
  condition: NoteStatus;
  assumption: NoteStatus;
  open_question: NoteStatus;
};

export type LedgerKind = keyof LedgerStatusByKind;

export interface LedgerRecord extends Omit<CommitmentItem, 'days_overdue' | 'kind'> {
  kind: LedgerKind;
  priority: string | null;
  counterparty: string | null;
  quote: string | null;
  quote_translation: string | null;
  quote_translation_language: string | null;
  supersedes_id: string | null;
  dissent: { speaker: string; position: string; segment_id: string | null }[];
  created_at: string | null;
}

export interface LedgerList extends Omit<CommitmentList, 'items'> {
  items: LedgerRecord[];
}

export interface MyWorkPerson {
  id: string;
  name: string | null;
  is_active: boolean;
}

export interface MyWork {
  person: MyWorkPerson | null;
  people: MyWorkPerson[];
  owe: LedgerRecord[];
  waiting: LedgerRecord[];
  approvals: {
    id: string;
    meeting_id: string;
    meeting_title: string | null;
    language: string;
    version: number;
    created_at: string | null;
  }[];
  today: { id: string; title: string; starts_at: string | null }[];
}

export interface SearchHit {
  type: 'record' | 'meeting' | 'person' | 'counterparty';
  id: string;
  label: string;
  kind: LedgerKind | null;
  meeting_id: string | null;
}

export interface LedgerFilters {
  kind?: readonly LedgerKind[];
  status?: string;
  owner?: string;
  meeting_id?: string;
  counterparty?: string;
  overdue?: boolean;
  limit?: number;
}

export interface LedgerEvent {
  id: string;
  from_status: string | null;
  to_status: string | null;
  reason: string | null;
  actor_id: string | null;
  segment_id: string | null;
  occurred_at: string;
}

export interface RecordDetails {
  approvals: {
    id: string;
    name: string;
    occurred_at: string;
    version: number | null;
    language: string | null;
  }[];
  linked_records: { id: string; kind: LedgerKind; title: string; meeting_id: string | null }[];
  decision_attribution: { name: string; occurred_at: string } | null;
  vague: string[];
}

export interface PersonCommitments {
  person_id: string;
  person_name: string | null;
  person_email: string | null;
  total: number;
  open: number;
  completed: number;
  overdue: number;
  completion_rate: number | null;
  items: CommitmentItem[];
}

export interface ProviderInfo {
  name: string;
  role: string;
  model: string | null;
  endpoint_host: string | null;
  is_cloud: boolean;
  configured: boolean;
  is_default: boolean;
}
export interface RuleInfo {
  name: string;
  category: string;
  description: string;
  enabled: boolean;
}
export interface RedactionInfo {
  enabled: boolean;
  source: string;
  rules: RuleInfo[];
  categories: string[];
  limitations: string[];
}
export interface DataResidencyInfo {
  data_dir: string;
  database: string;
  recordings_dir: string;
  documents_dir: string;
  single_tenant: boolean;
  allowed_inference_hosts: string[];
  notes: string[];
}
export interface AuditEntry {
  id: string;
  created_at: string | null;
  provider: string;
  model: string | null;
  operation: string;
  endpoint_host: string | null;
  is_cloud: boolean;
  characters_sent: number | null;
  items_sent: number | null;
  redaction_enabled: boolean;
  redactions_applied: number;
  succeeded: boolean;
  error: string | null;
  meeting_id: string | null;
}
export interface AuditSummary {
  total_calls: number;
  cloud_calls: number;
  local_calls: number;
  failed_calls: number;
  characters_sent: number;
  calls_without_redaction: number;
  distinct_hosts: string[];
}
export interface Privacy {
  providers: ProviderInfo[];
  redaction: RedactionInfo;
  residency: DataResidencyInfo;
  audit_summary: AuditSummary;
  recent_calls: AuditEntry[];
}

export interface Citation {
  segment_id: string;
  start_ms: number;
  end_ms: number;
  speaker_label: string | null;
  text: string;
}

export interface AskResponse {
  meeting_id: string;
  question: string;
  answer: string;
  citations: Citation[];
  /** The transcript does not cover the question. An honest refusal, not a failure. */
  not_discussed: boolean;
  /** The answer asserted something but cited nothing valid. Never show as fact. */
  unsupported: boolean;
  segments_considered: number;
  segments_retrieved: number;
}

export interface OrgCitation {
  record_type: string;
  record_id: string;
  text: string;
  source_kind: 'meeting' | 'document' | string;
  source_id: string | null;
  source_title: string | null;
  evidence_id: string | null;
  verification_status: string | null;
  start_ms: number | null;
  language: string | null;
  score: number;
}

export interface CopilotTurn extends AskResponse {
  id: string;
}

export interface OrgAskResponse {
  question: string;
  answer: string;
  citations: OrgCitation[];
  not_discussed: boolean;
  unsupported: boolean;
  /** Zero means nothing is indexed, so "not discussed" would be a false claim. */
  records_considered: number;
  records_retrieved: number;
  sources_spanned: number;
  answer_language: string | null;
}

export interface LibraryDocument {
  id: string;
  org_id: string;
  meeting_id: string | null;
  title: string;
  doc_type: string;
  mime_type: string | null;
  size_bytes: number | null;
  language: string | null;
  is_sensitive: boolean;
  chunk_count: number;
  indexed: boolean;
  notes: string[];
}

export interface TranscriptSegment {
  id: string;
  sequence: number;
  start_ms: number;
  end_ms: number;
  speaker_id: string | null;
  speaker_label: string | null;
  text: string;
  kind?: 'segment' | 'gap';
  reason?: string | null;
  redacted?: boolean;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

/** 409 "meeting_closed": a closed meeting is read-only until an admin reopens it. */
export const isMeetingClosedError = (error: unknown) =>
  error instanceof ApiError && error.status === 409 && error.message === 'meeting_closed';

/** Fired on any 401 so the app can drop back to the sign-in screen. */
export const UNAUTHORIZED_EVENT = 'saidkeep:unauthorized';

async function ensureOk(response: Response): Promise<void> {
  if (response.status === 401) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  if (response.ok) return;
  // The backend returns {"detail": "..."}; fall back to the status line when
  // something else answers (a proxy error page, say).
  let detail = response.statusText;
  try {
    const body = (await response.json()) as { detail?: string };
    if (typeof body.detail === 'string') detail = body.detail;
  } catch {
    /* keep statusText */
  }
  throw new ApiError(response.status, detail);
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    credentials: 'same-origin',
    ...init,
    headers: { Accept: 'application/json', ...init.headers },
  });
  await ensureOk(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

type AskStreamEvent =
  | { type: 'partial'; text: string }
  | { type: 'done'; response: AskResponse }
  | { type: 'error'; detail: string };

/** Reads the NDJSON answer stream: partial text as it is written, then the validated answer. */
async function askStream(
  id: string,
  question: string,
  onPartial: (text: string) => void,
  signal?: AbortSignal,
): Promise<AskResponse> {
  const response = await fetch(`${BASE}/api/meetings/${id}/ask/stream`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'application/x-ndjson' },
    body: JSON.stringify({ question }),
    signal,
  });
  await ensureOk(response);
  if (!response.body) throw new ApiError(502, 'The answer stream was empty.');
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    const lines = buffer.split('\n');
    buffer = lines.pop() ?? '';
    for (const line of lines) {
      if (!line.trim()) continue;
      const event = JSON.parse(line) as AskStreamEvent;
      if (event.type === 'partial') onPartial(event.text);
      else if (event.type === 'done') return event.response;
      else throw new ApiError(503, event.detail);
    }
  }
  throw new ApiError(502, 'The answer stream ended before the answer was complete.');
}

export interface DecisionTimelineEntry {
  decision_id: string;
  meeting_id: string | null;
  meeting_title: string | null;
  occurred_at: string | null;
  title: string;
  status: string;
  event_type: string;
  start_ms: number | null;
  is_current: boolean;
}

export interface DecisionConflict {
  relationship: string;
  reasoning: string;
  confidence: number;
  is_conflict: boolean;
  prior_decision_id: string;
  prior_meeting_id: string | null;
  prior_meeting_title: string | null;
  prior_claim: string;
  prior_start_ms: number | null;
  new_meeting_id: string | null;
  new_meeting_title: string | null;
  new_claim: string;
  new_start_ms: number | null;
  low_confidence: boolean;
}

export interface ChairItem {
  id: string;
  kind: string;
  text: string;
  owner_id: string | null;
  deadline: string | null;
  confirmed: boolean;
  missing: ('owner' | 'deadline')[];
}
export interface ChairList {
  items: ChairItem[];
  truncated: boolean;
  unconfirmed: number;
  can_close: boolean;
  can_force: boolean;
  closed_at: string | null;
}
export interface AgreedSet {
  set_id: string;
  points: { id?: string; text: Record<string, string> }[];
  expires_at: string | null;
  revoked_at: string | null;
  confirmations: { point_id: string | null; status: string; comment: string | null; guest_name: string; at: string }[];
}

const get = <T>(path: string) => request<T>(path);
const sendJson = <T>(method: string, path: string, body: unknown) =>
  request<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

export const AUDIT_ACTIONS = ['view', 'listen', 'export', 'approve', 'sign'] as const;
export type AuditAction = (typeof AUDIT_ACTIONS)[number];

export interface AuditEntry {
  id: string;
  user_id: string | null;
  actor: string;
  object_type: string;
  object_id: string | null;
  action: AuditAction;
  ip: string | null;
  at: string;
}

export interface GlossaryTerm {
  id: string;
  term: string;
  aliases: string[];
}

export interface Session {
  auth_required: boolean;
  authenticated: boolean;
  teams?: boolean;
  role?: string;
  is_admin?: boolean;
  org_id?: string;
  user_id?: string;
}

export interface MinuteLine {
  text: string;
  detail: string | null;
  evidence_id: string | null;
  start_ms: number | null;
  verification_status: VerificationStatus | null;
}

export interface Minutes {
  meeting_id: string;
  is_board_meeting: boolean;
  sections: Array<{ heading: string; lines: MinuteLine[] }>;
  uncited: MinuteLine[];
  line_count: number;
  cited_line_count: number;
  markdown: string;
  summary: string | null;
  ai_label: string;
  approval: Approval | null;
}

export type ApprovalState = 'draft' | 'in_review' | 'approved' | 'signed';

export interface Approval {
  id: string;
  version: number;
  state: ApprovalState;
  text: string;
  ai_draft: string;
  reviewers: string[];
  approver_name: string | null;
  approved_at: string | null;
}

export interface PrepareRequest {
  attendee_ids: string[];
  project: string | null;
  summarise: boolean;
}

export interface BriefItemOut {
  kind: string;
  text: string;
  detail: string | null;
  owner_name: string | null;
  due_date: string | null;
  overdue: boolean;
  days_overdue: number | null;
  status: string | null;
  meeting_id: string | null;
  meeting_title: string | null;
  evidence_id: string | null;
  start_ms: number | null;
}

export interface BriefOut {
  project: string | null;
  attendee_ids: string[];
  attendee_names: string[];
  open_commitments: BriefItemOut[];
  unresolved_decisions: BriefItemOut[];
  recent_changes: BriefItemOut[];
  last_related_meeting_id: string | null;
  last_related_meeting_title: string | null;
  item_count: number;
  is_empty: boolean;
  notes: string[];
  summary: string | null;
}

export const api = {
  listGlossary: () => get<GlossaryTerm[]>('/api/glossary'),
  addGlossaryTerm: (term: string, aliases: string[]) =>
    sendJson<GlossaryTerm>('POST', '/api/glossary', { term, aliases }),
  updateGlossaryTerm: (id: string, term: string, aliases: string[]) =>
    sendJson<GlossaryTerm>('PUT', `/api/glossary/${encodeURIComponent(id)}`, { term, aliases }),
  deleteGlossaryTerm: (id: string) => request<void>(`/api/glossary/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  getSession: () => get<Session>('/api/session'),
  login: (body: { api_key: string } | { organization: string; email: string; password: string }) =>
    sendJson<void>('POST', '/api/session', body),
  logout: () => request<void>('/api/session', { method: 'DELETE' }),

  listMeetings: () => get<MeetingSummary[]>('/api/meetings'),
  browseMeetings: (
    {
      q,
      sort,
      offset,
      limit,
      status,
    }: { q: string; sort: MeetingSort; offset: number; limit: number; status?: string },
    signal?: AbortSignal,
  ) => {
    const params = new URLSearchParams({ q, sort, offset: String(offset), limit: String(limit) });
    if (status) params.set('status', status);
    return request<MeetingListEntry[]>(`/api/meetings?${params}`, { signal });
  },
  getMeeting: (id: string) => get<MeetingDetail>(`/api/meetings/${id}`),
  renameMeeting: (id: string, title: string) =>
    sendJson<MeetingDetail>('PATCH', `/api/meetings/${id}`, { title }),
  deleteMeeting: (id: string) => request<void>(`/api/meetings/${id}`, { method: 'DELETE' }),
  getIntelligence: (id: string) => get<MeetingIntelligence>(`/api/meetings/${id}/intelligence`),
  getMeetingMemory: (id: string) => get<MeetingMemory>(`/api/meetings/${id}/memory`),
  getTranscript: (id: string) => get<TranscriptSegment[]>(`/api/meetings/${id}/transcript`),
  renameSpeaker: (meetingId: string, orgId: string, speakerId: string, displayLabel: string) =>
    sendJson<{ display_label: string }>(
      'PATCH',
      `/api/meetings/${meetingId}/speakers/${speakerId}?${new URLSearchParams({ org_id: orgId })}`,
      { display_label: displayLabel },
    ),
  audioUrl: (id: string) => `${BASE}/api/meetings/${id}/audio`,
  getDashboard: (periodDays = 90, lang?: string) => {
    const params = new URLSearchParams({ period_days: String(periodDays) });
    if (lang) params.set('lang', lang);
    return get<Dashboard>(`/api/dashboard?${params.toString()}`);
  },
  getPrivacy: () => get<Privacy>('/api/privacy'),
  listAudit: ({
    action,
    objectId,
    offset,
    limit,
  }: {
    action?: AuditAction;
    objectId?: string;
    offset: number;
    limit: number;
  }) => {
    const params = new URLSearchParams({ offset: String(offset), limit: String(limit) });
    if (action) params.set('action', action);
    if (objectId) params.set('object_id', objectId);
    return get<AuditEntry[]>(`/api/audit?${params}`);
  },
  updateRedaction: (enabled: boolean, rules: string[]) =>
    sendJson<RedactionInfo>('PUT', '/api/privacy/redaction', { enabled, rules }),
  listCommitments: (params: Record<string, string> = {}) =>
    get<CommitmentList>(`/api/commitments?${new URLSearchParams(params)}`),
  listLedger: ({ kind = [], ...filters }: LedgerFilters = {}) => {
    const params = new URLSearchParams();
    for (const value of kind) params.append('kind', value);
    for (const [key, value] of Object.entries(filters)) {
      if (value !== undefined) params.set(key, String(value));
    }
    return get<LedgerList>(`/api/ledger?${params}`);
  },
  getMyWork: (owner?: string) =>
    get<MyWork>(`/api/my-work${owner ? `?${new URLSearchParams({ owner })}` : ''}`),
  getPeople: () => get<Pick<MyWorkPerson, 'id' | 'name' | 'is_active'>[]>('/api/people'),
  search: (q: string) => get<SearchHit[]>(`/api/search?${new URLSearchParams({ q })}`),
  getLedgerEvents: (kind: LedgerKind, id: string) =>
    get<LedgerEvent[]>(`/api/ledger/${kind}/${encodeURIComponent(id)}/events`),
  getRecordDetails: (kind: LedgerKind, id: string) =>
    get<RecordDetails>(`/api/ledger/${kind}/${encodeURIComponent(id)}/details`),
  updateLedgerStatus: <K extends LedgerKind>(
    kind: K,
    id: string,
    body: { status: LedgerStatusByKind[K]; reason?: string },
  ) => sendJson<LedgerRecord>('POST', `/api/ledger/${kind}/${encodeURIComponent(id)}/status`, body),
  confirmVague: (kind: LedgerKind, id: string) =>
    sendJson<LedgerRecord>('POST', `/api/ledger/${kind}/${encodeURIComponent(id)}/confirm-vague`, {}),
  supersedeDecision: (id: string, body: { new_id: string; reason?: string }) =>
    sendJson<LedgerRecord>(
      'POST',
      `/api/ledger/decision/${encodeURIComponent(id)}/supersede`,
      body,
    ),
  addDecisionDissent: (id: string, body: { speaker: string; position: string }) =>
    sendJson<LedgerRecord>('POST', `/api/ledger/decision/${encodeURIComponent(id)}/dissent`, body),
  getPersonCommitments: (personId: string) =>
    get<PersonCommitments>(`/api/people/${encodeURIComponent(personId)}/commitments`),
  getDecisionTimeline: (id: string) =>
    get<{ entries: DecisionTimelineEntry[] }>(`/api/decisions/${encodeURIComponent(id)}/timeline`),
  getDecisionConflicts: (id: string) =>
    get<{ conflicts: DecisionConflict[] }>(`/api/decisions/${encodeURIComponent(id)}/conflicts`),
  // Deterministic minutes; `summarise` adds an LLM paragraph written only from them.
  getMinutes: (id: string, summarise: boolean, language: string) =>
    request<Minutes>(
      `/api/meetings/${id}/minutes?${new URLSearchParams({ summarise: String(summarise), language })}`,
      { method: 'POST' },
    ),
  saveMinutesDraft: (id: string, text: string) =>
    sendJson<Approval>('PUT', `/api/meetings/${id}/minutes/draft`, { text }),
  sendForReview: (approvalId: string, reviewers: string[]) =>
    sendJson<Approval>('POST', `/api/approvals/${encodeURIComponent(approvalId)}/review`, {
      reviewers,
    }),
  approveMinutes: (approvalId: string, approverName: string) =>
    sendJson<Approval>('POST', `/api/approvals/${encodeURIComponent(approvalId)}/approve`, {
      approver_name: approverName,
    }),
  signMinutes: (approvalId: string, cmsBase64: string) =>
    sendJson<Approval>('POST', `/api/approvals/${encodeURIComponent(approvalId)}/sign`, {
      cms_base64: cmsBase64,
    }),
  listEntities: () => get<{ id: string; name: string; aliases: string[] }[]>('/api/entities'),
  getChair: (meetingId: string) => get<ChairList>(`/api/meetings/${encodeURIComponent(meetingId)}/chair`),
  closeMeeting: (meetingId: string, force = false) =>
    sendJson<{ meeting_id: string; closed_at: string }>('POST', `/api/meetings/${encodeURIComponent(meetingId)}/close`, { force }),
  reopenMeeting: (meetingId: string) =>
    sendJson<{ meeting_id: string }>('POST', `/api/meetings/${encodeURIComponent(meetingId)}/reopen`, {}),
  confirmChair: (meetingId: string, body: { record_id: string; owner_id?: string; deadline?: string }) =>
    sendJson<ChairItem>('POST', `/api/meetings/${encodeURIComponent(meetingId)}/chair/confirm`, body),
  listAgreedSets: (meetingId: string) =>
    get<{ sets: AgreedSet[]; truncated: boolean }>(`/api/meetings/${encodeURIComponent(meetingId)}/agreed-points`).then(({ sets }) => sets),
  createAgreedSet: (meetingId: string, points: { text: Record<string, string> }[]) =>
    sendJson<{ set_id: string; guest_url: string; expires_at: string | null }>(
      'POST',
      `/api/meetings/${encodeURIComponent(meetingId)}/agreed-points`,
      { points },
    ),
  revokeAgreedSet: (meetingId: string, setId: string) =>
    sendJson<{ set_id: string; revoked_at: string }>(
      'POST',
      `/api/meetings/${encodeURIComponent(meetingId)}/agreed-points/${encodeURIComponent(setId)}/revoke`,
      {},
    ),
  draftFollowup: (meetingId: string, entityId: string, language: string) =>
    sendJson<Approval>('POST', `/api/meetings/${encodeURIComponent(meetingId)}/followup`, {
      entity_id: entityId,
      language,
    }),
  sendFollowup: (approvalId: string, to: string) =>
    sendJson<{ message: string; language: string; sent_at: string; approved_by: string | null }>(
      'POST',
      `/api/followup/${encodeURIComponent(approvalId)}/send`,
      { to },
    ),
  ask: (id: string, question: string) =>
    sendJson<AskResponse>('POST', `/api/meetings/${id}/ask`, { question }),
  askStream,
  copilotThread: (id: string) =>
    request<CopilotTurn[]>(`/api/meetings/${id}/copilot/thread`),
  clearCopilotThread: (id: string) =>
    request<void>(`/api/meetings/${id}/copilot/thread`, { method: 'DELETE' }),
  askOrg: (question: string, answerLanguage: string) =>
    sendJson<OrgAskResponse>('POST', '/api/copilot/ask', {
      question,
      answer_language: answerLanguage,
    }),
  listDocuments: () => get<LibraryDocument[]>('/api/documents'),
  linkDocument: (documentId: string, meetingId: string) =>
    sendJson('POST', `/api/documents/${documentId}/link`, { meeting_id: meetingId }),
  uploadDocument(file: File, title: string, isSensitive: boolean): Promise<LibraryDocument> {
    const form = new FormData();
    form.append('file', file);
    form.append('title', title);
    form.append('is_sensitive', String(isSensitive));
    return request<LibraryDocument>('/api/documents', { method: 'POST', body: form });
  },

  uploadMeeting(
    file: File,
    title: string,
    consentNote: string,
    language: string | null = null,
    stamp?: { uploadId: string; account: { orgId: string; userId: string | null } | null },
  ): Promise<MeetingDetail> {
    const form = new FormData();
    form.append('file', file);
    form.append('title', title);
    form.append('consent_confirmed', 'true');
    if (consentNote.trim()) form.append('consent_note', consentNote.trim());
    if (language) form.append('language', language);
    if (stamp) form.append('client_upload_id', stamp.uploadId);
    if (stamp?.account) {
      form.append('expected_org_id', stamp.account.orgId);
      if (stamp.account.userId) form.append('expected_user_id', stamp.account.userId);
    }
    return request<MeetingDetail>('/api/meetings/upload', { method: 'POST', body: form });
  },
  importTranscript(
    file: File,
    title: string,
    consentNote: string,
    language: string | null = null,
  ): Promise<MeetingDetail> {
    const form = new FormData();
    form.append('file', file);
    form.append('title', title);
    form.append('consent_confirmed', 'true');
    if (consentNote.trim()) form.append('consent_note', consentNote.trim());
    if (language) form.append('language', language);
    return request<MeetingDetail>('/api/meetings/import-transcript', { method: 'POST', body: form });
  },
  prepareBrief: (payload: PrepareRequest) =>
    sendJson<BriefOut>('POST', '/api/meetings/prepare', payload),
};
