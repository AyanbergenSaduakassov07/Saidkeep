import { Maximize, Volume2, VolumeX } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useParams, useSearchParams } from 'react-router-dom';
import { LanguageToggle } from '@/components/LanguageToggle';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import { type Caption, useLiveCaptions, viewerUrl } from '@/lib/live';
import { CaptionList, LanguagePicker, ORIGINAL, useLiveLanguages } from './LiveCaptions';
import { QrCode } from './LiveQr';

const PRESENT_LINES = 3;
const CAPTION_SCALES = [1, 1.25, 1.5, 2];
const SCALE_KEY = 'saidkeep.captionScale';
const SIDE_KEY = 'saidkeep.sideBySide';

function loadScaleIndex(): number {
  try {
    const i = CAPTION_SCALES.indexOf(Number(localStorage.getItem(SCALE_KEY)));
    return i < 0 ? 0 : i;
  } catch {
    return 0; // storage blocked: default size
  }
}

function loadSideBySide(): boolean {
  try {
    return localStorage.getItem(SIDE_KEY) === '1';
  } catch {
    return false;
  }
}

/** Guest page opened from a viewer link. Lives outside AuthGate: the token is the credential. */
export function LiveViewer() {
  const { t } = useTranslation();
  const { sessionId = '' } = useParams();
  const [params] = useSearchParams();
  const token = params.get('t');
  const [lang, setLang] = useState(params.get('lang') || ORIGINAL);
  const languages = useLiveLanguages().data ?? [];
  const target = lang === ORIGINAL ? null : lang;
  const [sideBySide, setSideBySide] = useState(loadSideBySide);
  const toggleSideBySide = () => {
    const on = !sideBySide;
    setSideBySide(on);
    try {
      localStorage.setItem(SIDE_KEY, on ? '1' : '0');
    } catch {
      /* storage blocked: the choice lasts for this visit */
    }
  };
  const live = useLiveCaptions(sessionId, token, target);
  const [speak, setSpeak] = useState(false);
  const [sizeIdx, setSizeIdx] = useState(loadScaleIndex);
  const resize = (step: number) => {
    const next = Math.min(CAPTION_SCALES.length - 1, Math.max(0, sizeIdx + step));
    setSizeIdx(next);
    try {
      localStorage.setItem(SCALE_KEY, String(CAPTION_SCALES[next]));
    } catch {
      // storage blocked: size applies for this visit only
    }
  };
  const hasVoice = useSpeakCaptions(live.captions, target, speak, live.localOnly);

  if (params.get('view') === 'present' && live.state !== 'error') {
    return (
      <Presenter
        captions={live.captions}
        partial={live.partial}
        lang={target}
        joinUrl={token ? viewerUrl(sessionId, token) : null}
        state={live.state}
      />
    );
  }
  return (
    <div className="min-h-dvh bg-background text-foreground">
      <header className="sticky top-0 z-10 flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border bg-card px-4 py-3 sm:px-6">
        <h1 className="mr-auto min-w-0 break-words font-display text-lg font-semibold">
          {live.title || t('live.title')}
        </h1>
        <StatusBadge state={live.state} />
        <div className="flex w-full items-center gap-2 sm:w-auto">
          <Label htmlFor="viewer-lang" className="shrink-0">
            {t('live.captionLanguage')}
          </Label>
          <LanguagePicker id="viewer-lang" value={lang} onChange={setLang} languages={languages} />
        </div>
        <div className="flex items-center gap-1">
          <Button
            type="button"
            size="sm"
            variant="outline"
            aria-label={t('live.smaller')}
            disabled={sizeIdx === 0}
            onClick={() => resize(-1)}
          >
            A−
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            aria-label={t('live.larger')}
            disabled={sizeIdx === CAPTION_SCALES.length - 1}
            onClick={() => resize(1)}
          >
            A+
          </Button>
        </div>
        {target && (
          <Button
            type="button"
            size="sm"
            variant={sideBySide ? 'default' : 'outline'}
            aria-pressed={sideBySide}
            onClick={toggleSideBySide}
          >
            {t('live.sideBySide')}
          </Button>
        )}
        {'speechSynthesis' in window && (
          <Button
            type="button"
            size="sm"
            variant={speak ? 'default' : 'outline'}
            aria-pressed={speak}
            onClick={() => setSpeak((on) => !on)}
            title={speak && !hasVoice ? t('live.noVoice') : undefined}
          >
            {speak ? (
              <Volume2 aria-hidden="true" className="mr-2 size-4" />
            ) : (
              <VolumeX aria-hidden="true" className="mr-2 size-4" />
            )}
            {t('live.readAloud')}
          </Button>
        )}
        <LanguageToggle />
      </header>
      <main
        className={`mx-auto px-4 py-6 sm:px-6 sm:py-8 ${target && sideBySide ? 'max-w-5xl' : 'max-w-3xl'}`}
      >
        {live.state === 'error' ? (
          <p role="alert" className="py-12 text-center text-destructive">
            {live.error ?? t('live.linkInvalid')}
          </p>
        ) : (
          <CaptionList
            captions={live.captions}
            partial={live.partial}
            lang={target}
            languages={languages}
            scale={CAPTION_SCALES[sizeIdx]}
            sideBySide={sideBySide}
          />
        )}
      </main>
    </div>
  );
}

/** Big-screen view for a projector or shared screen: last few lines, large type, QR to join. */
function Presenter({
  captions,
  partial,
  lang,
  joinUrl,
  state,
}: {
  captions: Caption[];
  partial: string;
  lang: string | null;
  joinUrl: string | null;
  state: string;
}) {
  const { t } = useTranslation();
  const lines = captions.slice(-PRESENT_LINES).map((c) => {
    const translated = lang && c.language !== lang && c.translation;
    return { id: c.segment_id, text: translated || c.text };
  });
  return (
    <div className="relative flex min-h-dvh flex-col justify-end bg-black p-12 text-white">
      <div className="max-w-6xl space-y-6 text-4xl leading-snug md:text-5xl">
        <div aria-live="polite" className="space-y-6">
          {lines.length === 0 && !partial && <p className="text-white/50">{t('live.waiting')}</p>}
          {lines.map((l, i) => (
            <p key={l.id} className={i < lines.length - 1 ? 'text-white/60' : ''}>
              {l.text}
            </p>
          ))}
        </div>
        {partial && !lang && <p className="text-white/50 italic">{partial}</p>}
      </div>
      <div className="absolute top-6 right-6 flex items-start gap-4">
        <span className="text-sm text-white/70">{t(`live.state.${state}`)}</span>
        <Button
          size="sm"
          variant="secondary"
          aria-label={t('live.fullscreen')}
          onClick={() => document.documentElement.requestFullscreen?.()}
        >
          <Maximize aria-hidden="true" className="size-4" />
        </Button>
        {joinUrl && (
          <figure className="text-center text-xs text-white/70">
            <QrCode value={joinUrl} label={t('live.qrLabel')} className="size-32 rounded" />
            <figcaption className="mt-1">{t('live.scanToJoin')}</figcaption>
          </figure>
        )}
      </div>
    </div>
  );
}

/**
 * Speaks each new final caption once, in order, in the viewer's language.
 * Waits for a caption's translation (or its failure) so lines are never read out of order.
 * Turning it on skips the backlog. Returns false when the device has no voice for the language.
 * shortcut: browser voices only (macOS/Chrome lack Kazakh); upgrade to server TTS for kk.
 */
function useSpeakCaptions(
  captions: Caption[],
  lang: string | null,
  enabled: boolean,
  localOnly: boolean,
) {
  const next = useRef(0);
  const [hasVoice, setHasVoice] = useState(true);

  // biome-ignore lint/correctness/useExhaustiveDependencies: reset only on toggle or language change
  useEffect(() => {
    next.current = captions.length;
    if (!enabled) window.speechSynthesis?.cancel();
  }, [enabled, lang]);

  useEffect(() => {
    if (!enabled) return;
    const synth = window.speechSynthesis;
    while (next.current < captions.length) {
      const c = captions[next.current];
      const wantsTranslation = lang && c.language !== lang;
      if (wantsTranslation && !c.translation && !c.translationFailed) break;
      next.current += 1;
      const text = (wantsTranslation && c.translation) || c.text;
      const speechLang = (wantsTranslation ? lang : c.language) ?? '';
      const voices = synth.getVoices().filter((v) => !localOnly || v.localService);
      const voice = voices.find((v) => v.lang.toLowerCase().startsWith(speechLang));
      setHasVoice(Boolean(voice) || (!localOnly && !speechLang));
      if (localOnly && !voice) continue;
      const u = new SpeechSynthesisUtterance(text);
      if (speechLang) u.lang = speechLang;
      if (voice) u.voice = voice;
      synth.speak(u);
    }
  }, [captions, lang, enabled, localOnly]);

  return hasVoice;
}

export function StatusBadge({ state }: { state: string }) {
  const { t } = useTranslation();
  const tone =
    state === 'live' ? 'bg-destructive' : state === 'ended' ? 'bg-muted-foreground' : 'bg-warn';
  return (
    <span className="flex items-center gap-2 text-sm text-muted-foreground">
      <span aria-hidden="true" className={`size-2 rounded-full ${tone}`} />
      {t(`live.state.${state}`)}
    </span>
  );
}
