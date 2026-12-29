import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, Check, Loader2, Upload } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { ConsentDialog } from '@/components/ConsentDialog';
import { ErrorNotice } from '@/components/ErrorNotice';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { ToastAction } from '@/components/ui/toast';
import { toast } from '@/components/ui/use-toast';
import { languageName } from '@/i18n';
import { ApiError, api, type MeetingListEntry, type MeetingSort } from '@/lib/api';
import { formatTimestamp } from '@/lib/playback';
import { useSession } from '@/lib/session';
import {
  accountOf,
  captureConsent,
  enqueueUpload,
  SessionEndedError,
  type UploadJob,
} from '@/lib/uploadQueue';
import { cn } from '@/lib/utils';

const STATUS_STYLES: Record<string, string> = {
  completed: 'bg-good-tint text-good',
  processing: 'bg-warn-tint text-warn',
  analyzing: 'bg-warn-tint text-warn',
  queued: 'bg-warn-tint text-warn',
  failed: 'bg-destructive/10 text-destructive',
};

const STATUS_FILTERS = ['queued', 'processing', 'analyzing', 'completed', 'failed'] as const;
const ALL = 'all';
const SEARCH_DEBOUNCE_MS = 300;
const POLL_MS = 3000;
const PIPELINE_STEPS = ['uploaded', 'transcribing', 'extracting', 'ready'] as const;
// Index of the step currently running; earlier steps are done.
const ACTIVE_STEP: Record<string, number> = { queued: 1, processing: 1, analyzing: 2 };
const AUDIO_EXTENSION = /\.(wav|mp3|m4a|ogg|flac|webm|mp4|mov|mkv|aac|opus)$/i;

const isTranscriptFile = (file: File) => /\.(vtt|srt)$/i.test(file.name);

const isMediaFile = (file: File) =>
  file.type.startsWith('audio/') ||
  file.type.startsWith('video/') ||
  AUDIO_EXTENSION.test(file.name);

function isTypingTarget(target: EventTarget | null) {
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))
  );
}

function PipelineStepper({ status }: { status: string }) {
  const { t } = useTranslation();
  const active = ACTIVE_STEP[status];
  if (active === undefined) return null;
  return (
    <ol
      data-testid="pipeline-stepper"
      aria-label={t('meetings.progress')}
      className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs"
    >
      {PIPELINE_STEPS.map((step, index) => (
        <li
          key={step}
          aria-current={index === active ? 'step' : undefined}
          className={cn(
            'flex items-center gap-1',
            index < active && 'text-good',
            index === active && 'font-semibold text-foreground',
            index > active && 'text-muted-foreground',
          )}
        >
          {index < active && <Check aria-hidden="true" className="size-3" />}
          {index === active && <Loader2 aria-hidden="true" className="size-3 animate-spin" />}
          {t(`meetings.steps.${step}`)}
        </li>
      ))}
    </ol>
  );
}

const SORT_OPTIONS = ['newest', 'oldest', 'title'] as const;
const PAGE_SIZE = 50;
const SEARCH_MAX_LENGTH = 200;

const COUNT_COLUMNS = ['decisions', 'actions', 'risks'] as const;
const TH = 'px-3 py-2.5 text-left text-xs font-medium text-muted-foreground';

function MeetingRow({ meeting }: { meeting: MeetingListEntry }) {
  const { t, i18n } = useTranslation();
  const language = meeting.language ? languageName(meeting.language, i18n.language) : null;
  const recorded = meeting.created_at
    ? new Date(meeting.created_at).toLocaleDateString(i18n.language)
    : null;

  return (
    <tr
      data-testid="meeting-row"
      className="relative border-t border-border align-top transition-colors hover:bg-muted/50 focus-within:bg-muted/50"
    >
      <td className="px-3 py-3">
        {/* Stretched link: the whole row is one click target, one tab stop. */}
        <Link
          to={`/meetings/${meeting.id}`}
          className="wrap-anywhere font-medium after:absolute after:inset-0 focus-visible:outline-none after:focus-visible:ring-2 after:focus-visible:ring-inset after:focus-visible:ring-ring"
        >
          {meeting.title}
        </Link>
        <PipelineStepper status={meeting.status} />
        {meeting.gist && (
          <p className="mt-0.5 line-clamp-1 text-sm text-muted-foreground">{meeting.gist}</p>
        )}
        <p className="mt-1 text-xs text-muted-foreground sm:hidden">
          {[language, recorded].filter(Boolean).join(' · ')}
        </p>
      </td>
      <td className="hidden px-3 py-3 text-sm sm:table-cell">{language ?? '—'}</td>
      <td className="hidden px-3 py-3 text-sm whitespace-nowrap md:table-cell">
        {recorded ?? '—'}
      </td>
      <td className="hidden px-3 py-3 font-mono text-sm tabular-nums md:table-cell">
        {meeting.audio_duration_seconds != null
          ? formatTimestamp(meeting.audio_duration_seconds * 1000)
          : '—'}
      </td>
      {COUNT_COLUMNS.map((type) => (
        <td
          key={type}
          className={cn(
            'hidden px-3 py-3 text-right text-sm tabular-nums lg:table-cell',
            meeting.item_counts[type] === 0 ? 'text-muted-foreground' : 'font-semibold',
          )}
        >
          {meeting.item_counts[type]}
        </td>
      ))}
      <td className="px-3 py-3 text-right">
        <span
          className={cn(
            'inline-block rounded-full px-2.5 py-1 text-xs font-medium whitespace-nowrap',
            STATUS_STYLES[meeting.status] ?? 'bg-muted text-muted-foreground',
          )}
        >
          {t(`status.${meeting.status}`, meeting.status)}
        </span>
      </td>
    </tr>
  );
}

function MeetingsTableHead() {
  const { t } = useTranslation();
  return (
    <thead className="sticky top-0 z-10 bg-muted">
      <tr>
        <th className={TH}>{t('meetings.columns.title')}</th>
        <th className={cn(TH, 'hidden sm:table-cell')}>{t('meetings.columns.language')}</th>
        <th className={cn(TH, 'hidden md:table-cell')}>{t('meetings.recorded')}</th>
        <th className={cn(TH, 'hidden md:table-cell')}>{t('meetings.duration')}</th>
        {COUNT_COLUMNS.map((type) => (
          <th key={type} className={cn(TH, 'hidden text-right lg:table-cell')}>
            {t(`tabs.${type}`)}
          </th>
        ))}
        <th className={cn(TH, 'text-right')}>{t('meetings.columns.status')}</th>
      </tr>
    </thead>
  );
}

export function MeetingsList() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);
  const { session } = useSession();
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<string>(ALL);
  const [tracked, setTracked] = useState<Record<string, string>>({});
  const [sort, setSort] = useState<MeetingSort>('newest');
  const [offset, setOffset] = useState(0);

  const meetings = useQuery({
    queryKey: ['meetings', 'catalog', search, sort, offset, statusFilter],
    queryFn: ({ signal }) =>
      api.browseMeetings(
        {
          q: search,
          sort,
          offset,
          limit: PAGE_SIZE + 1,
          status: statusFilter === ALL ? undefined : statusFilter,
        },
        signal,
      ),
    refetchInterval: (state) =>
      state.state.data?.some((meeting) => meeting.status in ACTIVE_STEP) ? POLL_MS : false,
  });
  const rows = meetings.data?.slice(0, PAGE_SIZE) ?? [];
  const hasNextPage = (meetings.data?.length ?? 0) > PAGE_SIZE;

  const upload = useMutation({
    // Offline is handled here; react-query would otherwise hold the file in memory until online.
    networkMode: 'always',
    mutationFn: async (consented: Omit<UploadJob, 'stamp'>) => {
      // Text is small and not queued offline: a failure shows and the user picks the file again.
      if (isTranscriptFile(consented.file)) {
        const { file, title, note, language } = consented;
        return await api.importTranscript(file, title, note, language);
      }
      const job = { ...consented, stamp: await captureConsent(accountOf(session)) };
      if (navigator.onLine) {
        try {
          return await api.uploadMeeting(job.file, job.title, job.note, job.language, job.stamp);
        } catch (error) {
          if (!(error instanceof TypeError)) throw error; // the server answered: show why
        }
      }
      await enqueueUpload(job);
      return null;
    },
    onSuccess: async (meeting) => {
      setUploadError(null);
      if (!meeting) return;
      setTracked((current) => ({ ...current, [meeting.id]: meeting.title }));
      await queryClient.invalidateQueries({ queryKey: ['meetings'] });
    },
    onError: (error) => {
      if (error instanceof SessionEndedError) setUploadError(t('uploadQueue.signedOut'));
      else setUploadError(error instanceof Error ? error.message : t('common.unknownError'));
    },
  });

  // Search as you type, debounced.
  useEffect(() => {
    const timer = setTimeout(() => {
      setSearch((current) => {
        const next = query.trim();
        if (next !== current) setOffset(0);
        return next;
      });
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [query]);

  // Drop a recording anywhere on the page, or press N, to open the upload sheet.
  useEffect(() => {
    const hasFiles = (event: DragEvent) => event.dataTransfer?.types.includes('Files');
    const onDragOver = (event: DragEvent) => {
      if (hasFiles(event)) event.preventDefault();
    };
    const onDrop = (event: DragEvent) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      const file = Array.from(event.dataTransfer?.files ?? []).find((f) => isMediaFile(f) || isTranscriptFile(f));
      if (file) setPendingFile(file);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() !== 'n' || event.metaKey || event.ctrlKey || event.altKey) return;
      if (isTypingTarget(event.target) || document.querySelector('[role="dialog"]')) return;
      event.preventDefault();
      fileRef.current?.click();
    };
    window.addEventListener('dragover', onDragOver);
    window.addEventListener('drop', onDrop);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('dragover', onDragOver);
      window.removeEventListener('drop', onDrop);
      window.removeEventListener('keydown', onKey);
    };
  }, []);

  // Watch freshly uploaded meetings, even when a filter hides their row, and say when they finish.
  const trackedIds = Object.keys(tracked).join(',');
  useEffect(() => {
    if (!trackedIds) return;
    let busy = false;
    const timer = setInterval(async () => {
      if (busy) return;
      busy = true;
      for (const id of trackedIds.split(',')) {
        const meeting = await api
          .getMeeting(id)
          .catch((error: unknown) => (error instanceof Error ? error : new Error(String(error))));
        if (meeting instanceof ApiError && (meeting.status === 403 || meeting.status === 404)) {
          setTracked(({ [id]: _gone, ...rest }) => rest);
          continue;
        }
        if (meeting instanceof Error || meeting.status in ACTIVE_STEP) continue;
        setTracked(({ [id]: _done, ...rest }) => rest);
        void queryClient.invalidateQueries({ queryKey: ['meetings'] });
        const failed = meeting.status === 'failed';
        toast({
          title: t(failed ? 'meetings.failedToast' : 'meetings.readyToast'),
          description: t(failed ? 'meetings.failedToastDetail' : 'meetings.readyDetail', {
            title: meeting.title,
          }),
          variant: failed ? 'destructive' : undefined,
          action: failed ? undefined : (
            <ToastAction altText={t('meetings.openMeeting')} asChild>
              <Link to={`/meetings/${id}`}>{t('meetings.openMeeting')}</Link>
            </ToastAction>
          ),
        });
      }
      busy = false;
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [trackedIds, queryClient, t]);

  return (
    <div className="mx-auto max-w-5xl px-4 py-8 sm:px-6 sm:py-10">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="font-display text-3xl font-semibold tracking-tight">
          {t('meetings.title')}
        </h1>

        <div>
          <input
            ref={fileRef}
            type="file"
            aria-label={t('nav.upload')}
            tabIndex={-1}
            accept="audio/*,.wav,.mp3,.m4a,.ogg,.flac,.webm,.vtt,.srt"
            className="sr-only"
            data-testid="upload-input"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) setPendingFile(file);
              event.target.value = '';
            }}
          />
          <button
            type="button"
            data-testid="upload-button"
            disabled={upload.isPending}
            onClick={() => fileRef.current?.click()}
            className="inline-flex min-h-11 items-center gap-2 rounded-md bg-primary px-4 text-sm font-semibold text-primary-foreground transition-opacity duration-150 hover:opacity-90 disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
          >
            {upload.isPending ? (
              <Loader2 aria-hidden="true" className="size-4 animate-spin" />
            ) : (
              <Upload aria-hidden="true" className="size-4" />
            )}
            {upload.isPending ? t('meetings.uploading') : t('nav.upload')}
          </button>
          <p className="mt-1 text-xs text-muted-foreground">{t('meetings.transcriptHint')}</p>
        </div>
      </div>

      <ConsentDialog
        file={pendingFile}
        onCancel={() => setPendingFile(null)}
        onConfirm={(file, title, note, language) => {
          setPendingFile(null);
          upload.mutate({ file, title, note, language });
        }}
      />

      {uploadError && (
        <p
          role="alert"
          data-testid="upload-error"
          className="mt-4 flex items-center gap-2 rounded-md bg-destructive/10 px-4 py-3 text-sm text-destructive"
        >
          <AlertCircle aria-hidden="true" className="size-4 shrink-0" />
          {uploadError}
        </p>
      )}

      <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
        <search className="w-full sm:w-auto">
          <form
            className="flex flex-wrap items-center gap-2"
            onSubmit={(event) => event.preventDefault()}
          >
            <Input
              name="q"
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              maxLength={SEARCH_MAX_LENGTH}
              placeholder={t('meetings.searchPlaceholder')}
              aria-label={t('meetings.searchPlaceholder')}
              className="min-w-0 flex-1 sm:min-w-60"
            />
            {query && (
              <Button
                type="button"
                variant="ghost"
                className="rounded-md"
                onClick={() => setQuery('')}
              >
                {t('meetings.clearSearch')}
              </Button>
            )}
          </form>
        </search>
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-sm text-muted-foreground">
            {t('meetings.statusFilter')}
            <select
              data-testid="status-filter"
              value={statusFilter}
              onChange={(event) => {
                setStatusFilter(event.target.value);
                setOffset(0);
              }}
              className="h-10 rounded-md border border-input bg-background px-2 text-sm text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            >
              <option value={ALL}>{t('meetings.statusAll')}</option>
              {STATUS_FILTERS.map((option) => (
                <option key={option} value={option}>
                  {t(`status.${option}`)}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2 text-sm text-muted-foreground">
            {t('meetings.sort')}
            <select
              value={sort}
              onChange={(event) => {
                setSort(event.target.value as MeetingSort);
                setOffset(0);
              }}
              className="h-10 rounded-md border border-input bg-background px-2 text-sm text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            >
              {SORT_OPTIONS.map((option) => (
                <option key={option} value={option}>
                  {t(`meetings.sortOrder.${option}`)}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>

      {meetings.isError && (
        <ErrorNotice
          className="mt-8"
          message={t('meetings.listFailed')}
          error={meetings.error}
          onRetry={() => void meetings.refetch()}
        />
      )}

      {meetings.isSuccess && rows.length === 0 && (
        <output className="mt-6 block rounded-lg border border-dashed border-border p-10 text-center">
          <span className="block font-medium">
            {t(search || statusFilter !== ALL || offset ? 'meetings.noResults' : 'meetings.empty')}
          </span>
          {!search && statusFilter === ALL && offset === 0 && (
            <span className="mt-1 block text-sm text-muted-foreground">
              {t('meetings.emptyHint')}
            </span>
          )}
        </output>
      )}

      {(meetings.isLoading || rows.length > 0) && (
        <div className="mt-6 rounded-lg border border-border">
          <table className="w-full text-sm" aria-busy={meetings.isLoading || undefined}>
            <caption className="sr-only">{t('meetings.title')}</caption>
            <MeetingsTableHead />
            <tbody data-testid="meeting-list">
              {meetings.isLoading &&
                [1, 2, 3].map((row) => (
                  <tr key={row} className="border-t border-border">
                    <td colSpan={COUNT_COLUMNS.length + 5} className="px-3 py-3">
                      <div aria-hidden="true">
                        <Skeleton className="h-4 w-3/4 max-w-64" />
                        <Skeleton className="mt-2 h-3 w-1/2 max-w-32" />
                      </div>
                    </td>
                  </tr>
                ))}
              {rows.map((meeting) => (
                <MeetingRow key={meeting.id} meeting={meeting} />
              ))}
            </tbody>
          </table>
          {meetings.isLoading && <span className="sr-only">{t('common.loading')}</span>}
        </div>
      )}
      {(offset > 0 || hasNextPage) && (
        <nav
          aria-label={t('meetings.pagination')}
          className="mt-5 flex flex-wrap items-center gap-3 text-sm"
        >
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={offset === 0}
            onClick={() => setOffset(offset - PAGE_SIZE)}
          >
            {t('meetings.previousPage')}
          </Button>
          <span className="text-muted-foreground">
            {t('meetings.page', { number: offset / PAGE_SIZE + 1 })}
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={!hasNextPage}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            {t('meetings.nextPage')}
          </Button>
        </nav>
      )}
    </div>
  );
}
