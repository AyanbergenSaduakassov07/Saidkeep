import {
  AlertTriangle,
  CheckCircle2,
  CircleHelp,
  Gavel,
  Handshake,
  ListTodo,
  ShieldAlert,
} from 'lucide-react';
import type { MouseEventHandler } from 'react';
import { useTranslation } from 'react-i18next';
import type { ExtractedItem, PriorCommitmentMatch } from '@/lib/api';
import { formatTimestamp } from '@/lib/playback';
import { cn } from '@/lib/utils';
import { CitationTime } from './CitationTime';
import { PriorCommitmentBadge } from './PriorCommitmentNotice';

export type ItemKind = 'decision' | 'action' | 'risk' | 'commitment';

/**
 * Kind is a quiet label, not a coloured chip: colour on this card belongs to
 * the one status a reader must act on, the evidence check.
 */
const KIND_STYLES: Record<ItemKind, { icon: typeof CheckCircle2; labelKey: string }> = {
  decision: { icon: Gavel, labelKey: 'intelligence.kindDecision' },
  action: { icon: ListTodo, labelKey: 'intelligence.kindAction' },
  risk: { icon: ShieldAlert, labelKey: 'intelligence.kindRisk' },
  commitment: { icon: Handshake, labelKey: 'intelligence.kindCommitment' },
};

/**
 * Verification is the load-bearing signal on this card, so it never rides on
 * colour alone — each state pairs a tint with an icon and a word.
 */
const VERIFICATION_STYLES: Record<string, { badge: string; icon: typeof CheckCircle2 }> = {
  verified: { badge: 'bg-good-tint text-good', icon: CheckCircle2 },
  low_confidence: { badge: 'bg-warn-tint text-warn', icon: AlertTriangle },
  unsupported: { badge: 'bg-destructive/10 text-destructive', icon: ShieldAlert },
  unverified: { badge: 'bg-muted text-muted-foreground', icon: CircleHelp },
};

export function ItemCard({
  item,
  kind,
  isSelected,
  priorMatches,
  onSelect,
  onSeek,
}: {
  item: ExtractedItem;
  kind: ItemKind;
  isSelected?: boolean;
  priorMatches?: PriorCommitmentMatch[];
  onSelect?: MouseEventHandler<HTMLButtonElement>;
  onSeek?: (ms: number) => void;
}) {
  const { t } = useTranslation();
  const kindStyle = KIND_STYLES[kind];
  const KindIcon = kindStyle.icon;

  const verification =
    VERIFICATION_STYLES[item.verification_status] ?? VERIFICATION_STYLES.unverified;
  const VerificationIcon = verification.icon;
  const verificationLabel = t(
    `status.${item.verification_status === 'low_confidence' ? 'lowConfidence' : item.verification_status}`,
    t('status.unverified'),
  );

  // A claim the verifier could not support, or never checked, gets a banner —
  // never a card that reads like every other one.
  const needsAttention =
    item.verification_status === 'low_confidence' || item.verification_status === 'unsupported';

  return (
    <article
      id={onSelect ? `item-${kind}-${item.id}` : undefined}
      data-testid="item-card"
      data-kind={kind}
      data-selected={isSelected}
      data-verification={item.verification_status}
      className={cn(
        'rounded-[18px] border bg-card p-5 shadow-xs transition-[box-shadow,transform,background-color] duration-150 ease-out hover:-translate-y-px hover:shadow-sm motion-reduce:transition-none motion-reduce:hover:translate-y-0',
        // The border is part of the signal: a reader scanning a long list must
        // be able to see which cards need attention without reading each chip.
        item.verification_status === 'unsupported'
          ? 'border-destructive/40'
          : item.verification_status === 'low_confidence'
            ? 'border-warn/40'
            : 'border-border/70',
        isSelected && 'border-link/40 bg-accent/60',
      )}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
          <KindIcon aria-hidden="true" className="size-3.5" strokeWidth={1.75} />
          {t(kindStyle.labelKey)}
        </span>

        {item.supersedes_id && (
          <span
            data-testid="revisited-badge"
            className="rounded-md bg-link-tint px-2 py-0.5 text-xs font-medium text-link"
          >
            {t('status.revisited')}
          </span>
        )}

        {/* The single AI status on the card. Labelled as the AI check so it is never
            read as a person's approval, which has its own line below the title. */}
        <span
          data-testid="verification-status"
          title={t(
            `status.${item.verification_status === 'low_confidence' ? 'lowConfidenceHint' : `${item.verification_status}Hint`}`,
            '',
          )}
          className={cn(
            'ml-auto inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium',
            verification.badge,
          )}
        >
          <VerificationIcon aria-hidden="true" className="size-3.5" />
          <span className="sr-only">{t('status.aiCheck')}: </span>
          {verificationLabel}
        </span>
      </div>

      {needsAttention && (
        <p
          data-testid="attention-banner"
          className={cn(
            'mt-3 flex items-start gap-2 rounded-md px-3 py-2 text-xs font-medium',
            item.verification_status === 'unsupported'
              ? 'bg-destructive/10 text-destructive'
              : 'bg-warn-tint text-warn',
          )}
        >
          <VerificationIcon aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
          {t(
            item.verification_status === 'unsupported'
              ? 'status.unsupportedHint'
              : 'status.lowConfidenceHint',
          )}
        </p>
      )}

      {/* Meeting content: never translated, so it carries no t() call. */}
      <h3
        className="mt-3 font-display text-base font-semibold leading-snug"
        data-testid="item-title"
      >
        {onSelect ? (
          <button
            type="button"
            aria-haspopup="dialog"
            data-testid="item-inspect"
            onClick={onSelect}
            className="min-h-11 rounded-sm text-left hover:text-link focus-visible:outline-2 focus-visible:outline-ring"
          >
            {item.title}
          </button>
        ) : (
          item.title
        )}
      </h3>
      {kind === 'decision' && item.status && (
        <p data-testid="item-decision-status" className="mt-1 text-sm text-muted-foreground">
          {t('record.decisionStatus', {
            status: t(`decisionRecord.state.${item.status}`, item.status),
          })}
        </p>
      )}
      {item.owner_name && (
        <p className="mt-1 text-sm text-muted-foreground">
          {t('record.ownedBy', { name: item.owner_name })}
        </p>
      )}
      {item.description && (
        <p className="mt-1 whitespace-pre-line text-sm text-muted-foreground">{item.description}</p>
      )}
      {priorMatches && priorMatches.length > 0 && (
        <PriorCommitmentBadge match={priorMatches[0]} />
      )}

      {onSelect && item.source_start_ms !== null && (
        <div className="mt-3">
          <ItemSource item={item} onSeek={onSeek} />
        </div>
      )}
      {!onSelect && <ItemEvidence item={item} />}
    </article>
  );
}

function ItemSource({ item, onSeek }: { item: ExtractedItem; onSeek?: (ms: number) => void }) {
  const { t } = useTranslation();
  const ms = item.source_start_ms;
  if (ms === null) return null;
  return (
    <CitationTime
      ms={ms}
      prefix={t('record.source')}
      className="min-h-9 rounded-full bg-link/10 px-3 text-link hover:bg-link/15 hover:text-link"
      onSeek={onSeek && (() => onSeek(ms))}
    />
  );
}

export function ItemEvidence({
  item,
  onSeek,
}: {
  item: ExtractedItem;
  onSeek?: (ms: number) => void;
}) {
  const { t } = useTranslation();
  const { source_start_ms: start, source_end_ms: end } = item;
  const verdictKey =
    item.verification_status in VERIFICATION_STYLES ? item.verification_status : 'unverified';
  const confidence =
    item.extraction_confidence === null ? null : Math.round(item.extraction_confidence * 100);
  const verificationScore =
    item.verification_score === null ? null : Math.round(item.verification_score * 100);
  return (
    <>
      {item.source_segment_text ? (
        <blockquote className="mt-4 rounded-xl bg-muted/70 px-4 py-3 font-serif text-[15px] leading-relaxed italic text-foreground/80">
          <span className="sr-only">{t('intelligence.source')}: </span>
          <span data-testid="item-quote">{item.source_segment_text}</span>
        </blockquote>
      ) : (
        <p className="mt-3 text-sm text-destructive">{t('intelligence.noSource')}</p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2">
        <ItemSource item={item} onSeek={onSeek} />
        {(confidence !== null || verificationScore !== null || start !== null) && (
          <details className="group text-xs text-muted-foreground">
            <summary
              data-testid="evidence-details"
              className="w-fit cursor-pointer rounded-sm select-none hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring"
            >
              {t('status.evidenceDetails')}
            </summary>
            {/* Two numbers on purpose: a model 94% sure of a claim the transcript
              does not support is exactly the case worth showing both for. */}
            <dl className="mt-2 grid max-w-sm grid-cols-[1fr_auto] gap-x-4 gap-y-1">
              {start !== null && (
                <>
                  <dt>{t('status.citedSpan')}</dt>
                  <dd
                    data-testid="evidence-span"
                    className="flex items-center gap-1 text-foreground"
                  >
                    <CitationTime
                      ms={start}
                      onSeek={onSeek && (() => onSeek(start))}
                      className="-mx-2"
                    />
                    {end !== null && (
                      <>
                        <span aria-hidden="true">–</span>
                        <CitationTime
                          ms={end}
                          onSeek={onSeek && (() => onSeek(end))}
                          label={t('player.seekTo', { time: formatTimestamp(end) })}
                        />
                      </>
                    )}
                  </dd>
                </>
              )}
              {confidence !== null && (
                <>
                  <dt>{t('status.extractionConfidence')}</dt>
                  <dd
                    data-testid="confidence-badge"
                    className="font-mono tabular-nums text-foreground"
                  >
                    {confidence}%
                  </dd>
                </>
              )}
              {verificationScore !== null && (
                <>
                  <dt title={t('status.verificationScoreHint')}>{t('status.verifierScore')}</dt>
                  <dd
                    data-testid="verification-score"
                    data-score={item.verification_score}
                    className="font-mono tabular-nums text-foreground"
                  >
                    {verificationScore}%
                  </dd>
                </>
              )}
            </dl>
            <p data-testid="evidence-verdict" className="mt-2 max-w-sm">
              {t(`status.verdict.${verdictKey}`)}
            </p>
          </details>
        )}
      </div>
    </>
  );
}
