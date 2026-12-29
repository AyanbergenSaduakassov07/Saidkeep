import { Pause, Play } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import WaveSurfer from 'wavesurfer.js';
import RegionsPlugin from 'wavesurfer.js/dist/plugins/regions.esm.js';
import { formatTimestamp, usePlayback } from '@/lib/playback';

interface PlayerBarProps {
  audioUrl: string;
  /** Citation times to mark on the waveform, in ms. */
  citations: Array<{ id: string; startMs: number; endMs: number }>;
  /** Fallback used for the total-time readout until the media decodes. */
  fallbackDurationMs?: number;
}

/**
 * Full-width bottom bar: waveform, transport, elapsed/total.
 *
 * Owns the only WaveSurfer instance on the page. Seeks arrive through the
 * playback store rather than as props, so a citation anywhere in the tree can
 * drive it without threading a callback down.
 */
export function PlayerBar({ audioUrl, citations, fallbackDurationMs = 0 }: PlayerBarProps) {
  const { t } = useTranslation();
  const containerRef = useRef<HTMLDivElement>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const waveRef = useRef<WaveSurfer | null>(null);
  const regionsRef = useRef<ReturnType<typeof RegionsPlugin.create> | null>(null);
  const appliedSeekTokenRef = useRef(-1);
  const [canPlay, setCanPlay] = useState(false);
  const [waveReady, setWaveReady] = useState(false);
  const [failed, setFailed] = useState(false);

  const {
    seekMs,
    seekToken,
    durationMs,
    positionMs,
    isPlaying,
    setDuration,
    setPosition,
    setPlaying,
  } = usePlayback();

  // Build the instance once per audio source.
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    // Tearing down an instance aborts its in-flight fetch and decode, which
    // wavesurfer reports as an error. Under StrictMode that happens on every
    // mount, so an unguarded handler shows "audio unavailable" over a waveform
    // that loaded perfectly well. Only errors from the live instance count.
    let disposed = false;

    const audio = new Audio();
    audio.preload = 'metadata';
    audioRef.current = audio;
    appliedSeekTokenRef.current = -1;

    const syncDuration = () => {
      if (disposed) return;
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        setDuration(Math.round(audio.duration * 1000));
        setCanPlay(true);
      }
    };
    const onCanPlay = () => {
      if (disposed) return;
      setCanPlay(true);
      setFailed(false);
      syncDuration();
    };
    const onTimeUpdate = () => {
      if (!disposed) setPosition(Math.round(audio.currentTime * 1000));
    };
    const onPlay = () => {
      if (!disposed) setPlaying(true);
    };
    const onPause = () => {
      if (!disposed) setPlaying(false);
    };
    const onEnded = () => {
      if (!disposed) setPlaying(false);
    };
    const onError = () => {
      if (disposed) return;
      setCanPlay(false);
      setWaveReady(false);
      setPlaying(false);
      setFailed(true);
    };

    audio.addEventListener('loadedmetadata', syncDuration);
    audio.addEventListener('durationchange', syncDuration);
    audio.addEventListener('canplay', onCanPlay);
    audio.addEventListener('timeupdate', onTimeUpdate);
    audio.addEventListener('play', onPlay);
    audio.addEventListener('pause', onPause);
    audio.addEventListener('ended', onEnded);
    audio.addEventListener('error', onError);

    const regions = RegionsPlugin.create();
    const style = getComputedStyle(document.documentElement);
    const read = (token: string, fallback: string) =>
      style.getPropertyValue(token).trim()
        ? `hsl(${style.getPropertyValue(token).trim()})`
        : fallback;

    const wave = WaveSurfer.create({
      container,
      media: audio,
      height: 40,
      waveColor: read('--sage', '#a9bfb0'),
      progressColor: read('--link', '#39765f'),
      cursorColor: read('--primary', '#172c26'),
      cursorWidth: 2,
      barWidth: 2,
      barGap: 2,
      barRadius: 2,
      normalize: true,
      plugins: [regions],
    });

    waveRef.current = wave;
    regionsRef.current = regions;

    wave.on('ready', () => {
      if (disposed) return;
      setWaveReady(true);
      setCanPlay(true);
      setFailed(false);
      const duration = wave.getDuration();
      if (Number.isFinite(duration) && duration > 0) {
        setDuration(Math.round(duration * 1000));
        if (audio.currentTime > 0) {
          wave
            .getRenderer()
            .renderProgress(Math.min(1, audio.currentTime / duration), !audio.paused);
        }
      }
    });
    wave.on('error', () => {
      if (!disposed) setFailed(true);
    });

    // Set src after WaveSurfer.create so its constructor does not schedule a
    // microtask load(), then pass the resolved audio.src so prevSrc matches.
    audio.src = audioUrl;
    wave.load(audio.src).catch(() => {
      if (!disposed) setFailed(true);
    });

    return () => {
      disposed = true;
      wave.destroy();
      waveRef.current = null;
      regionsRef.current = null;
      audio.removeEventListener('loadedmetadata', syncDuration);
      audio.removeEventListener('durationchange', syncDuration);
      audio.removeEventListener('canplay', onCanPlay);
      audio.removeEventListener('timeupdate', onTimeUpdate);
      audio.removeEventListener('play', onPlay);
      audio.removeEventListener('pause', onPause);
      audio.removeEventListener('ended', onEnded);
      audio.removeEventListener('error', onError);
      audio.pause();
      audio.removeAttribute('src');
      audio.load();
      audioRef.current = null;
      appliedSeekTokenRef.current = -1;
      setCanPlay(false);
      setWaveReady(false);
      setFailed(false);
      setPlaying(false);
    };
  }, [audioUrl, setDuration, setPosition, setPlaying]);

  // Mark every citation on the waveform once the media has decoded.
  useEffect(() => {
    const regions = regionsRef.current;
    if (!waveReady || !regions) return;
    regions.clearRegions();
    const style = getComputedStyle(document.documentElement);
    // Evidence markers use brand Evergreen: a citation is a source, not a verdict.
    const mark = style.getPropertyValue('--link').trim();
    for (const citation of citations) {
      regions.addRegion({
        id: citation.id,
        start: citation.startMs / 1000,
        end: Math.max(citation.endMs, citation.startMs + 250) / 1000,
        color: mark ? `hsl(${mark} / 0.18)` : 'rgba(57, 118, 95, 0.18)',
        drag: false,
        resize: false,
      });
    }
  }, [waveReady, citations]);

  // Respond to seek requests from anywhere on the page, applying each seekToken at most once.
  useEffect(() => {
    if ((!canPlay && !waveReady) || seekMs === null || seekToken === appliedSeekTokenRef.current) {
      return;
    }
    const targetSec = Math.max(0, seekMs / 1000);
    const wave = waveRef.current;
    const audio = audioRef.current;
    if (waveReady && wave) {
      const total = wave.getDuration();
      if (total > 0) wave.seekTo(Math.min(1, targetSec / total));
    } else if (audio) {
      const total = audio.duration;
      audio.currentTime =
        Number.isFinite(total) && total > 0 ? Math.min(total, targetSec) : targetSec;
    }
    appliedSeekTokenRef.current = seekToken;
    setPosition(seekMs);
  }, [seekToken, seekMs, canPlay, waveReady, setPosition]);

  const handleToggle = () => {
    const audio = audioRef.current;
    if (!audio) return;
    if (audio.paused) {
      audio.play().catch(() => {
        if (audioRef.current === audio) setPlaying(false);
      });
    } else {
      audio.pause();
    }
  };

  const ready = canPlay || waveReady;
  const total = durationMs || fallbackDurationMs;

  return (
    <div
      id="player-bar"
      data-testid="player-bar"
      data-ready={ready}
      data-position-ms={positionMs}
      // Floating glass capsule, inset from the edges like a mini-player; content scrolls beneath it.
      className="absolute inset-x-3 bottom-3 z-30 rounded-[28px] border border-white/50 dark:border-white/10 bg-background/70 px-2.5 py-2 shadow-lg shadow-foreground/5 backdrop-blur-xl backdrop-saturate-150 supports-[not(backdrop-filter:blur(1px))]:bg-background sm:inset-x-6 sm:px-3"
    >
      <div className="flex items-center gap-3 sm:gap-4">
        <button
          type="button"
          data-testid="player-toggle"
          disabled={!ready}
          aria-label={isPlaying ? t('player.pause') : t('player.play')}
          onClick={handleToggle}
          className="flex size-11 shrink-0 items-center justify-center rounded-full bg-link text-primary-foreground shadow-sm transition-[opacity,transform] duration-200 ease-[cubic-bezier(.2,.8,.2,1)] hover:opacity-90 active:scale-95 motion-reduce:transition-none disabled:opacity-40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background"
        >
          {isPlaying ? (
            <Pause aria-hidden="true" className="size-5 fill-current" />
          ) : (
            <Play aria-hidden="true" className="ml-0.5 size-5 fill-current" />
          )}
        </button>

        <div className="min-w-0 flex-1">
          <div ref={containerRef} aria-hidden="true" />
          {failed && !canPlay && (
            <p className="text-xs text-destructive">{t('player.unavailable')}</p>
          )}
          {!waveReady && !failed && (
            <p className="text-xs text-muted-foreground">{t('player.loading')}</p>
          )}
        </div>

        <p
          data-testid="player-time"
          aria-live="off"
          className="shrink-0 pr-3 font-mono text-xs tabular-nums text-muted-foreground"
        >
          <span data-testid="player-elapsed">{formatTimestamp(positionMs)}</span>
          {' / '}
          {formatTimestamp(total)}
        </p>
      </div>
    </div>
  );
}
