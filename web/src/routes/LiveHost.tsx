import { useMutation } from '@tanstack/react-query';
import { Copy, Mic, MonitorUp, Presentation, Square } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { NegotiationPanel } from '@/components/NegotiationPanel';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { useToast } from '@/components/ui/use-toast';
import {
  type LiveLanguage,
  liveApi,
  type StartedSession,
  startCapture,
  useLiveCaptions,
  viewerUrl,
} from '@/lib/live';
import { CaptionList, LanguagePicker, ORIGINAL, useLiveLanguages } from './LiveCaptions';
import { QrCode } from './LiveQr';
import { StatusBadge } from './LiveViewer';

type Source = 'mic' | 'tab';
type HostSession = StartedSession & { source?: Source; negotiation?: boolean };

const MAX_RED_LINES = 20; // backend StartIn limits
const MAX_RED_LINE = 1000;

export function LiveHost() {
  const [session, setSession] = useState<HostSession | null>(null);
  const [ended, setEnded] = useState<{ meetingId: string; negotiation: boolean } | null>(null);
  if (ended) return <Ended {...ended} onAgain={() => setEnded(null)} />;
  if (!session) return <StartForm onStarted={setSession} />;
  return (
    <Running
      session={session}
      onEnded={(meetingId) => {
        setEnded({ meetingId, negotiation: session.negotiation ?? false });
        setSession(null);
      }}
    />
  );
}

function StartForm({ onStarted }: { onStarted: (s: HostSession) => void }) {
  const { t } = useTranslation();
  const languages = useLiveLanguages().data ?? [];
  const [title, setTitle] = useState('');
  const [source, setSource] = useState<Source>('mic');
  const [lang, setLang] = useState(ORIGINAL);
  const [consent, setConsent] = useState(false);
  const [negotiation, setNegotiation] = useState(false);
  const [redLines, setRedLines] = useState('');
  const lines = redLines
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean);
  const tooMany =
    negotiation && (lines.length > MAX_RED_LINES || lines.some((l) => l.length > MAX_RED_LINE));
  const start = useMutation({
    mutationFn: async () => {
      const s = await liveApi.start({
        title: title.trim(),
        consent_confirmed: consent,
        source_language: lang === ORIGINAL ? undefined : lang,
        red_lines: negotiation ? lines : undefined,
      });
      return { ...s, source, negotiation };
    },
    onSuccess: onStarted,
  });

  return (
    <div className="mx-auto max-w-xl px-4 py-8 sm:px-6">
      <h1 className="mb-2 font-display text-2xl font-semibold">{t('live.title')}</h1>
      <p className="mb-6 text-muted-foreground">{t('live.intro')}</p>
      <Card className="space-y-5 p-4 sm:p-6">
        <div className="space-y-1.5">
          <Label htmlFor="live-title">{t('live.meetingTitle')}</Label>
          <Input
            id="live-title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={200}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="live-source-lang">{t('live.spokenLanguage')}</Label>
          <LanguagePicker
            id="live-source-lang"
            value={lang}
            onChange={setLang}
            languages={languages}
            originalLabel={t('live.detectLanguage')}
          />
          <p className="text-xs text-muted-foreground">{t('live.spokenLanguageHint')}</p>
        </div>
        <fieldset className="space-y-1.5">
          <legend className="text-sm font-medium">{t('live.audioSource')}</legend>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              aria-pressed={source === 'mic'}
              variant={source === 'mic' ? 'default' : 'outline'}
              onClick={() => setSource('mic')}
            >
              <Mic aria-hidden="true" className="mr-2 size-4" />
              {t('live.microphone')}
            </Button>
            <Button
              type="button"
              aria-pressed={source === 'tab'}
              variant={source === 'tab' ? 'default' : 'outline'}
              onClick={() => setSource('tab')}
            >
              <MonitorUp aria-hidden="true" className="mr-2 size-4" />
              {t('live.browserTab')}
            </Button>
          </div>
        </fieldset>
        <div className="flex items-start gap-3">
          <Checkbox id="live-negotiation" checked={negotiation} onCheckedChange={setNegotiation} />
          <Label htmlFor="live-negotiation" className="leading-snug">
            {t('negotiation.mode')}
          </Label>
        </div>
        {negotiation && (
          <div className="space-y-1.5">
            <Label htmlFor="live-red-lines">{t('negotiation.redLines')}</Label>
            <Textarea
              id="live-red-lines"
              value={redLines}
              onChange={(e) => setRedLines(e.target.value)}
              aria-describedby="live-red-lines-hint"
              aria-invalid={tooMany}
            />
            <p
              id="live-red-lines-hint"
              className={`text-xs ${tooMany ? 'text-destructive' : 'text-muted-foreground'}`}
            >
              {t('negotiation.redLinesHint', { max: MAX_RED_LINES, length: MAX_RED_LINE })}
            </p>
          </div>
        )}
        <div className="flex items-start gap-3">
          <Checkbox id="live-consent" checked={consent} onCheckedChange={setConsent} />
          <Label htmlFor="live-consent" className="leading-snug">
            {t('live.consent')}
          </Label>
        </div>
        {start.error && (
          <p role="alert" className="text-sm text-destructive">
            {start.error.message}
          </p>
        )}
        <Button
          disabled={!title.trim() || !consent || tooMany || start.isPending}
          onClick={() => start.mutate()}
        >
          {start.isPending ? t('common.loading') : t('live.start')}
        </Button>
      </Card>
    </div>
  );
}

function Running({
  session,
  onEnded,
}: {
  session: HostSession;
  onEnded: (id: string) => void;
}) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const languages = useLiveLanguages().data ?? [];
  const [lang, setLang] = useState(session.negotiation ? 'ru' : ORIGINAL);
  const [otherLang, setOtherLang] = useState('en'); // second lane, negotiation only
  const [token, setToken] = useState(session.viewer_token);
  const [captureError, setCaptureError] = useState<string | null>(null);
  const stopRef = useRef<(() => void) | null>(null);
  const target = lang === ORIGINAL ? null : lang;
  const live = useLiveCaptions(session.session_id, null, target);
  const link = viewerUrl(session.session_id, token);
  // The server counts each translated stream as a viewer, both of the host's lanes included.
  const ownLanes = session.negotiation
    ? [lang, otherLang].filter((l) => l !== ORIGINAL).length
    : 0;

  useEffect(() => {
    let stopped = false;
    startCapture(session.session_id, session.source ?? 'mic')
      .then((stop) => {
        if (stopped) stop();
        else stopRef.current = stop;
      })
      .catch((e: Error) => setCaptureError(e.message));
    return () => {
      stopped = true;
      stopRef.current?.();
      stopRef.current = null;
    };
  }, [session.session_id, session.source]);

  const end = useMutation({
    mutationFn: () => {
      stopRef.current?.();
      stopRef.current = null;
      return liveApi.end(session.session_id);
    },
    onSuccess: (r) => onEnded(r.meeting_id),
  });
  const rotate = useMutation({
    mutationFn: async () => {
      await liveApi.revokeLinks(session.session_id);
      return liveApi.newLink(session.session_id);
    },
    onSuccess: (r) => {
      setToken(r.viewer_token);
      toast({ title: t('live.linkRotated') });
    },
  });

  return (
    <div className="mx-auto grid max-w-6xl gap-6 px-4 py-6 sm:px-6 lg:grid-cols-[minmax(0,1fr)_320px]">
      <section className="min-w-0">
        <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2">
          <h1 className="mr-auto min-w-0 break-words font-display text-xl font-semibold">
            {live.title}
          </h1>
          <StatusBadge state={live.state} />
          {!session.negotiation && (
            <LanguagePicker id="host-lang" value={lang} onChange={setLang} languages={languages} />
          )}
        </div>
        {captureError && (
          <p role="alert" className="mb-4 text-sm text-destructive">
            {captureError === 'no-audio-track'
              ? t('live.noAudioShared')
              : t('live.captureFailed', { error: captureError })}
          </p>
        )}
        <div className={session.negotiation ? 'grid gap-4 md:grid-cols-2' : undefined}>
          <Card className="max-h-[70dvh] space-y-3 overflow-y-auto p-4 sm:p-6">
            {session.negotiation && (
              <>
                <Label htmlFor="host-lang" className="sr-only">
                  {t('negotiation.firstLanguage')}
                </Label>
                <LanguagePicker
                  id="host-lang"
                  value={lang}
                  onChange={setLang}
                  languages={languages}
                />
              </>
            )}
            <CaptionList
              captions={live.captions}
              partial={live.partial}
              lang={target}
              languages={languages}
            />
          </Card>
          {session.negotiation && (
            <SecondLane
              sessionId={session.session_id}
              lang={otherLang}
              onLang={setOtherLang}
              languages={languages}
            />
          )}
        </div>
      </section>
      <aside className="min-w-0 space-y-4">
        {session.negotiation && <NegotiationPanel meetingId={session.meeting_id} />}
        <Card className="space-y-3 p-4">
          <h2 className="font-medium">{t('live.shareTitle')}</h2>
          <p className="text-xs text-muted-foreground">{t('live.shareHint')}</p>
          <QrCode value={link} label={t('live.qrLabel')} className="mx-auto size-40" />
          <Input
            readOnly
            value={link}
            onFocus={(e) => e.target.select()}
            aria-label={t('live.shareTitle')}
          />
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() =>
                navigator.clipboard.writeText(link).then(() => toast({ title: t('live.copied') }))
              }
            >
              <Copy aria-hidden="true" className="mr-2 size-4" />
              {t('live.copy')}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={rotate.isPending}
              onClick={() => rotate.mutate()}
            >
              {t('live.rotate')}
            </Button>
          </div>
          <Button size="sm" variant="outline" className="w-full" asChild>
            <a
              href={`${link}&view=present${target ? `&lang=${encodeURIComponent(target)}` : ''}`}
              target="_blank"
              rel="noopener noreferrer"
            >
              <Presentation aria-hidden="true" className="mr-2 size-4" />
              {t('live.present')}
            </a>
          </Button>
          <p className="text-sm text-muted-foreground">
            {t('live.viewers', { count: Math.max(0, live.viewers - ownLanes) })}
            {live.delayMs !== null &&
              ` · ${t('live.captionDelay', { seconds: (live.delayMs / 1000).toFixed(1) })}`}
          </p>
        </Card>
        <Card className="space-y-2 p-4 text-xs text-muted-foreground">
          <p>{t('live.engine', { asr: session.asr, translator: session.translator ?? '—' })}</p>
        </Card>
        <Button
          variant="destructive"
          className="w-full"
          disabled={end.isPending}
          onClick={() => end.mutate()}
        >
          <Square aria-hidden="true" className="mr-2 size-4" />
          {end.isPending ? t('live.ending') : t('live.end')}
        </Button>
        {end.error && (
          <p role="alert" className="text-sm text-destructive">
            {end.error.message}
          </p>
        )}
      </aside>
    </div>
  );
}

function SecondLane({
  sessionId,
  lang,
  onLang,
  languages,
}: {
  sessionId: string;
  lang: string;
  onLang: (v: string) => void;
  languages: LiveLanguage[];
}) {
  const { t } = useTranslation();
  const target = lang === ORIGINAL ? null : lang;
  const live = useLiveCaptions(sessionId, null, target);
  return (
    <Card
      className="max-h-[70dvh] space-y-3 overflow-y-auto p-4 sm:p-6"
      data-testid="second-lane"
    >
      <Label htmlFor="host-lang-second" className="sr-only">
        {t('negotiation.secondLanguage')}
      </Label>
      <LanguagePicker id="host-lang-second" value={lang} onChange={onLang} languages={languages} />
      {live.error && (
        <p role="alert" className="text-sm text-destructive">
          {live.error}
        </p>
      )}
      <CaptionList
        captions={live.captions}
        partial={live.partial}
        lang={target}
        languages={languages}
      />
    </Card>
  );
}

function Ended({
  meetingId,
  negotiation,
  onAgain,
}: {
  meetingId: string;
  negotiation: boolean;
  onAgain: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="mx-auto max-w-xl space-y-4 px-4 py-8 text-center sm:px-6">
      <h1 className="font-display text-2xl font-semibold">{t('live.endedTitle')}</h1>
      <p className="text-muted-foreground">{t('live.endedBody')}</p>
      <div className="flex flex-wrap justify-center gap-3">
        <Button asChild>
          <Link to={`/meetings/${meetingId}`}>{t('live.openMeeting')}</Link>
        </Button>
        <Button variant="outline" onClick={onAgain}>
          {t('live.startAnother')}
        </Button>
      </div>
      {negotiation && (
        <div className="text-left">
          <NegotiationPanel meetingId={meetingId} />
        </div>
      )}
    </div>
  );
}
