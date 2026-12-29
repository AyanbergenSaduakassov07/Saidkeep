import type { TFunction } from 'i18next';
import { History } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import type { PriorCommitmentMatch } from '@/lib/api';

export function formatPriorWhen(t: TFunction, daysAgo: number | null): string {
  if (daysAgo !== null && daysAgo >= 14) {
    return t('record.memory.promisedWeeksAgo', { count: Math.round(daysAgo / 7) });
  }
  if (daysAgo !== null && daysAgo >= 1) {
    return t('record.memory.promisedDaysAgo', { count: daysAgo });
  }
  return t('record.memory.promisedEarlier');
}

export function PriorCommitmentBadge({ match }: { match: PriorCommitmentMatch }) {
  const { t } = useTranslation();
  const when = formatPriorWhen(t, match.days_ago);
  const where = match.prior_meeting_title
    ? t('record.memory.promisedIn', { meeting: match.prior_meeting_title })
    : '';
  const href = `/meetings/${encodeURIComponent(match.prior_meeting_id)}#item-commitment-${encodeURIComponent(match.prior_id)}`;

  return (
    <Link
      to={href}
      data-testid="prior-commitment-badge"
      className="mt-2 inline-flex max-w-full items-center gap-1.5 rounded-md bg-link-tint px-2.5 py-1 text-xs font-medium text-link transition-colors hover:bg-link/15 focus-visible:outline-2 focus-visible:outline-ring"
    >
      <History aria-hidden="true" className="size-3.5 shrink-0" />
      <span className="truncate">
        {when}
        {where ? ` ${where}` : ''}
      </span>
    </Link>
  );
}

export function PriorCommitmentsList({
  matches,
  onNavigate,
}: {
  matches: PriorCommitmentMatch[];
  onNavigate?: () => void;
}) {
  const { t } = useTranslation();
  if (!matches.length) return null;

  return (
    <section data-testid="prior-commitments-section">
      <h2 className="text-base font-semibold">{t('record.memory.earlierSection')}</h2>
      <ul className="mt-2 divide-y divide-border border-y border-border">
        {matches.map((match) => {
          const href = `/meetings/${encodeURIComponent(match.prior_meeting_id)}#item-commitment-${encodeURIComponent(match.prior_id)}`;
          return (
            <li key={match.prior_id} className="space-y-1 py-2.5 text-sm">
              <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                <Link
                  to={href}
                  className="font-medium text-link underline-offset-4 hover:underline"
                  onClick={(event) => {
                    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                    onNavigate?.();
                  }}
                >
                  {match.prior_meeting_title || t('record.memory.promisedEarlier')}
                </Link>
                <span className="text-xs text-muted-foreground">
                  {formatPriorWhen(t, match.days_ago)}
                </span>
              </div>
              <p className="text-foreground/85">{match.prior_text}</p>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
