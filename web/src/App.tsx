import { Menu } from 'lucide-react';
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { useTranslation } from 'react-i18next';
import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { Logo } from '@/brand/Logo';
import { cn } from '@/lib/utils';
import { AuthGate } from './components/AuthGate';
import { BottomTabs } from './components/BottomTabs';
import { CommandPalette } from './components/CommandPalette';
import { Sidebar } from './components/Sidebar';
import { Toaster } from './components/ui/toaster';
import { UploadQueue } from './components/UploadQueue';
import { AuditLog } from './routes/AuditLog';
import { Commitments } from './routes/Commitments';
import { Dashboard } from './routes/Dashboard';
import { DecisionRecord } from './routes/DecisionRecord';
import { GuestAgreed } from './routes/GuestAgreed';
import { GlossarySettings } from './routes/GlossarySettings';
import { IntegrationsSettings } from './routes/IntegrationsSettings';
import { Library } from './routes/Library';
import { LiveHost } from './routes/LiveHost';
import { LiveViewer } from './routes/LiveViewer';
import { MeetingDetail } from './routes/MeetingDetail';
import { MeetingsList } from './routes/MeetingsList';
import { OrgCopilot } from './routes/OrgCopilot';
import { PersonRecord } from './routes/PersonRecord';
import { PrepareBrief } from './routes/PrepareBrief';
import { PrivacySettings } from './routes/PrivacySettings';
import { Register } from './routes/Register';
import { LanguageSettings, SettingsLayout } from './routes/Settings';

export default function App() {
  return (
    <Routes>
      {/* Guest caption viewers hold a join token, not the API key. */}
      <Route path="/watch/:sessionId" element={<LiveViewer />} />
      {/* Agreed-points guests hold a link token too. */}
      <Route path="/guest/agreed/:token" element={<GuestAgreed />} />
      <Route path="*" element={<Shell />} />
    </Routes>
  );
}

const SIDEBAR_KEY = 'saidkeep:sidebar';

function LegacyCommitments() {
  const { search, hash } = useLocation();
  return <Navigate to={{ pathname: '/follow-ups', search, hash }} replace />;
}

function readSidebarHidden(): boolean {
  try {
    const stored = localStorage.getItem(SIDEBAR_KEY);
    if (stored) return stored === 'hidden';
  } catch {
    // Storage blocked: fall through to the width default.
  }
  return false;
}

type Layout = 'phone' | 'tablet' | 'desktop';

function subscribeToLayout(callback: () => void) {
  const queries = [
    window.matchMedia('(max-width: 767px)'),
    window.matchMedia('(max-width: 1023px)'),
  ];
  for (const query of queries) query.addEventListener('change', callback);
  return () => {
    for (const query of queries) query.removeEventListener('change', callback);
  };
}

/** phone < 768 (bottom tabs, overlay menu), tablet 768-1023 (icon rail), desktop >= 1024. */
function currentLayout(): Layout {
  if (window.matchMedia('(max-width: 767px)').matches) return 'phone';
  return window.matchMedia('(max-width: 1023px)').matches ? 'tablet' : 'desktop';
}

/** Sidebar visibility, remembered per browser; ⌘\ toggles it, ⌘K opens the palette. */
function useShellShortcuts() {
  const [sidebarHidden, setSidebarHidden] = useState(readSidebarHidden);
  const [paletteOpen, setPaletteOpen] = useState(false);

  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_KEY, sidebarHidden ? 'hidden' : 'shown');
    } catch {
      // Storage blocked: the choice just will not survive a reload.
    }
  }, [sidebarHidden]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey)) return;
      if (event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setPaletteOpen((open) => !open);
      } else if (event.key === '\\') {
        event.preventDefault();
        setSidebarHidden((hidden) => !hidden);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  return { sidebarHidden, setSidebarHidden, paletteOpen, setPaletteOpen };
}

function subscribeToOnlineStatus(callback: () => void) {
  window.addEventListener('online', callback);
  window.addEventListener('offline', callback);
  return () => {
    window.removeEventListener('online', callback);
    window.removeEventListener('offline', callback);
  };
}

function Shell() {
  const { t } = useTranslation();
  const { sidebarHidden, setSidebarHidden, paletteOpen, setPaletteOpen } = useShellShortcuts();
  const online = useSyncExternalStore(subscribeToOnlineStatus, () => navigator.onLine);
  const layout = useSyncExternalStore(subscribeToLayout, currentLayout);
  const { pathname } = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const overlayRef = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const inlineSidebar = layout === 'desktop' && !sidebarHidden;
  // Phones get a header bar above the scroller; a hidden desktop sidebar leaves a floating button.
  const floatingButton = layout === 'desktop' && sidebarHidden;
  const overlayOpen = menuOpen && layout !== 'desktop';

  // biome-ignore lint/correctness/useExhaustiveDependencies: pathname is the trigger, not a value read here.
  useEffect(() => setMenuOpen(false), [pathname, layout]);

  useEffect(() => {
    if (!overlayOpen) return;
    const origin = opener.current;
    overlayRef.current?.querySelector<HTMLElement>('a, button')?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMenuOpen(false);
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      origin?.focus();
    };
  }, [overlayOpen]);

  const openMenu = () => {
    opener.current = document.activeElement as HTMLElement | null;
    if (layout === 'desktop') setSidebarHidden(false);
    else setMenuOpen(true);
  };

  return (
    <AuthGate>
      <div className="flex h-dvh overflow-hidden bg-background text-foreground">
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-card focus:px-4 focus:py-2 focus:ring-2 focus:ring-ring"
        >
          {t('nav.skipToContent')}
        </a>

        {inlineSidebar && (
          <Sidebar onHide={() => setSidebarHidden(true)} onSearch={() => setPaletteOpen(true)} />
        )}
        {layout === 'tablet' && (
          <Sidebar mode="rail" onHide={openMenu} onSearch={() => setPaletteOpen(true)} />
        )}
        {floatingButton && (
          <button
            type="button"
            onClick={openMenu}
            aria-label={t('nav.menu')}
            data-testid="show-sidebar"
            className="fixed left-3 top-3 z-40 flex h-11 items-center gap-1.5 rounded-full glass px-4 text-[14px] font-medium text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <Menu aria-hidden="true" className="size-4" />
            {t('nav.menu')}
          </button>
        )}
        {overlayOpen && (
          <div
            ref={overlayRef}
            role="dialog"
            aria-modal="true"
            aria-label={t('nav.menu')}
            className="fixed inset-0 z-50 flex"
            data-testid="sidebar-overlay"
          >
            <Sidebar
              mode="overlay"
              onHide={() => setMenuOpen(false)}
              onSearch={() => {
                setMenuOpen(false);
                setPaletteOpen(true);
              }}
            />
            <button
              type="button"
              tabIndex={-1}
              aria-label={t('nav.closeMenu')}
              onClick={() => setMenuOpen(false)}
              className="flex-1 bg-foreground/40 dark:bg-black/60"
            />
          </div>
        )}

        <div className="flex min-w-0 flex-1 flex-col">
          {/* biome-ignore lint/a11y/useSemanticElements: This live region reports network state. */}
          <div
            role="status"
            data-testid={online ? undefined : 'offline-banner'}
            className={cn(
              !online &&
                'flex min-h-12 shrink-0 items-center bg-warn-tint px-4 py-3 text-sm text-warn',
              !online && floatingButton && 'pl-28',
            )}
          >
            {!online && t('offline.message')}
          </div>
          <UploadQueue />
          {layout === 'phone' && (
            <header
              className="flex h-14 shrink-0 items-center justify-between border-b border-border/70 bg-background/90 px-3 backdrop-blur"
              data-testid="phone-header"
            >
              <button
                type="button"
                onClick={openMenu}
                aria-label={t('nav.menu')}
                data-testid="show-sidebar"
                className="flex h-11 items-center gap-1.5 rounded-full px-3 text-[14px] font-medium text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <Menu aria-hidden="true" className="size-4" />
                {t('nav.menu')}
              </button>
              <Logo />
            </header>
          )}
          {/* The shell owns the viewport height; pages use h-full, never h-dvh. */}
          <main
            id="main"
            tabIndex={-1}
            {...(overlayOpen ? ({ inert: '' } as Record<string, string>) : {})}
            // The offline banner already clears the floating show-sidebar button.
            className={cn(
              'min-h-0 flex-1 overflow-y-auto',
              floatingButton && online && 'pt-16',
              layout === 'phone' && 'pb-28',
            )}
          >
            <Routes>
              <Route path="/" element={<Navigate to="/dashboard" replace />} />
              <Route path="/dashboard" element={<Dashboard />} />
              <Route path="/follow-ups" element={<Commitments />} />
              <Route path="/commitments" element={<LegacyCommitments />} />
              <Route path="/people/:personId" element={<PersonRecord />} />
              <Route path="/people/:personId/commitments" element={<PersonRecord />} />
              <Route path="/decisions" element={<Register kind="decisions" />} />
              <Route path="/decisions/:decisionId" element={<DecisionRecord />} />
              <Route path="/risks" element={<Register kind="risks" />} />
              <Route path="/quality" element={<Register kind="quality" />} />
              <Route path="/settings" element={<SettingsLayout />}>
                <Route index element={<Navigate to="language" replace />} />
                <Route path="language" element={<LanguageSettings />} />
                <Route path="privacy" element={<PrivacySettings />} />
                <Route path="audit" element={<AuditLog />} />
                <Route path="glossary" element={<GlossarySettings />} />
                <Route path="integrations" element={<IntegrationsSettings />} />
              </Route>
              <Route path="/copilot" element={<OrgCopilot />} />
              <Route path="/brief" element={<PrepareBrief />} />
              <Route path="/library" element={<Library />} />
              <Route path="/live" element={<LiveHost />} />
              <Route path="/meetings" element={<MeetingsList />} />
              <Route
                path="/meetings/:meetingId"
                element={<MeetingDetail showOutline={inlineSidebar} />}
              />
              <Route path="*" element={<Navigate to="/dashboard" replace />} />
            </Routes>
          </main>
        </div>

        {layout === 'phone' && <BottomTabs />}
        <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} />
        <Toaster />
      </div>
    </AuthGate>
  );
}
