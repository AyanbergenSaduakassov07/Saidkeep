import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Search, X } from 'lucide-react';
import { type CSSProperties, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, isMeetingClosedError, type TranscriptSegment } from '@/lib/api';
import { usePlayback } from '@/lib/playback';
import { cn } from '@/lib/utils';
import { CitationTime } from './CitationTime';
import { CopilotPanel } from './CopilotPanel';
import { Button } from './ui/button';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from './ui/dialog';
import { Input } from './ui/input';

export type RecordPaneMode = 'transcript' | 'ask';

const PANE_KEY = 'saidkeep:record-pane';
const NARROW_PANE = '(max-width: 1023px)';
const MIN_WIDTH = 248;
const MAX_WIDTH = 480;

function readPaneHidden() {
  try {
    const value = localStorage.getItem(PANE_KEY);
    if (value) return value === 'hidden';
  } catch {
    // Storage blocked: use the width default.
  }
  return window.matchMedia(NARROW_PANE).matches;
}

export function useRecordPane() {
  const [isHidden, setHidden] = useState(readPaneHidden);
  const [mode, setMode] = useState<RecordPaneMode>('transcript');

  useEffect(() => {
    try {
      localStorage.setItem(PANE_KEY, isHidden ? 'hidden' : 'shown');
    } catch {
      // The choice applies to this visit.
    }
  }, [isHidden]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        event.repeat ||
        event.isComposing ||
        event.metaKey ||
        event.ctrlKey ||
        event.altKey ||
        event.key.toLowerCase() !== 't'
      )
        return;

      const target = event.target;
      if (
        target instanceof HTMLElement &&
        (target.isContentEditable || target.closest('input, textarea, select, [role="textbox"]'))
      )
        return;

      event.preventDefault();
      setHidden((hidden) => !hidden);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  return {
    isHidden,
    mode,
    setMode,
    hide: () => setHidden(true),
    open: (next: RecordPaneMode) => {
      setMode(next);
      setHidden(false);
    },
  };
}

function RenameSpeakerDialog({
  meetingId,
  orgId,
  speaker,
  onClose,
}: {
  meetingId: string;
  orgId: string;
  speaker: { id: string; label: string };
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const cache = useQueryClient();
  const [label, setLabel] = useState(speaker.label);
  const save = useMutation({
    mutationFn: () => api.renameSpeaker(meetingId, orgId, speaker.id, label.trim()),
    onSuccess: async () => {
      await Promise.all(
        [
          ['transcript', meetingId],
          ['intelligence', meetingId],
          ['minutes', meetingId],
          ['commitments'],
          ['person-commitments'],
        ].map((queryKey) => cache.invalidateQueries({ queryKey })),
      );
      onClose();
    },
  });
  const canSave = Boolean(label.trim()) && !save.isPending;
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent>
        <DialogTitle>{t('record.renameSpeaker', { name: speaker.label })}</DialogTitle>
        <DialogDescription>{t('record.renameSpeakerDetail')}</DialogDescription>
        <form
          className="grid gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (canSave) save.mutate();
          }}
        >
          <label htmlFor="speaker-display-label" className="text-sm">
            {t('record.speakerName')}
          </label>
          <Input
            id="speaker-display-label"
            value={label}
            onChange={(event) => setLabel(event.target.value)}
            maxLength={120}
          />
          {save.isError && (
            <p role="alert" className="text-sm text-destructive">
              {t(isMeetingClosedError(save.error) ? 'closed.locked' : 'record.actionFailed')}
            </p>
          )}
          <Button type="submit" disabled={!canSave}>
            {t('common.save')}
          </Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function RecordTranscript({
  segments,
  isVisible,
  onRename,
}: {
  segments: TranscriptSegment[];
  isVisible: boolean;
  onRename?: (speaker: { id: string; label: string }) => void;
}) {
  const { t } = useTranslation();
  const list = useRef<HTMLOListElement>(null);
  const current = useRef<HTMLLIElement>(null);
  const activeId = usePlayback(
    ({ positionMs }) =>
      segments.find(
        (segment) =>
          segment.kind !== 'gap' && segment.start_ms <= positionMs && positionMs < segment.end_ms,
      )?.id,
  );
  const seekToken = usePlayback((state) => state.seekToken);

  // biome-ignore lint/correctness/useExhaustiveDependencies: repeated seeks reveal the same row again.
  useEffect(() => {
    if (!isVisible || !activeId || !current.current || !list.current) return;
    const row = current.current.getBoundingClientRect();
    const viewport = list.current.getBoundingClientRect();
    if (row.top < viewport.top || row.bottom > viewport.bottom) {
      list.current.scrollTop += row.top - viewport.top;
    }
  }, [activeId, isVisible, seekToken]);

  return (
    <ol
      ref={list}
      className="min-h-0 flex-1 space-y-1 overflow-y-auto overscroll-contain p-2"
      data-testid="transcript-list"
    >
      {segments.map((segment) => {
        if (segment.kind === 'gap') {
          return (
            <li
              key={segment.id}
              className="flex items-center gap-2 px-3 py-1.5 text-xs italic text-muted-foreground"
            >
              <CitationTime ms={segment.start_ms} className="-ml-2 min-h-9" />
              <span>{t('record.offTheRecord')}</span>
            </li>
          );
        }
        const isActive = segment.id === activeId;
        return (
          <li
            key={segment.id}
            ref={isActive ? current : undefined}
            aria-current={isActive ? 'true' : undefined}
            className={cn(
              'rounded-xl px-3 pb-2.5 text-sm leading-relaxed transition-colors duration-200 ease-[cubic-bezier(.2,.8,.2,1)] motion-reduce:transition-none',
              isActive ? 'bg-link/10' : 'hover:bg-card/70',
            )}
          >
            <div
              className={cn(
                'flex items-center text-xs text-muted-foreground',
                isActive && 'text-link',
              )}
            >
              <CitationTime
                ms={segment.start_ms}
                className={cn('-ml-2 min-h-9', isActive && 'text-link')}
              />
              {segment.speaker_label && (
                <>
                  <span aria-hidden="true" className="pr-1.5">
                    ·
                  </span>
                  {onRename && segment.speaker_id ? (
                    <button
                      type="button"
                      aria-label={t('record.renameSpeaker', { name: segment.speaker_label })}
                      className="truncate rounded-sm font-medium hover:underline focus-visible:outline-2 focus-visible:outline-ring"
                      onClick={() => {
                        if (segment.speaker_id && segment.speaker_label) {
                          onRename({ id: segment.speaker_id, label: segment.speaker_label });
                        }
                      }}
                    >
                      {segment.speaker_label}
                    </button>
                  ) : (
                    <span className="truncate font-medium">{segment.speaker_label}</span>
                  )}
                </>
              )}
            </div>
            <p className="wrap-anywhere text-foreground/90">
              {segment.redacted ? t('record.offTheRecord') : segment.text}
            </p>
          </li>
        );
      })}
      {segments.length === 0 && (
        <li className="px-2 py-3 text-sm text-muted-foreground">{t('record.transcriptEmpty')}</li>
      )}
    </ol>
  );
}

function PaneResizeHandle({
  width,
  onResize,
}: {
  width: number;
  onResize: (width: number) => void;
}) {
  const { t } = useTranslation();
  const drag = useRef({ x: 0, width });
  const resize = (next: number) => onResize(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, next)));

  return (
    // biome-ignore lint/a11y/useSemanticElements: a focusable window splitter uses the interactive separator role.
    <div
      role="separator"
      tabIndex={0}
      aria-label={t('record.resizePane')}
      aria-controls="record-pane"
      aria-orientation="vertical"
      aria-valuenow={width}
      aria-valuemin={MIN_WIDTH}
      aria-valuemax={MAX_WIDTH}
      onPointerDown={(event) => {
        drag.current = { x: event.clientX, width };
        event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={(event) => {
        if (event.currentTarget.hasPointerCapture(event.pointerId)) {
          resize(drag.current.width + drag.current.x - event.clientX);
        }
      }}
      onKeyDown={(event) => {
        if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
        event.preventDefault();
        resize(width + (event.key === 'ArrowLeft' ? 16 : -16));
      }}
      className="absolute inset-y-0 left-0 z-10 hidden w-1.5 cursor-col-resize touch-none hover:bg-accent focus-visible:bg-accent focus-visible:outline-none lg:block"
    />
  );
}

export function MeetingRecordPane({
  meetingId,
  orgId,
  canRename,
  segments,
  pane,
  onHide,
}: {
  meetingId: string;
  orgId: string;
  canRename: boolean;
  segments: TranscriptSegment[];
  pane: ReturnType<typeof useRecordPane>;
  onHide: () => void;
}) {
  const { t } = useTranslation();
  const [width, setWidth] = useState(360);
  const [query, setQuery] = useState<string | null>(null);
  const needle = query?.trim().toLowerCase() ?? '';
  const shown = needle
    ? segments.filter(
        (segment) =>
          segment.text.toLowerCase().includes(needle) ||
          segment.speaker_label?.toLowerCase().includes(needle),
      )
    : segments;
  const [speaker, setSpeaker] = useState<{ id: string; label: string } | null>(null);
  const showsTranscript = pane.mode === 'transcript';
  const closeButton = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!pane.isHidden && !showsTranscript && window.matchMedia(NARROW_PANE).matches) {
      closeButton.current?.focus({ preventScroll: true });
    }
  }, [pane.isHidden, showsTranscript]);

  return (
    <aside
      id="record-pane"
      data-testid="record-pane"
      aria-label={t('record.pane')}
      style={{ '--record-pane-width': `${width}px` } as CSSProperties}
      className={cn(
        'absolute inset-y-0 right-0 z-20 w-(--record-pane-width) max-w-full shrink-0 flex-col border-l border-border bg-card',
        // Wide screens: a card in the record's right column that stays in view while the record scrolls.
        'lg:sticky lg:top-36 lg:z-0 lg:h-[calc(100dvh-16rem)] lg:min-h-72 lg:self-start lg:overflow-hidden lg:rounded-[20px] lg:border lg:border-border/70 lg:bg-muted/50',
        !showsTranscript && 'max-lg:w-full max-lg:border-l-0',
        pane.isHidden ? 'hidden' : 'flex',
      )}
    >
      <PaneResizeHandle width={width} onResize={setWidth} />
      <header className="flex shrink-0 items-center gap-1 border-b border-border/70 px-3 py-2">
        {(['transcript', 'ask'] as const).map((mode) => (
          <Button
            key={mode}
            type="button"
            size="sm"
            variant="ghost"
            aria-pressed={pane.mode === mode}
            onClick={() => pane.setMode(mode)}
            className="rounded-md px-2.5 font-medium text-muted-foreground aria-pressed:bg-card aria-pressed:text-foreground aria-pressed:shadow-xs"
          >
            {t(mode === 'transcript' ? 'tabs.transcript' : 'record.ask')}
          </Button>
        ))}
        <span className="flex-1" />
        {showsTranscript && (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="size-9 rounded-md text-muted-foreground"
            aria-label={t('record.searchTranscript')}
            aria-expanded={query !== null}
            aria-controls="transcript-search"
            onClick={() => setQuery((value) => (value === null ? '' : null))}
          >
            <Search aria-hidden="true" />
          </Button>
        )}
        <Button
          ref={closeButton}
          type="button"
          variant="ghost"
          size="icon"
          className="size-9 rounded-md text-muted-foreground"
          data-testid="hide-record-pane"
          aria-label={t('record.hidePane')}
          title={`${t('record.hidePane')} (T)`}
          aria-keyshortcuts="T"
          onClick={onHide}
        >
          <X aria-hidden="true" />
        </Button>
      </header>
      {showsTranscript && query !== null && (
        <div className="shrink-0 px-3 pt-3">
          <Input
            id="transcript-search"
            type="search"
            autoFocus
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape') setQuery(null);
            }}
            placeholder={t('record.searchTranscript')}
            aria-label={t('record.searchTranscript')}
            className="h-9 bg-card"
          />
        </div>
      )}
      {showsTranscript && (
        <RecordTranscript
          segments={shown}
          isVisible={!pane.isHidden}
          onRename={canRename ? setSpeaker : undefined}
        />
      )}
      {speaker && (
        <RenameSpeakerDialog
          meetingId={meetingId}
          orgId={orgId}
          speaker={speaker}
          onClose={() => setSpeaker(null)}
        />
      )}
      <div hidden={showsTranscript} className="min-h-0 flex-1">
        <CopilotPanel key={meetingId} meetingId={meetingId} />
      </div>
    </aside>
  );
}
