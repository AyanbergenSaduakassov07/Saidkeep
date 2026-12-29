import { useQuery } from '@tanstack/react-query';
import { CalendarDays, CircleCheck, ListChecks, Plus, ShieldAlert } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { Breadcrumb } from '@/components/Breadcrumb';
import { ErrorNotice } from '@/components/ErrorNotice';
import {
  EmptyWorkspace,
  INSET_GROUP,
  NeedsAttention,
  RecentMeetings,
  UpcomingBrief,
} from '@/components/HomeBriefing';
import { MyWork } from '@/components/MyWork';
import {
  ActivityChart,
  BigStat,
  countThisWeek,
  SubLink,
  statLink,
} from '@/components/OverviewStats';
import { QualityIndicator } from '@/components/QualityIndicator';
import { Skeleton } from '@/components/ui/skeleton';
import { api } from '@/lib/api';
import { cn } from '@/lib/utils';

// Open = not yet settled; mirrors OPEN_*_STATUSES in backend/meetings/commitments.py.
const OPEN_STATUSES = new Set(['pending', 'open', 'in_progress', 'blocked']);
const PAGE = 'mx-auto max-w-5xl px-4 py-8 sm:px-8';

const CAPSULE =
  'inline-flex min-h-11 items-center gap-1.5 rounded-full bg-primary px-5 text-sm font-semibold text-primary-foreground transition-colors duration-200 ease-[cubic-bezier(.2,.8,.2,1)] hover:bg-primary/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 motion-reduce:transition-none';
const GLASS =
  'border-b border-white/50 dark:border-white/10 bg-background/70 backdrop-blur-xl backdrop-saturate-150 supports-[not(backdrop-filter:blur(1px))]:bg-background';
const SECTION_HEADING = 'text-xl font-semibold tracking-tight';

/** True once the element has scrolled out of view: drives the iOS large-title collapse. */
function useScrolledPast() {
  const ref = useRef<HTMLHeadingElement>(null);
  const [past, setPast] = useState(false);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const observer = new IntersectionObserver(([entry]) => setPast(!entry.isIntersecting));
    observer.observe(node);
    return () => observer.disconnect();
  });
  return [ref, past] as const;
}

function NewMeetingButton() {
  const { t } = useTranslation();
  return (
    <Link to="/meetings" className={CAPSULE}>
      <Plus aria-hidden="true" className="size-4" strokeWidth={2.5} />
      {t('dashboard.newMeeting')}
    </Link>
  );
}

const SEVERITY_TONE: Record<string, string> = {
  critical: 'bg-destructive/10 text-destructive',
  high: 'bg-destructive/10 text-destructive',
  medium: 'bg-warn-tint text-warn',
  low: 'bg-muted text-muted-foreground',
};

export function Dashboard() {
  const { t, i18n } = useTranslation();
  const [titleRef, collapsed] = useScrolledPast();
  const readerLang = (i18n.resolvedLanguage || i18n.language || 'en').split('-')[0].toLowerCase();
  const dashboard = useQuery({
    queryKey: ['dashboard', readerLang],
    queryFn: () => api.getDashboard(90, readerLang),
  });
  const meetings = useQuery({ queryKey: ['meetings'], queryFn: api.listMeetings });
  // shortcut: counts at most 500 open items (the API cap); add an open count to /api/dashboard if orgs outgrow it.
  const commitments = useQuery({
    queryKey: ['commitments', { limit: '500' }],
    queryFn: () => api.listCommitments({ limit: '500' }),
  });

  if (dashboard.isLoading || meetings.isLoading) {
    return (
      <div aria-busy="true" className={PAGE}>
        <span className="sr-only">{t('common.loading')}</span>
        <Skeleton className="h-9 w-32" />
        <Skeleton className="mt-1 h-4 w-56 max-w-full" />
        <div className="mt-6 grid gap-6 lg:grid-cols-[2fr_1fr]">
          <div className="space-y-6">
            <Skeleton className="h-24" />
            <div className="space-y-2">
              {[1, 2, 3].map((row) => (
                <Skeleton key={row} className="h-11" />
              ))}
            </div>
          </div>
          <div className="space-y-6">
            <Skeleton className="h-24" />
            <Skeleton className="h-28" />
          </div>
        </div>
      </div>
    );
  }

  if (dashboard.isError || meetings.isError || !dashboard.data) {
    return (
      <div className="mx-auto max-w-xl px-6 py-16">
        <ErrorNotice
          testId="dashboard-error"
          message={t('dashboard.loadFailed')}
          error={dashboard.error ?? meetings.error}
          onRetry={() => {
            void dashboard.refetch();
            void meetings.refetch();
          }}
        />
      </div>
    );
  }

  const data = dashboard.data;
  const meetingList = meetings.data ?? [];
  const quality = data.extraction_quality;
  const toReview = quality.low_confidence + quality.unsupported + quality.unverified;
  const openCommitments = (commitments.data?.items ?? []).filter((item) =>
    OPEN_STATUSES.has(item.status),
  ).length;
  const today = new Date().toLocaleDateString(i18n.language, {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    year: 'numeric',
  });

  return (
    <div data-testid="dashboard">
      {/* iOS large title: a glass bar with the small title takes over once the big one scrolls away. */}
      <div className="sticky top-0 z-20 h-0">
        {collapsed && (
          <div data-testid="overview-navbar" className={cn('h-14', GLASS)}>
            <div className="mx-auto flex h-full max-w-5xl items-center justify-between gap-3 px-4 sm:px-8">
              <p className="truncate text-[17px] font-semibold tracking-tight">
                {t('dashboard.executiveTitle')}
              </p>
              <NewMeetingButton />
            </div>
          </div>
        )}
      </div>
      <div className={PAGE}>
        <Breadcrumb items={[{ label: t('nav.groupWorkspace') }, { label: t('nav.dashboard') }]} />
        <header className="mt-2 flex flex-wrap items-end justify-between gap-4">
          <div className="min-w-0">
            <h1 ref={titleRef} className="text-[34px] font-bold leading-tight tracking-tight">
              {t('dashboard.executiveTitle')}
            </h1>
            <p className="mt-1 text-[15px] text-muted-foreground tabular-nums">
              {today} · {t('dashboard.periodShort', { days: data.period_days })}
            </p>
          </div>
          <NewMeetingButton />
        </header>

        {meetingList.length === 0 && <EmptyWorkspace />}

        <section className="mt-8" aria-labelledby="decisions-heading">
          <h2 id="decisions-heading" className="sr-only">
            {t('home.register')}
          </h2>
          <div className="grid gap-3 sm:grid-cols-2">
            <BigStat
              label={t('dashboard.statMeetings')}
              value={data.meetings_in_period}
              to="/meetings"
              testId="stat-meetings"
              icon={CalendarDays}
              iconTone="text-info"
            >
              {t('dashboard.thisWeek', { count: countThisWeek(meetingList) })}
            </BigStat>
            <BigStat
              label={t('dashboard.statApproved')}
              value={data.decisions_approved.value}
              to={statLink(data.decisions_approved).to}
              testId="stat-approved"
              icon={CircleCheck}
              iconTone="text-good"
              linkProps={statLink(data.decisions_approved)}
            >
              <SubLink
                stat={data.decisions_pending}
                testId="stat-pending"
                text={t('dashboard.awaiting', { count: data.decisions_pending.value })}
              />
              {' · '}
              <SubLink
                stat={data.decisions_reversed}
                testId="stat-reversed"
                text={t('dashboard.reversed', { count: data.decisions_reversed.value })}
              />
            </BigStat>
            <BigStat
              label={t('dashboard.statOpen')}
              value={openCommitments}
              to="/follow-ups"
              testId="stat-open-commitments"
              icon={ListChecks}
              iconTone="text-evergreen"
            >
              <SubLink
                stat={data.overdue_commitments}
                testId="stat-overdue"
                text={t('dashboard.overdue', { count: data.overdue_commitments.value })}
              />
            </BigStat>
            <BigStat
              label={t('dashboard.statEvidence')}
              value={toReview}
              to="/quality"
              testId="stat-evidence"
              icon={ShieldAlert}
              iconTone="text-warn"
              warn={toReview > 0}
            >
              {t('dashboard.requiresVerification')}
            </BigStat>
          </div>
        </section>

        <ActivityChart meetings={meetingList} />

        <NeedsAttention periodDays={data.period_days} />

        <div className="mt-12 grid gap-10 lg:grid-cols-[3fr_2fr]">
          <div className="min-w-0 space-y-8">
            <MyWork />
            {meetingList.length > 0 && <RecentMeetings meetings={meetingList} />}
          </div>
          <div className="min-w-0 space-y-6">
            <QualityIndicator quality={quality} />
            <UpcomingBrief />
          </div>
        </div>

        <div className="mt-12 grid gap-10 lg:grid-cols-2">
          <section aria-labelledby="risks-heading">
            <div className="flex items-center justify-between gap-3">
              <h2 id="risks-heading" className={SECTION_HEADING}>
                {t('dashboard.topRisks')}
              </h2>
              <span className="text-sm text-muted-foreground tabular-nums">
                <SubLink
                  stat={data.open_risks}
                  testId="stat-risks"
                  text={t('dashboard.openRisks', { count: data.open_risks.value })}
                />
              </span>
            </div>
            {data.top_risks.length === 0 ? (
              <p className="mt-2 text-sm text-muted-foreground">{t('dashboard.noRisks')}</p>
            ) : (
              <ul className={cn(INSET_GROUP, 'mt-3')} data-testid="top-risks">
                {data.top_risks.map((risk) => (
                  <li key={risk.id} className="flex min-h-[52px] items-start gap-3 px-4 py-3">
                    <span
                      className={cn(
                        'shrink-0 rounded-full px-2 py-0.5 text-xs font-semibold',
                        SEVERITY_TONE[risk.severity ?? 'low'] ?? SEVERITY_TONE.low,
                      )}
                    >
                      {t(`severity.${risk.severity ?? 'low'}`, risk.severity ?? '')}
                    </span>
                    <div className="min-w-0 flex-1">
                      {risk.title_translation && risk.title_translation !== risk.title ? (
                        <>
                          <p
                            lang={risk.title_translation_language ?? undefined}
                            data-testid="risk-title-translated"
                            className="text-sm font-medium"
                          >
                            {risk.title_translation}
                          </p>
                          <p
                            lang={risk.source_language ?? undefined}
                            data-testid="risk-title-original"
                            className="mt-0.5 text-xs text-muted-foreground"
                          >
                            {t('dashboard.originalTitle', { title: risk.title })}
                          </p>
                        </>
                      ) : (
                        <p className="text-sm font-medium">{risk.title}</p>
                      )}
                      {risk.meeting_id && (
                        <Link
                          to={`/meetings/${risk.meeting_id}`}
                          className="mt-0.5 inline-block text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
                        >
                          {risk.meeting_title}
                        </Link>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section aria-labelledby="people-heading">
            <h2 id="people-heading" className={SECTION_HEADING}>
              {t('dashboard.mostActive')}
            </h2>
            {data.most_active_people.length === 0 ? (
              <p className="mt-2 text-sm text-muted-foreground">{t('dashboard.noActivity')}</p>
            ) : (
              <ul className={cn(INSET_GROUP, 'mt-3')} data-testid="active-people">
                {data.most_active_people.map((person) => (
                  <li key={person.person_id}>
                    <Link
                      to={`/people/${encodeURIComponent(person.person_id)}`}
                      data-testid="person-row"
                      className="flex min-h-[52px] items-center gap-4 px-4 py-3 transition-colors duration-200 hover:bg-muted/60 focus-visible:ring-inset focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                    >
                      <span className="min-w-0 flex-1 truncate text-sm font-medium">
                        {person.name}
                      </span>
                      <dl className="flex shrink-0 gap-4 font-mono text-xs tabular-nums text-muted-foreground">
                        <div className="flex gap-1">
                          <dt>{t('dashboard.meetingsShort')}</dt>
                          <dd>{person.meetings}</dd>
                        </div>
                        <div className="flex gap-1">
                          <dt>{t('dashboard.decisionsShort')}</dt>
                          <dd>{person.decisions}</dd>
                        </div>
                        <div className="flex gap-1">
                          <dt>{t('dashboard.commitmentsShort')}</dt>
                          <dd>{person.commitments}</dd>
                        </div>
                      </dl>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
