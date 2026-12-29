import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  BookMarked,
  Building2,
  Check,
  ChevronsLeft,
  ChevronsRight,
  ClipboardCheck,
  FileText,
  FileUp,
  Gavel,
  Globe,
  LayoutDashboard,
  ListChecks,
  LogOut,
  type LucideIcon,
  Moon,
  Plus,
  Radio,
  Search,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Sun,
  Upload,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { NavLink, useNavigate } from 'react-router-dom';
import { Logo } from '@/brand/Logo';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { languageName, SUPPORTED_LANGUAGES } from '@/i18n';
import { api, type Dashboard } from '@/lib/api';
import { useTheme } from '@/lib/theme';
import { cn } from '@/lib/utils';
import { countQueued, endSession, rememberSignedIn } from '@/lib/uploadQueue';

interface NavItem {
  to: string;
  icon: LucideIcon;
  labelKey: string;
}

// Grouped by objective. Only routes that exist: no Inbox, org switcher or Analytics until they do.
export const NAV_GROUPS: Array<{ labelKey: string; items: NavItem[] }> = [
  {
    labelKey: 'nav.groupWorkspace',
    items: [
      { to: '/dashboard', icon: LayoutDashboard, labelKey: 'nav.dashboard' },
      { to: '/meetings', icon: ListChecks, labelKey: 'nav.meetings' },
      { to: '/brief', icon: FileText, labelKey: 'nav.prepare' },
      { to: '/live', icon: Radio, labelKey: 'nav.live' },
    ],
  },
  {
    labelKey: 'nav.groupGovernance',
    items: [
      { to: '/decisions', icon: Gavel, labelKey: 'nav.decisions' },
      { to: '/follow-ups', icon: ClipboardCheck, labelKey: 'nav.commitments' },
      { to: '/risks', icon: ShieldAlert, labelKey: 'nav.risks' },
      { to: '/quality', icon: ShieldCheck, labelKey: 'nav.evidence' },
    ],
  },
  {
    labelKey: 'nav.groupIntelligence',
    items: [
      { to: '/copilot', icon: Sparkles, labelKey: 'nav.copilot' },
      { to: '/library', icon: BookMarked, labelKey: 'nav.library' },
    ],
  },
];

const NEW_ITEMS: NavItem[] = [
  { to: '/meetings', icon: Upload, labelKey: 'nav.newMeeting' },
  { to: '/live', icon: Radio, labelKey: 'nav.newLive' },
  { to: '/library', icon: FileUp, labelKey: 'nav.newDocument' },
  { to: '/brief', icon: FileText, labelKey: 'nav.prepareBrief' },
];

const rowClass =
  'flex h-11 w-full items-center gap-3 rounded-xl pointer-fine:h-10 px-3 text-[15px] transition-colors duration-150 ease-spring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring';
const quietRow = 'text-foreground/80 hover:bg-foreground/[0.05] hover:text-foreground';

interface NavCount {
  value: number;
  overdue: boolean;
}

/** Counts come from the dashboard query Home already runs; red only when they count overdue items. */
function navCounts(data: Dashboard | undefined): Record<string, NavCount> {
  if (!data) return {};
  const counts: Record<string, NavCount> = {
    '/meetings': { value: data.meetings_in_period, overdue: false },
    '/decisions': {
      value: data.decisions_approved.value + data.decisions_pending.value,
      overdue: false,
    },
    '/follow-ups': { value: data.overdue_commitments.value, overdue: true },
    '/risks': { value: data.open_risks.value, overdue: false },
  };
  return Object.fromEntries(Object.entries(counts).filter(([, count]) => count.value > 0));
}

function NavRow({
  to,
  icon: Icon,
  labelKey,
  count,
  rail,
}: NavItem & { count?: NavCount; rail?: boolean }) {
  const { t } = useTranslation();
  const label = t(labelKey);
  return (
    <NavLink
      to={to}
      title={rail ? label : undefined}
      aria-label={rail ? label : undefined}
      className={({ isActive }) =>
        cn(
          rowClass,
          rail && 'relative justify-center px-0',
          isActive ? 'bg-link-tint font-medium text-link' : quietRow,
        )
      }
    >
      <Icon aria-hidden="true" className="size-[17px] shrink-0" strokeWidth={1.75} />
      {!rail && <span className="truncate">{label}</span>}
      {count && (
        <span
          data-testid={`nav-count-${to.slice(1)}`}
          data-value={count.value}
          className={cn(
            'font-mono text-[12px] tabular-nums',
            rail ? 'absolute right-0.5 top-0' : 'ml-auto',
            count.overdue ? 'font-semibold text-destructive' : 'text-muted-foreground',
          )}
        >
          {count.value}
          {count.overdue && <span className="sr-only"> {t('nav.overdue')}</span>}
        </span>
      )}
    </NavLink>
  );
}

function NewMenu({ rail }: { rail?: boolean }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        data-testid="new-menu"
        title={rail ? t('nav.new') : undefined}
        aria-label={rail ? t('nav.new') : undefined}
        className="flex h-11 w-full items-center justify-center gap-1.5 rounded-full bg-primary text-[15px] font-medium transition-colors duration-150 ease-spring text-primary-foreground hover:bg-primary/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        <Plus aria-hidden="true" className="size-4" />
        {!rail && t('nav.new')}
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-52">
        {NEW_ITEMS.map(({ to, icon: Icon, labelKey }) => (
          <DropdownMenuItem key={labelKey} onSelect={() => navigate(to)} className="gap-2">
            <Icon aria-hidden="true" className="size-4" />
            {t(labelKey)}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Quick switch between the translated interfaces; any other language lives in Settings. */
function LanguageMenu() {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger data-testid="language-menu" className={cn(rowClass, quietRow)}>
        <Globe aria-hidden="true" className="size-4 shrink-0" />
        <span className="sr-only">{t('nav.language')}: </span>
        <span className="truncate" lang={i18n.language}>
          {languageName(i18n.language, i18n.language)}
        </span>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="right" align="end" className="w-52">
        {SUPPORTED_LANGUAGES.map(({ code, name }) => (
          <DropdownMenuItem
            key={code}
            lang={code}
            onSelect={() => void i18n.changeLanguage(code)}
            className="justify-between"
          >
            {name}
            {i18n.language === code && (
              <Check aria-label={t('settings.current')} className="size-4" />
            )}
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => navigate('/settings/language')}>
          {t('nav.moreLanguages')}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** Quick flip between light and dark; System lives in Settings. */
function ThemeToggle() {
  const { t } = useTranslation();
  const { isDark, setTheme } = useTheme();
  const label = isDark ? t('nav.lightMode') : t('nav.darkMode');
  const Icon = isDark ? Sun : Moon;
  return (
    <button
      type="button"
      onClick={() => setTheme(isDark ? 'light' : 'dark')}
      aria-label={label}
      title={label}
      data-testid="theme-toggle"
      className="flex size-11 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors duration-150 ease-spring hover:bg-foreground/[0.05] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring pointer-fine:size-10"
    >
      <Icon aria-hidden="true" className="size-[17px]" strokeWidth={1.75} />
    </button>
  );
}

function SignOutRow() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const session = useQuery({ queryKey: ['session'], queryFn: api.getSession });
  const logout = useMutation({
    mutationFn: api.logout,
    // Queued audio goes as soon as the user chooses to leave, even if the request then fails.
    onMutate: async () => {
      rememberSignedIn(false);
      // Blocked storage must not keep the user signed in: there is no queue to clear then.
      await endSession().catch((error: unknown) => console.warn('Upload queue not cleared', error));
    },
    // Refetch the session first so the gate swaps to the login screen, then
    // drop cached meeting data so it is not sitting in memory behind it.
    onSuccess: async () => {
      await queryClient.resetQueries({ queryKey: ['session'] });
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== 'session' });
    },
  });

  // No key configured means there is nothing to sign out of.
  if (!session.data?.auth_required) return null;
  return (
    <button
      type="button"
      disabled={logout.isPending}
      onClick={async () => {
        const unsent = await countQueued().catch(() => 0);
        if (unsent && !window.confirm(t('uploadQueue.signOutConfirm'))) return;
        logout.mutate();
      }}
      className={cn(rowClass, quietRow)}
    >
      <LogOut aria-hidden="true" className="size-4 shrink-0" />
      {t('auth.signOut')}
    </button>
  );
}

interface SidebarProps {
  /** `rail` is the 768-1023px icon strip; `overlay` is the full sidebar opened over the page. */
  mode?: 'full' | 'rail' | 'overlay';
  onHide: () => void;
  onSearch: () => void;
}

/** 224px labelled sidebar on a dimmer surface (or a 56px icon rail). Visibility is owned by the shell. */
export function Sidebar({ mode = 'full', onHide, onSearch }: SidebarProps) {
  const { t } = useTranslation();
  const isMac = /Mac|iPhone|iPad/.test(navigator.userAgent);
  const rail = mode === 'rail';
  const overlay = mode === 'overlay';
  const dashboard = useQuery({ queryKey: ['dashboard'], queryFn: () => api.getDashboard() });
  const counts = navCounts(dashboard.data);
  const hideLabel = rail ? t('nav.menu') : overlay ? t('nav.closeMenu') : t('nav.hideSidebar');
  const HideIcon = rail ? ChevronsRight : ChevronsLeft;

  return (
    <nav
      aria-label={t('nav.primary')}
      data-testid="sidebar"
      data-mode={mode}
      className={cn(
        'glass m-2 flex shrink-0 flex-col overflow-hidden rounded-panel',
        rail ? 'w-14' : 'w-60',
      )}
    >
      <div className={cn('flex h-14 items-center gap-2', rail ? 'justify-center' : 'px-4')}>
        {!rail && (
          <NavLink
            to="/dashboard"
            className="flex min-w-0 flex-1 items-center rounded-md px-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Logo className="gap-2.5 [&>span]:text-[21px] [&_svg]:size-7" />
          </NavLink>
        )}
        <button
          type="button"
          onClick={onHide}
          aria-label={hideLabel}
          title={overlay || rail ? hideLabel : `${hideLabel} (${isMac ? '⌘' : 'Ctrl'}\\)`}
          data-testid={rail ? 'show-sidebar' : undefined}
          className="flex size-11 items-center justify-center rounded-full text-muted-foreground transition-colors duration-150 ease-spring hover:bg-foreground/[0.05] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <HideIcon aria-hidden="true" className="size-4" />
        </button>
      </div>

      <div className={cn('space-y-2', rail ? 'px-2' : 'px-4')}>
        {/* No org name in the API yet: a static label, not a switcher. */}
        {!rail && (
          <p
            data-testid="workspace-label"
            className="flex h-11 items-center gap-3 rounded-2xl bg-foreground/[0.04] px-3 text-[15px] font-medium"
          >
            <Building2
              aria-hidden="true"
              className="size-[17px] shrink-0 text-muted-foreground"
              strokeWidth={1.75}
            />
            <span className="truncate">{t('nav.workspace')}</span>
          </p>
        )}
        <div className={rail ? undefined : 'pt-2'}>
          <NewMenu rail={rail} />
        </div>
        <button
          type="button"
          onClick={onSearch}
          aria-label={t('nav.search')}
          title={`${t('nav.search')} (${isMac ? '⌘' : 'Ctrl'}K)`}
          data-testid="open-palette"
          className={cn(
            rowClass,
            quietRow,
            'rounded-full text-muted-foreground',
            rail && 'justify-center px-0',
          )}
        >
          <Search aria-hidden="true" className="size-[17px] shrink-0" strokeWidth={1.75} />
          {!rail && (
            <>
              <span className="flex-1 text-left">{t('nav.search')}</span>
              <kbd className="font-sans text-[12px] text-muted-foreground">
                {isMac ? '⌘K' : 'Ctrl K'}
              </kbd>
            </>
          )}
        </button>
      </div>

      <div
        className={cn(
          'mt-4 min-h-0 flex-1 overflow-y-auto pb-4',
          rail ? 'space-y-3 px-2' : 'space-y-4 px-4',
        )}
      >
        {NAV_GROUPS.map((group) => (
          <div key={group.labelKey}>
            {!rail && (
              <p className="mb-1.5 px-3 text-[12px] font-medium uppercase tracking-[0.06em] text-muted-foreground">
                {t(group.labelKey)}
              </p>
            )}
            <ul className="space-y-0.5">
              {group.items.map((item) => (
                <li key={item.to}>
                  <NavRow {...item} count={counts[item.to]} rail={rail} />
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>

      <div className={cn('space-y-0.5', rail ? 'p-2' : 'px-4 pb-4')}>
        <div className={cn('mb-2 border-t border-border', !rail && 'mx-1')} />
        <NavRow to="/settings" icon={Settings} labelKey="nav.settings" rail={rail} />
        {!rail && (
          <div className="flex items-center gap-1">
            <div className="min-w-0 flex-1">
              <LanguageMenu />
            </div>
            <ThemeToggle />
          </div>
        )}
        {!rail && <SignOutRow />}
      </div>
    </nav>
  );
}
