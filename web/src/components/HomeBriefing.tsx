import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowRight, ChevronRight, FileText, Loader2, Radio, Upload } from 'lucide-react';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router-dom';
import { ConsentDialog } from '@/components/ConsentDialog';
import { api, type MeetingSummary } from '@/lib/api';
import { formatTimestamp } from '@/lib/playback';
import { useOrgIntelligence } from '@/lib/register';
import { cn } from '@/lib/utils';

const CHIP = 'shrink-0 rounded-full px-2 py-0.5 text-xs font-semibold';
const CARD = 'rounded-2xl bg-card ring-1 ring-border/70';
/**
 * iOS inset grouped list: one rounded group, hairlines between rows inset from
 * the leading edge rather than running full width.
 */
export const INSET_GROUP = cn(
  CARD,
  'overflow-hidden [&>li]:relative',
  "[&>li+li]:before:absolute [&>li+li]:before:inset-x-0 [&>li+li]:before:left-11 [&>li+li]:before:top-0 [&>li+li]:before:border-t [&>li+li]:before:border-border [&>li+li]:before:content-['']",
);
/** Section heading shared by the overview lists. */
export const SECTION_HEADING = 'text-xl font-semibold tracking-tight';
const ATTENTION_PREVIEW = 5;
const CHECK_STATES = new Set(['low_confidence', 'unsupported']);

interface AttentionRow {
  key: string;
  dot: string;
  text: string;
  /** Owner and due date, or why the quote is doubted. */
  detail: string;
  reason: string;
  meetingId: string | null;
  meetingTitle: string | null;
  startMs: number | null;
}

function useAttentionRows(periodDays: number): { rows: AttentionRow[]; isLoading: boolean } {
  const { t, i18n } = useTranslation();
  const overdue = useQuery({
    queryKey: ['commitments', { overdue: 'true' }],
    queryFn: () => api.listCommitments({ overdue: 'true' }),
  });
  const org = useOrgIntelligence(periodDays);

  const overdueRows: AttentionRow[] = (overdue.data?.items ?? []).map((item) => ({
    key: `c-${item.id}`,
    dot: 'bg-destructive',
    reason: item.days_overdue
      ? t('commitments.overdueBy', { days: item.days_overdue })
      : t('home.overdue'),
    text: item.text,
    detail: [
      item.owner_name,
      item.due_date &&
        t('home.due', { date: new Date(item.due_date).toLocaleDateString(i18n.language) }),
    ]
      .filter(Boolean)
      .join(' · '),
    meetingId: item.meeting_id,
    meetingTitle: item.meeting_title,
    startMs: item.start_ms,
  }));

  // Every extracted kind can carry a weak quote; the verifier flags them all the same way.
  const checkRows: AttentionRow[] = org.intelligence.flatMap(({ meeting, data }) =>
    [...data.decisions, ...data.action_items, ...data.risks, ...data.commitments]
      .filter((item) => CHECK_STATES.has(item.verification_status))
      .map((item) => ({
        key: `q-${item.id}`,
        dot: 'bg-warn',
        reason: t('home.checkQuote'),
        text: item.title,
        detail: t(
          item.verification_status === 'unsupported' ? 'status.unsupportedHint' : 'home.checkHint',
        ),
        meetingId: meeting.id,
        meetingTitle: meeting.title,
        startMs: item.source_start_ms,
      })),
  );

  return { rows: [...overdueRows, ...checkRows], isLoading: overdue.isLoading || org.isLoading };
}

/** Overdue follow-ups and claims the verifier doubts, in one list; each row opens its source. */
export function NeedsAttention({ periodDays }: { periodDays: number }) {
  const { t } = useTranslation();
  const { rows, isLoading } = useAttentionRows(periodDays);
  const [expanded, setExpanded] = useState(false);
  const shown = expanded ? rows : rows.slice(0, ATTENTION_PREVIEW);

  return (
    <section aria-labelledby="attention-heading" data-testid="needs-attention" className="mt-12">
      <div className="flex items-center justify-between gap-3">
        <h2 id="attention-heading" className={SECTION_HEADING}>
          {t('home.needsAttention')}
        </h2>
        {rows.length > ATTENTION_PREVIEW && (
          <button
            type="button"
            aria-expanded={expanded}
            onClick={() => setExpanded((value) => !value)}
            className="-mr-3 min-h-11 rounded-full px-3 text-sm font-medium text-link transition-colors duration-200 hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {expanded ? t('dashboard.showFewer') : t('dashboard.viewAll', { count: rows.length })}
          </button>
        )}
      </div>
      {isLoading ? (
        <div className={cn(CARD, 'mt-3 h-24 animate-pulse')} />
      ) : rows.length === 0 ? (
        <p className="mt-3 text-sm text-muted-foreground">{t('home.allClear')}</p>
      ) : (
        <ul className={cn(INSET_GROUP, 'mt-3')}>
          {shown.map((row) => (
            <li key={row.key} data-testid="attention-row">
              <Link
                to={row.meetingId ? `/meetings/${row.meetingId}` : '/follow-ups?overdue=true'}
                className="group flex min-h-[52px] items-center gap-3 px-4 py-3 transition-colors duration-200 ease-[cubic-bezier(.2,.8,.2,1)] hover:bg-muted/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring motion-reduce:transition-none"
              >
                <span
                  aria-hidden="true"
                  className={cn('mx-1.5 size-2 shrink-0 rounded-full', row.dot)}
                />
                <div className="min-w-0 flex-1">
                  {/* Item text is meeting content, never translated. */}
                  <p className="text-[15px] font-medium">{row.text}</p>
                  <p className="mt-0.5 text-sm text-muted-foreground">
                    {[row.meetingTitle, row.reason].filter(Boolean).join(' · ')}
                  </p>
                  {row.detail && (
                    <p className="mt-0.5 text-xs text-muted-foreground">{row.detail}</p>
                  )}
                </div>
                {row.startMs !== null && (
                  <span className="shrink-0 font-mono text-xs tabular-nums text-muted-foreground">
                    {formatTimestamp(row.startMs)}
                  </span>
                )}
                <ChevronRight
                  aria-hidden="true"
                  className="size-4 shrink-0 text-muted-foreground transition-transform duration-150 group-hover:translate-x-0.5 motion-reduce:transform-none motion-reduce:transition-none"
                />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function durationLabel(meeting: MeetingSummary): string | null {
  const seconds = meeting.audio_duration_seconds;
  return seconds ? formatTimestamp(seconds * 1000) : null;
}

const STATUS_TONE: Record<string, string> = {
  completed: 'bg-good-tint text-good',
  failed: 'bg-destructive/10 text-destructive',
};

export function RecentMeetings({ meetings }: { meetings: MeetingSummary[] }) {
  const { t, i18n } = useTranslation();
  const recent = [...meetings]
    .sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? ''))
    .slice(0, 4);

  return (
    <section aria-labelledby="recent-heading" data-testid="recent-meetings">
      <div className="flex items-center justify-between">
        <h2 id="recent-heading" className={SECTION_HEADING}>
          {t('home.recentMeetings')}
        </h2>
        <Link
          to="/meetings"
          className="-mr-3 inline-flex min-h-11 items-center rounded-full px-3 text-sm font-medium text-link transition-colors duration-200 hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {t('home.allMeetings')}
        </Link>
      </div>
      <ul className={cn(INSET_GROUP, 'mt-3')}>
        {recent.map((meeting) => (
          <li key={meeting.id}>
            <Link
              to={`/meetings/${meeting.id}`}
              className="flex min-h-[52px] items-center gap-3 px-4 py-3 transition-colors duration-200 hover:bg-muted/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
            >
              <span
                className={cn(
                  CHIP,
                  STATUS_TONE[meeting.status] ?? 'bg-muted text-muted-foreground',
                )}
              >
                {t(`status.${meeting.status}`, meeting.status)}
              </span>
              <span className="min-w-0 flex-1 truncate text-sm font-medium">{meeting.title}</span>
              <span className="hidden shrink-0 font-mono text-xs text-muted-foreground sm:inline">
                {[
                  meeting.created_at &&
                    new Date(meeting.created_at).toLocaleDateString(i18n.language),
                  durationLabel(meeting),
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function UpcomingBrief() {
  const { t } = useTranslation();
  return (
    <section aria-labelledby="upcoming-heading" className={cn(CARD, 'p-6')}>
      <h2 id="upcoming-heading" className="text-base font-semibold">
        {t('home.upcoming')}
      </h2>
      <p className="mt-1 text-sm text-muted-foreground">{t('home.briefHint')}</p>
      <Link
        to="/brief"
        data-testid="home-prepare-brief"
        className="mt-3 inline-flex items-center gap-1.5 text-sm font-medium text-link underline-offset-2 hover:underline"
      >
        {t('home.prepareBrief')}
        <ArrowRight aria-hidden="true" className="size-4" />
      </Link>
    </section>
  );
}

const FIRST_ACTIONS = [
  { to: '/live', icon: Radio, key: 'live' },
  { to: '/library', icon: FileText, key: 'library' },
] as const;

/** First run: nothing recorded yet, so put upload front and centre alongside the other ways in. */
export function EmptyWorkspace() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const upload = useMutation({
    mutationFn: ({
      file,
      title,
      note,
      language,
    }: {
      file: File;
      title: string;
      note: string;
      language: string | null;
    }) => api.uploadMeeting(file, title, note, language),
    onSuccess: async (meeting) => {
      setUploadError(null);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['meetings'] }),
        queryClient.invalidateQueries({ queryKey: ['dashboard'] }),
      ]);
      navigate(`/meetings/${meeting.id}`);
    },
    onError: (error) =>
      setUploadError(error instanceof Error ? error.message : t('common.unknownError')),
  });

  return (
    <section data-testid="empty-workspace" className="mt-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="font-display text-lg font-semibold">{t('home.emptyTitle')}</h2>
          <p className="mt-1 text-sm text-muted-foreground">{t('home.emptyHint')}</p>
        </div>
        <div>
          <input
            ref={fileRef}
            type="file"
            aria-label={t('home.first.upload')}
            tabIndex={-1}
            accept="audio/*,.wav,.mp3,.m4a,.ogg,.flac,.webm"
            className="sr-only"
            data-testid="empty-upload-input"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) setPendingFile(file);
              event.target.value = '';
            }}
          />
          <button
            type="button"
            data-testid="empty-upload-cta"
            disabled={upload.isPending}
            onClick={() => fileRef.current?.click()}
            className="inline-flex min-h-11 items-center gap-2 rounded-full bg-primary px-5 text-sm font-semibold text-primary-foreground transition-opacity duration-150 hover:opacity-90 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
          >
            {upload.isPending ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <Upload aria-hidden="true" className="size-4" />
            )}
            {t('home.first.upload')}
          </button>
        </div>
      </div>

      {uploadError && (
        <p role="alert" className="mt-3 text-sm text-destructive">
          {uploadError}
        </p>
      )}

      <ul className="mt-4 grid gap-3 sm:grid-cols-3">
        <li>
          <button
            type="button"
            onClick={() => fileRef.current?.click()}
            className={cn(
              CARD,
              'flex h-full w-full flex-col gap-2 p-6 text-left hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
            )}
          >
            <Upload aria-hidden="true" className="size-5 text-muted-foreground" />
            <span className="text-sm font-semibold">{t('home.first.upload')}</span>
            <span className="text-xs text-muted-foreground">{t('home.first.uploadHint')}</span>
          </button>
        </li>
        {FIRST_ACTIONS.map(({ to, icon: Icon, key }) => (
          <li key={key}>
            <Link
              to={to}
              className={cn(
                CARD,
                'flex h-full flex-col gap-2 p-6 hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
              )}
            >
              <Icon aria-hidden="true" className="size-5 text-muted-foreground" />
              <span className="text-sm font-semibold">{t(`home.first.${key}`)}</span>
              <span className="text-xs text-muted-foreground">{t(`home.first.${key}Hint`)}</span>
            </Link>
          </li>
        ))}
      </ul>

      <ConsentDialog
        file={pendingFile}
        onCancel={() => setPendingFile(null)}
        onConfirm={(file, title, note, language) => {
          setPendingFile(null);
          upload.mutate({ file, title, note, language });
        }}
      />
    </section>
  );
}
