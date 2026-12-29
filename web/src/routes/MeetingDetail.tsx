import { useQuery } from '@tanstack/react-query';
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  FileText,
  Loader2,
  PanelRight,
  Share,
  Sparkles,
} from 'lucide-react';
import {
  type MouseEvent,
  type ReactNode,
  type RefObject,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useParams } from 'react-router-dom';
import { Breadcrumb } from '@/components/Breadcrumb';
import { AgreedPoints } from '@/components/AgreedPoints';
import { ChairPanel } from '@/components/ChairPanel';
import { CitationTime } from '@/components/CitationTime';
import { FollowUpLetter } from '@/components/FollowUpLetter';
import { ItemCard, type ItemKind } from '@/components/ItemCard';
import { GLASS, MeetingRecordActions } from '@/components/MeetingRecordActions';
import { MeetingRecordPane, useRecordPane } from '@/components/MeetingRecordPane';
import { NegotiationPanel } from '@/components/NegotiationPanel';
import { PlayerBar } from '@/components/PlayerBar';
import { RecordInspector } from '@/components/RecordInspector';
import { MINUTES_LANGUAGES, MinutesDialog, SummaryPanel } from '@/components/SummaryPanel';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { toast } from '@/components/ui/use-toast';
import { languageName } from '@/i18n';
import {
  ApiError,
  api,
  type ExtractedItem,
  type MeetingDetail as MeetingData,
  type MeetingIntelligence,
  type PriorCommitmentMatch,
  type Topic,
  type TranscriptSegment,
} from '@/lib/api';
import { formatTimestamp, usePlayback } from '@/lib/playback';
import { liveApi } from '@/lib/live';
import { useSession } from '@/lib/session';
import { utc } from '@/lib/time';
import { cn } from '@/lib/utils';

const isNotFound = (error: unknown) => error instanceof ApiError && error.status === 404;

function StateCard({
  icon,
  title,
  detail,
  testId,
  children,
}: {
  icon?: ReactNode;
  title: string;
  detail?: string | null;
  testId: string;
  children?: ReactNode;
}) {
  return (
    <section
      data-testid={testId}
      aria-live="polite"
      className="mx-4 mt-16 flex max-w-md flex-col items-center gap-3 rounded-lg border border-border bg-card p-8 text-center sm:mx-auto"
    >
      {icon}
      <h2 className="font-display text-lg font-bold">{title}</h2>
      {detail && <p className="text-sm text-muted-foreground">{detail}</p>}
      {children}
    </section>
  );
}

function ItemList({
  items,
  kind,
  selectedId,
  memoryByItem,
  onSelect,
  onSeek,
}: {
  items: ExtractedItem[];
  kind: ItemKind;
  selectedId: string | null;
  memoryByItem?: Map<string, PriorCommitmentMatch[]>;
  onSelect: (item: ExtractedItem, kind: ItemKind, trigger: HTMLButtonElement) => void;
  onSeek: (ms: number) => void;
}) {
  const { t } = useTranslation();
  if (!items.length) {
    return <p className="text-sm text-muted-foreground">{t('intelligence.empty')}</p>;
  }
  return (
    <div className="space-y-3">
      {items.map((item) => (
        <ItemCard
          key={item.id}
          item={item}
          kind={kind}
          isSelected={selectedId === item.id}
          priorMatches={kind === 'commitment' ? memoryByItem?.get(item.id) : undefined}
          onSelect={(event) => onSelect(item, kind, event.currentTarget)}
          onSeek={onSeek}
        />
      ))}
    </div>
  );
}

const EMPTY_ITEMS: ExtractedItem[] = [];
// Distance below the scroller top at which a section counts as current (sticky bar height + slack).
const SPY_OFFSET = 160;
const SPY_PAUSE_MS = 700;
const EMPTY_TRANSCRIPT: TranscriptSegment[] = [];
const ITEMS = [
  ['decisions', 'decision', 'decisions'],
  ['actions', 'action', 'action_items'],
  ['risks', 'risk', 'risks'],
  ['commitments', 'commitment', 'commitments'],
] as const;

// Backend statuses map onto four steps; there is no "verifying" status to show.
const PIPELINE_STEPS = ['uploaded', 'transcribing', 'extracting', 'ready'] as const;
const STEP_FOR_STATUS: Record<string, (typeof PIPELINE_STEPS)[number]> = {
  queued: 'uploaded',
  processing: 'transcribing',
  failed: 'transcribing',
  analyzing: 'extracting',
  completed: 'ready',
};

function PipelineSteps({ status }: { status: string }) {
  const { t } = useTranslation();
  const active = STEP_FOR_STATUS[status] ?? 'uploaded';

  return (
    <ol className="flex flex-wrap justify-center gap-2" aria-label={t('record.pipeline')}>
      {PIPELINE_STEPS.map((step) => (
        <li
          key={step}
          data-testid="pipeline-step"
          aria-current={step === active ? 'step' : undefined}
          className={cn(
            'rounded-md bg-muted px-2 py-1 text-xs text-muted-foreground',
            step === active &&
              (status === 'failed'
                ? 'bg-destructive/10 text-destructive'
                : 'bg-accent font-medium text-accent-foreground'),
          )}
        >
          {t(`record.step.${step}`)}
        </li>
      ))}
    </ol>
  );
}

function PipelineState({ meeting }: { meeting: MeetingData }) {
  const { t } = useTranslation();
  const failed = meeting.status === 'failed';
  return (
    <StateCard
      testId={failed ? 'state-failed' : 'state-processing'}
      title={t(failed ? 'meetings.failedTitle' : 'meetings.processingTitle')}
      detail={t(failed ? 'record.transcriptionFix' : 'meetings.processingDetail')}
    >
      <PipelineSteps status={meeting.status} />
      {failed && (
        <>
          {meeting.processing_error && (
            <details className="w-full text-sm text-muted-foreground">
              <summary className="cursor-pointer">{t('common.details')}</summary>
              <p className="mt-1 wrap-anywhere">{meeting.processing_error}</p>
            </details>
          )}
          <BackToMeetings />
        </>
      )}
    </StateCard>
  );
}

function BackToMeetings() {
  const { t } = useTranslation();
  return (
    <Link
      to="/meetings"
      className="rounded-sm text-sm font-medium text-link hover:underline focus-visible:outline-2 focus-visible:outline-ring"
    >
      {t('meetings.backToList')}
    </Link>
  );
}

function ExtractionStatus({ meeting }: { meeting: MeetingData }) {
  const { t } = useTranslation();
  if (meeting.status === 'analyzing') {
    return (
      <div
        data-testid="extraction-running"
        aria-live="polite"
        className="mt-4 block space-y-2 rounded-md border border-border bg-card p-3 text-sm"
      >
        <PipelineSteps status={meeting.status} />
        <p className="text-muted-foreground">{t('meetings.analyzingDetail')}</p>
      </div>
    );
  }
  if (!meeting.processing_error) return null;
  return (
    <div
      data-testid="extraction-warning"
      className="mt-4 flex items-start gap-2 rounded-md border border-warn/40 bg-warn-tint p-3 text-sm"
    >
      <AlertTriangle aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warn" />
      <div className="min-w-0">
        <p className="font-medium">{t('meetings.extractionIncomplete')}</p>
        <p className="text-muted-foreground">{t('meetings.extractionIncompleteHint')}</p>
        <details className="mt-1 text-xs text-muted-foreground">
          <summary className="cursor-pointer">{t('common.details')}</summary>
          <p className="mt-1 wrap-anywhere">{meeting.processing_error}</p>
        </details>
      </div>
    </div>
  );
}

const EASE = 'duration-200 ease-[cubic-bezier(.2,.8,.2,1)] motion-reduce:transition-none';
const CAPSULE = cn('h-11 px-4 hover:bg-background/90', GLASS);

function MetaItem({
  label,
  showLabel = false,
  children,
  testId,
}: {
  label: string;
  showLabel?: boolean;
  children: ReactNode;
  testId?: string;
}) {
  return (
    <div className="flex items-baseline gap-1 not-first:before:mr-2 not-first:before:text-muted-foreground/50 not-first:before:content-['·']">
      <dt className={showLabel ? undefined : 'sr-only'}>{label}</dt>
      <dd data-testid={testId}>{children}</dd>
    </div>
  );
}

function RecordHeader({
  data,
  segments,
  transcriptLoaded,
  hasSidebar,
  titleRef,
  className,
  children,
}: {
  data: MeetingData;
  segments: TranscriptSegment[];
  transcriptLoaded: boolean;
  hasSidebar: boolean;
  titleRef: RefObject<HTMLHeadingElement>;
  className?: string;
  children: ReactNode;
}) {
  const { t, i18n } = useTranslation();
  const speakerCount = new Set(
    segments
      .filter((segment) => segment.speaker_label)
      .map((segment) => segment.speaker_id ?? segment.speaker_label),
  ).size;
  const isProcessed = data.status === 'completed';

  return (
    <header className={cn('pt-2', className)}>
      <Breadcrumb
        items={[{ label: t('nav.meetings'), to: '/meetings' }, { label: data.title }]}
        className={cn(!hasSidebar && 'pl-9')}
      />
      <h1
        ref={titleRef}
        className="mt-3 wrap-anywhere text-[28px] font-bold leading-tight tracking-tight sm:text-[34px]"
        data-testid="meeting-title"
      >
        {data.title}
      </h1>
      <dl className="mt-2 flex flex-wrap items-baseline gap-x-2 gap-y-1 text-[15px] text-muted-foreground">
        <MetaItem label={t('meetings.recorded')}>
          {data.created_at
            ? utc(data.created_at).toLocaleDateString(i18n.language, { dateStyle: 'long' })
            : '—'}
        </MetaItem>
        <MetaItem label={t('meetings.duration')} testId="meeting-duration">
          <span className="font-mono text-sm tabular-nums">
            {formatTimestamp((data.audio_duration_seconds ?? 0) * 1000)}
          </span>
        </MetaItem>
        <MetaItem label={t('meetings.speakers')} showLabel={transcriptLoaded && !speakerCount}>
          {!transcriptLoaded
            ? '—'
            : speakerCount
              ? t('record.speakerCount', { count: speakerCount })
              : t('meetings.notSeparated')}
        </MetaItem>
        <MetaItem label={t('record.status')}>
          <span
            data-testid="meeting-status"
            className={cn(
              'inline-flex items-center gap-1 font-medium',
              isProcessed ? 'text-good' : 'text-muted-foreground',
            )}
          >
            {isProcessed ? (
              <CheckCircle2 aria-hidden="true" className="size-3.5 self-center" />
            ) : (
              <Loader2 aria-hidden="true" className="size-3.5 self-center animate-spin" />
            )}
            {t(isProcessed ? 'record.processed' : 'status.analyzing')}
          </span>
          {data.closed_at && (
            <Badge variant="secondary" className="ml-2" data-testid="meeting-closed-badge">
              {t('closed.badge')}
            </Badge>
          )}
        </MetaItem>
        {data.language && (
          <MetaItem label={t('consent.languageLabel')}>
            {languageName(data.language, i18n.language)}
          </MetaItem>
        )}
      </dl>
      <div className="mt-5 flex flex-wrap items-center gap-2">{children}</div>
      <ExtractionStatus meeting={data} />
    </header>
  );
}

type RecordSection = {
  id: string;
  label: string;
  count?: number;
  content: ReactNode;
};

/** iOS-style segmented control: a glass track with a solid thumb that slides to the section in view. */
function RecordTabs({ sections, active }: { sections: RecordSection[]; active: string }) {
  const { t } = useTranslation();
  const links = useRef(new Map<string, HTMLAnchorElement>());
  const [thumb, setThumb] = useState<{ left: number; width: number } | null>(null);
  const layoutKey = sections.map(({ id, label, count }) => `${id}${label}${count}`).join();

  // biome-ignore lint/correctness/useExhaustiveDependencies: labels and counts change segment widths.
  useLayoutEffect(() => {
    const measure = () => {
      const link = links.current.get(active);
      if (!link) return;
      setThumb({ left: link.offsetLeft, width: link.offsetWidth });
      link.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    };
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [active, layoutKey]);

  return (
    <nav
      aria-label={t('record.sections')}
      data-testid="record-outline"
      className={cn(
        'pointer-events-auto relative flex min-w-0 max-w-full overflow-x-auto rounded-full p-1 [scrollbar-width:none] sm:w-fit',
        GLASS,
      )}
    >
      {thumb && (
        <span
          aria-hidden="true"
          className={cn(
            'absolute inset-y-1 rounded-full bg-card shadow-sm ring-1 ring-border/60 transition-[left,width]',
            EASE,
          )}
          style={{ left: thumb.left, width: thumb.width }}
        />
      )}
      {sections.map(({ id, label, count }) => {
        const selected = id === active;
        return (
          <a
            key={id}
            ref={(node) => {
              if (node) links.current.set(id, node);
              else links.current.delete(id);
            }}
            href={`#${id}`}
            aria-current={selected ? 'location' : undefined}
            data-state={selected ? 'active' : 'inactive'}
            data-testid={`tab-${id}`}
            className={cn(
              'relative flex min-h-9 shrink-0 items-center whitespace-nowrap gap-1 rounded-full px-2.5 py-1.5 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring sm:gap-1.5 sm:px-3.5 sm:text-sm',
              EASE,
              selected && 'text-foreground',
            )}
          >
            <span>{label}</span>
            {count !== undefined && (
              <span className="font-mono text-xs tabular-nums text-muted-foreground">{count}</span>
            )}
          </a>
        );
      })}
    </nav>
  );
}

function TopicsList({ topics }: { topics: Topic[] }) {
  const { t } = useTranslation();
  if (!topics.length)
    return <p className="text-sm text-muted-foreground">{t('intelligence.empty')}</p>;

  return (
    <ul className="space-y-2">
      {topics.map((topic) => (
        <li
          key={topic.id}
          className="flex items-center justify-between gap-3 rounded-md border border-border bg-card px-3 py-1"
        >
          <span className="min-w-0 wrap-anywhere text-sm">{topic.label}</span>
          {topic.start_ms !== null && <CitationTime ms={topic.start_ms} className="shrink-0" />}
        </li>
      ))}
    </ul>
  );
}

function useRecordSections({
  data,
  intel,
  isBoard,
  language,
  negotiationCount,
  listProps,
}: {
  data: MeetingData;
  intel: MeetingIntelligence | undefined;
  isBoard: boolean;
  language: string;
  negotiationCount: number;
  listProps: Pick<
    Parameters<typeof ItemList>[0],
    'selectedId' | 'memoryByItem' | 'onSelect' | 'onSeek'
  >;
}): RecordSection[] {
  const { t } = useTranslation();
  const sections: RecordSection[] = [
    {
      id: 'summary',
      label: t('tabs.summary'),
      content:
        data.status === 'completed' ? (
          <SummaryPanel
            key={language}
            meetingId={data.id}
            savedSummary={data.summary}
            language={language}
          />
        ) : (
          <p className="text-sm text-muted-foreground">{t('meetings.analyzingTitle')}</p>
        ),
    },
    ...ITEMS.filter(([id, , key]) => id !== 'commitments' || intel?.[key].length).map(
      ([id, kind, key]) => ({
        id,
        label: t(`tabs.${id}`),
        count: intel?.[key].length,
        content: <ItemList items={intel?.[key] ?? EMPTY_ITEMS} kind={kind} {...listProps} />,
      }),
    ),
  ];
  if (data.status === 'completed') {
    sections.push({
      id: 'followupLetter',
      label: t('followupLetter.title'),
      content: <FollowUpLetter meetingId={data.id} language={language} />,
    });
    sections.push({
      id: 'chair',
      label: t('chair.title'),
      content: <ChairPanel meetingId={data.id} />,
    });
    sections.push({
      id: 'agreedStaff',
      label: t('agreedStaff.title'),
      content: <AgreedPoints meetingId={data.id} language={language} />,
    });
  }
  // Negotiation ledger is staff-only and shown only when entries exist.
  if (negotiationCount > 0) {
    sections.push({
      id: 'negotiation',
      label: t('negotiation.title'),
      count: negotiationCount,
      content: <NegotiationPanel meetingId={data.id} />,
    });
  }
  // Commitments and topics appear only when the record has them.
  if (intel?.topics.length) {
    sections.push({
      id: 'topics',
      label: t('intelligence.topics'),
      count: intel.topics.length,
      content: <TopicsList topics={intel.topics} />,
    });
  }

  if (isBoard) {
    // shortcut: the API stores formal motions as decisions and dissent/financial implications as risks; use structured fields when exposed
    const motions = (intel?.decisions ?? []).filter((item) =>
      ['agreed', 'rejected', 'withdrawn', 'deferred'].includes(item.status ?? ''),
    );
    const boardNotes = (intel?.risks ?? []).filter(
      (item) => item.title.startsWith('Dissent recorded — ') || item.title.startsWith('Financial '),
    );
    sections.unshift({
      id: 'resolutions',
      label: t('record.resolutions'),
      count: motions.length,
      content: (
        <div className="space-y-3">
          <ItemList items={motions} kind="decision" {...listProps} />
          {boardNotes.length > 0 && <ItemList items={boardNotes} kind="risk" {...listProps} />}
        </div>
      ),
    });
  }
  return sections;
}

function MeetingRecord({
  data,
  intel,
  segments,
  transcriptLoaded,
  showOutline,
}: {
  data: MeetingData;
  intel: MeetingIntelligence | undefined;
  segments: TranscriptSegment[];
  transcriptLoaded: boolean;
  showOutline: boolean;
}) {
  const { t, i18n } = useTranslation();
  const [chosenLanguage, setLanguage] = useState<string>();
  const locale = chosenLanguage ?? i18n.language.split('-')[0];
  const language = MINUTES_LANGUAGES.has(locale) ? locale : 'en';
  const [isMinutesOpen, setMinutesOpen] = useState(false);
  const [selection, setSelection] = useState<{
    item: ExtractedItem;
    kind: ItemKind;
    trigger: HTMLButtonElement;
  } | null>(null);
  const pane = useRecordPane();
  const location = useLocation();
  const transcriptButton = useRef<HTMLButtonElement>(null);
  const askButton = useRef<HTMLButtonElement>(null);
  const seekToEvidence = (ms: number) => {
    usePlayback.getState().seek(ms);
    pane.setMode('transcript');
  };

  useEffect(() => {
    if (
      !intel ||
      (!location.hash.startsWith('#item-action-') &&
        !location.hash.startsWith('#item-commitment-'))
    )
      return;
    const card = document.getElementById(location.hash.slice(1));
    card?.scrollIntoView({ block: 'center' });
    card?.querySelector<HTMLButtonElement>('[data-testid="item-inspect"]')?.focus({
      preventScroll: true,
    });
  }, [intel, location]);

  const meetingMemory = useQuery({
    queryKey: ['meeting-memory', data.id],
    queryFn: () => api.getMeetingMemory(data.id),
    enabled: data.status === 'completed' && Boolean(intel?.commitments.length),
    staleTime: 60_000,
  });
  const memoryByItem = useMemo(() => {
    const grouped = new Map<string, PriorCommitmentMatch[]>();
    for (const match of meetingMemory.data?.items ?? []) {
      const list = grouped.get(match.record_id) ?? [];
      list.push(match);
      grouped.set(match.record_id, list);
    }
    return grouped;
  }, [meetingMemory.data]);

  const { canWrite } = useSession();
  const negotiation = useQuery({
    queryKey: ['negotiation', data.id],
    queryFn: () => liveApi.negotiation(data.id),
    enabled: canWrite,
    retry: (count, error) => !(error instanceof ApiError && error.status === 403) && count < 3,
  });
  const negotiationCount =
    canWrite && !negotiation.isError ? (negotiation.data?.items.length ?? 0) : 0;
  const minutes = useQuery({
    queryKey: ['minutes', data.id],
    queryFn: () => api.getMinutes(data.id, false, 'en'),
    enabled: data.status === 'completed' && (isMinutesOpen || Boolean(data.template_id)),
    staleTime: 60_000,
  });
  const sections = useRecordSections({
    data,
    intel,
    isBoard: Boolean(minutes.data?.is_board_meeting),
    language,
    negotiationCount,
    listProps: {
      selectedId: selection?.item.id ?? null,
      memoryByItem,
      onSelect: (item, kind, trigger) => setSelection({ item, kind, trigger }),
      onSeek: seekToEvidence,
    },
  });

  const citations = useMemo(() => {
    if (!intel) return [];
    return ITEMS.flatMap(([, , key]) => intel[key]).flatMap((item) =>
      item.source_start_ms === null
        ? []
        : [
            {
              id: item.id,
              startMs: item.source_start_ms,
              endMs: item.source_end_ms ?? item.source_start_ms + 1000,
            },
          ],
    );
  }, [intel]);

  const scroller = useRef<HTMLDivElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const [active, setActive] = useState(() => window.location.hash.slice(1) || 'summary');
  const [isCollapsed, setCollapsed] = useState(false);
  const spyPausedUntil = useRef(0);
  const activeId = sections.some((section) => section.id === active) ? active : sections[0].id;

  // Scroll-spy: the section whose top has passed under the sticky bar is the current one.
  const onScroll = () => {
    const root = scroller.current;
    if (!root) return;
    const top = root.getBoundingClientRect().top;
    setCollapsed((titleRef.current?.getBoundingClientRect().bottom ?? top + 1) < top + 8);
    if (Date.now() < spyPausedUntil.current) return;
    const atEnd = root.scrollTop + root.clientHeight >= root.scrollHeight - 4;
    let current = sections[0].id;
    for (const { id } of sections) {
      const node = document.getElementById(id);
      if (node && node.getBoundingClientRect().top <= top + SPY_OFFSET) current = id;
    }
    setActive(atEnd ? sections[sections.length - 1].id : current);
  };

  const share = async () => {
    try {
      await navigator.clipboard.writeText(`${window.location.origin}${window.location.pathname}`);
      toast({ title: t('record.linkCopied') });
    } catch {
      toast({ title: t('record.linkCopyFailed'), variant: 'destructive' });
    }
  };
  const askOpen = !pane.isHidden && pane.mode === 'ask';
  const hideOnNarrowAsk = askOpen && 'max-lg:hidden';
  const askProps = {
    'aria-controls': 'record-pane',
    'aria-expanded': askOpen,
    onClick: () => pane.open('ask'),
  };

  return (
    <div className="relative flex h-full flex-col" data-testid="meeting-detail">
      <div className="relative flex min-h-0 flex-1">
        <div
          ref={scroller}
          onScroll={onScroll}
          className="min-w-0 flex-1 overflow-y-auto motion-safe:scroll-smooth"
          data-testid="record-scroll"
        >
          <article className="mx-auto min-w-0 max-w-6xl px-4 pt-5 pb-32 sm:px-8">
            <RecordHeader
              data={data}
              segments={segments}
              transcriptLoaded={transcriptLoaded}
              hasSidebar={showOutline}
              titleRef={titleRef}
              className={cn(hideOnNarrowAsk)}
            >
              {data.status === 'completed' && (
                <MinutesDialog
                  title={data.title}
                  minutes={minutes.data}
                  hasError={minutes.isError}
                  isOpen={isMinutesOpen}
                  onOpenChange={setMinutesOpen}
                  language={language}
                  onLanguageChange={setLanguage}
                />
              )}
              <Button
                ref={askButton}
                type="button"
                variant="ghost"
                className={CAPSULE}
                data-testid="open-ask"
                {...askProps}
              >
                <Sparkles aria-hidden="true" />
                {t('nav.copilot')}
              </Button>
              <Button type="button" variant="ghost" className={CAPSULE} onClick={share}>
                <Share aria-hidden="true" />
                {t('record.share')}
              </Button>
              <Button
                ref={transcriptButton}
                type="button"
                variant="ghost"
                className={CAPSULE}
                aria-controls="record-pane"
                aria-expanded={!pane.isHidden && pane.mode === 'transcript'}
                aria-keyshortcuts="T"
                onClick={() => pane.open('transcript')}
              >
                <PanelRight aria-hidden="true" />
                {t('tabs.transcript')}
              </Button>
              <MeetingRecordActions meeting={data} />
            </RecordHeader>

            {/* Sticky chrome: the compact title bar fades in once the large title scrolls away. */}
            <div
              className={cn(
                'pointer-events-none sticky top-0 z-10 -mx-4 -mt-14 px-4 pb-3 transition-[background-color,box-shadow] sm:-mx-8 sm:px-8',
                EASE,
                isCollapsed &&
                  'border-b border-border/60 bg-background/70 shadow-sm shadow-foreground/5 backdrop-blur-xl backdrop-saturate-150 supports-[not(backdrop-filter:blur(1px))]:bg-background',
                hideOnNarrowAsk,
              )}
            >
              <div
                className={cn(
                  'flex h-14 items-center gap-2 transition-[opacity,visibility]',
                  EASE,
                  // invisible also drops the copies from the tab order and accessibility tree.
                  isCollapsed ? 'pointer-events-auto opacity-100' : 'invisible opacity-0',
                )}
              >
                <p className="min-w-0 flex-1 truncate text-[15px] font-semibold">{data.title}</p>
                {data.status === 'completed' && (
                  <Button
                    type="button"
                    size="icon"
                    className="size-11"
                    aria-label={t('record.exportMinutes')}
                    onClick={() => setMinutesOpen(true)}
                  >
                    <FileText aria-hidden="true" />
                  </Button>
                )}
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className={cn(CAPSULE, 'w-11 px-0')}
                  aria-label={t('nav.copilot')}
                  {...askProps}
                >
                  <Sparkles aria-hidden="true" />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className={cn(CAPSULE, 'w-11 px-0')}
                  aria-label={t('record.share')}
                  onClick={share}
                >
                  <Share aria-hidden="true" />
                </Button>
              </div>
              <div
                className="min-w-0 max-w-full pt-2"
                onClickCapture={pauseSpy(spyPausedUntil, setActive)}
              >
                <RecordTabs sections={sections} active={activeId} />
              </div>
            </div>

            <div className="lg:flex lg:items-start lg:gap-8">
              <div className={cn('min-w-0 flex-1', hideOnNarrowAsk)}>
                {sections.map(({ id, label, count, content }) => (
                  <section
                    key={id}
                    id={id}
                    aria-labelledby={`record-heading-${id}`}
                    className="scroll-mt-36 space-y-3 pt-7"
                  >
                    <h2
                      id={`record-heading-${id}`}
                      className="flex items-baseline gap-2 text-[17px] font-semibold tracking-tight"
                    >
                      {label}
                      {count !== undefined && (
                        <span className="font-mono text-xs font-normal tabular-nums text-muted-foreground">
                          {count}
                        </span>
                      )}
                    </h2>
                    {content}
                  </section>
                ))}
              </div>
              <MeetingRecordPane
                meetingId={data.id}
                orgId={data.org_id}
                canRename={data.status === 'completed' && !data.closed_at}
                segments={segments}
                pane={pane}
                onHide={() => {
                  pane.hide();
                  const trigger = pane.mode === 'ask' ? askButton : transcriptButton;
                  requestAnimationFrame(() => trigger.current?.focus({ preventScroll: true }));
                }}
              />
            </div>
          </article>
        </div>
      </div>
      <PlayerBar
        audioUrl={api.audioUrl(data.id)}
        citations={citations}
        fallbackDurationMs={(data.audio_duration_seconds ?? 0) * 1000}
      />
      {selection && (
        <RecordInspector
          {...selection}
          priorMatches={
            selection.kind === 'commitment' ? memoryByItem.get(selection.item.id) : undefined
          }
          onClose={() => setSelection(null)}
          onSeek={(ms) => {
            seekToEvidence(ms);
            setSelection(null);
          }}
        />
      )}
    </div>
  );
}

/** A tab click jumps there smoothly; hold the spy so the thumb does not flicker through sections. */
function pauseSpy(until: { current: number }, setActive: (id: string) => void) {
  return (event: MouseEvent<HTMLDivElement>) => {
    const link = (event.target as HTMLElement).closest('a[href^="#"]');
    if (!link) return;
    until.current = Date.now() + SPY_PAUSE_MS;
    setActive(link.getAttribute('href')?.slice(1) ?? '');
  };
}

export function MeetingDetail({ showOutline }: { showOutline: boolean }) {
  const { t } = useTranslation();
  const { meetingId = '' } = useParams();
  const meeting = useQuery({
    queryKey: ['meeting', meetingId],
    queryFn: () => api.getMeeting(meetingId),
    // Poll only while the pipeline is running. A deleted meeting can leave stale data in the cache.
    refetchInterval: (query) =>
      !isNotFound(query.state.error) &&
      ['processing', 'queued', 'analyzing'].includes(query.state.data?.status ?? '')
        ? 3000
        : false,
    retry: (count, error) => !isNotFound(error) && count < 3,
  });
  // Deep link: #t=<seconds> or ?t=<seconds> seeks the player; PlayerBar applies it once audio is ready.
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-run when navigating to another meeting.
  useEffect(() => {
    const raw =
      new URLSearchParams(window.location.hash.slice(1)).get('t') ??
      new URLSearchParams(window.location.search).get('t');
    const seconds = Number(raw);
    if (raw && Number.isFinite(seconds) && seconds >= 0)
      usePlayback.getState().seek(seconds * 1000);
    else usePlayback.setState({ seekMs: null });
  }, [meetingId]);
  const status = meeting.data?.status;
  const settled = status === 'completed' || status === 'analyzing';
  const intelligence = useQuery({
    queryKey: ['intelligence', meetingId, status],
    queryFn: () => api.getIntelligence(meetingId),
    enabled: settled,
  });
  const transcript = useQuery({
    queryKey: ['transcript', meetingId],
    queryFn: () => api.getTranscript(meetingId),
    enabled: settled,
  });

  if (meeting.isLoading) {
    return (
      <div
        aria-busy="true"
        className="mx-auto max-w-4xl px-4 py-5 sm:px-8"
        data-testid="state-loading"
      >
        <span className="sr-only">{t('common.loading')}</span>
        <div className="border-b border-border pb-5">
          <Skeleton className="h-4 w-28" />
          <Skeleton className="mt-2 h-9 w-3/4 max-w-md" />
          <Skeleton className="mt-3 h-5 w-64 max-w-full" />
        </div>
        <div className="space-y-3 py-5">
          <Skeleton className="h-6 w-32" />
          <Skeleton className="h-24" />
          <Skeleton className="h-16" />
        </div>
      </div>
    );
  }
  if (meeting.isError || !meeting.data) {
    return (
      <StateCard
        testId="state-error"
        icon={<AlertCircle aria-hidden="true" className="size-6 text-destructive" />}
        title={t(isNotFound(meeting.error) ? 'meetings.notFound' : 'meetings.loadFailed')}
        detail={
          !isNotFound(meeting.error) && meeting.error instanceof Error
            ? meeting.error.message
            : undefined
        }
      >
        <BackToMeetings />
      </StateCard>
    );
  }
  if (status === 'queued' || status === 'processing' || status === 'failed') {
    return <PipelineState meeting={meeting.data} />;
  }

  return (
    <MeetingRecord
      key={meetingId}
      data={meeting.data}
      intel={intelligence.data}
      segments={transcript.data ?? EMPTY_TRANSCRIPT}
      transcriptLoaded={transcript.data !== undefined}
      showOutline={showOutline}
    />
  );
}
