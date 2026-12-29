import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Eye, EyeOff, KeyRound, Loader2 } from 'lucide-react';
import { type FormEvent, type ReactNode, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { LanguageToggle } from '@/components/LanguageToggle';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { ApiError, api, UNAUTHORIZED_EVENT } from '@/lib/api';
import { accountOf, bindSession, rememberSignedIn, wasSignedIn } from '@/lib/uploadQueue';

const SESSION_KEY = ['session'];

/**
 * Renders the app only once the server says this browser may see it.
 * Any 401 elsewhere (key rotated, cookie expired) re-checks the session,
 * which drops the user back here instead of leaving broken pages.
 */
export function AuthGate({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const session = useQuery({ queryKey: SESSION_KEY, queryFn: api.getSession, retry: false });
  // Cold start with no network: open the shell so a recording can still be queued; the server
  // checks the session before accepting it. Decided once: children re-running this query reset
  // its error state, so deciding from that would mount and unmount them forever.
  const [offlineStart] = useState(() => !navigator.onLine && wasSignedIn());

  useEffect(() => {
    const recheck = () => queryClient.invalidateQueries({ queryKey: SESSION_KEY });
    window.addEventListener(UNAUTHORIZED_EVENT, recheck);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, recheck);
  }, [queryClient]);

  const authenticated = session.data?.authenticated;
  useEffect(() => {
    if (authenticated !== undefined) rememberSignedIn(authenticated);
  }, [authenticated]);
  const { orgId, userId } = accountOf(session.data) ?? {};
  useEffect(() => {
    if (!orgId) return;
    bindSession({ orgId, userId: userId ?? null }).catch((error: unknown) =>
      console.warn('Upload queue unavailable', error),
    );
  }, [orgId, userId]);

  if (!session.data && offlineStart) return <>{children}</>;

  if (session.isLoading) {
    return (
      <div className="flex h-dvh items-center justify-center bg-background">
        <Loader2 aria-hidden="true" className="size-6 animate-spin text-muted-foreground" />
      </div>
    );
  }
  if (session.data?.authenticated) return <>{children}</>;
  return <LoginScreen teams={session.data?.teams === true} />;
}

function LoginScreen({ teams }: { teams: boolean }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [key, setKey] = useState('');
  const [visible, setVisible] = useState(false);
  const [organization, setOrganization] = useState('');
  const [email, setEmail] = useState('');

  const login = useMutation({
    mutationFn: api.login,
    onSuccess: () => queryClient.invalidateQueries(),
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (teams) {
      if (organization.trim() && email.trim() && key) {
        login.mutate({ organization: organization.trim(), email: email.trim(), password: key });
      }
    } else if (key.trim()) login.mutate({ api_key: key.trim() });
  };

  const error = login.error
    ? login.error instanceof ApiError && login.error.status === 401
      ? t(teams ? 'auth.wrongCredentials' : 'auth.wrongKey')
      : t('auth.unreachable')
    : null;

  return (
    <main className="flex h-dvh items-center justify-center bg-background px-4">
      <form
        onSubmit={submit}
        data-testid="login-form"
        className="w-full max-w-sm space-y-5 rounded-lg border border-border bg-card p-8"
      >
        <div className="flex items-center gap-3">
          <img src="/favicon.svg" alt="" className="size-10" />
          <h1 className="font-display text-2xl font-semibold tracking-tight">{t('nav.brand')}</h1>
        </div>
        <p className="text-sm text-muted-foreground">{t('auth.prompt')}</p>

        {teams && (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="org">{t('auth.organization')}</Label>
              <Input
                id="org"
                autoComplete="organization"
                autoFocus
                value={organization}
                onChange={(event) => setOrganization(event.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="email">{t('auth.email')}</Label>
              <Input
                id="email"
                type="email"
                autoComplete="username"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
              />
            </div>
          </>
        )}
        <div className="space-y-1.5">
          <Label htmlFor="api-key">{teams ? t('auth.password') : t('auth.keyLabel')}</Label>
          <div className="relative">
            <Input
              id="api-key"
              type={visible ? 'text' : 'password'}
              autoComplete="current-password"
              autoFocus={!teams}
              className="pr-11"
              value={key}
              onChange={(event) => setKey(event.target.value)}
            />
            <button
              type="button"
              aria-pressed={visible}
              aria-label={visible ? t('auth.hideKey') : t('auth.showKey')}
              onClick={() => setVisible((v) => !v)}
              className="absolute inset-y-0 right-0 flex w-11 items-center justify-center rounded-md text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              {visible ? (
                <EyeOff aria-hidden="true" className="size-4" />
              ) : (
                <Eye aria-hidden="true" className="size-4" />
              )}
            </button>
          </div>
        </div>

        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}

        <Button
          type="submit"
          className="w-full"
          disabled={
            login.isPending || !key.trim() || (teams && !(organization.trim() && email.trim()))
          }
        >
          {login.isPending ? (
            <Loader2 aria-hidden="true" className="size-4 animate-spin" />
          ) : (
            <KeyRound aria-hidden="true" className="size-4" />
          )}
          {t('auth.signIn')}
        </Button>
        <div className="flex justify-center">
          <LanguageToggle />
        </div>
      </form>
    </main>
  );
}
