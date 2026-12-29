import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Eye, EyeOff, Trash2 } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { toast } from '@/components/ui/use-toast';
import { ApiError, request } from '@/lib/api';
import { useSession } from '@/lib/session';

export interface Bitrix24Status {
  configured: boolean;
  source: 'org' | 'env';
}

const ENDPOINT = '/api/integrations/bitrix24';
const QUERY_KEY = ['integrations', 'bitrix24'] as const;

/** Admin-only Bitrix24 incoming webhook settings. The saved URL is never returned or echoed. */
export function Bitrix24Settings() {
  const { t } = useTranslation();
  const { session, isAdmin, canWrite } = useSession();
  const queryClient = useQueryClient();

  const [webhookUrl, setWebhookUrl] = useState('');
  const [showUrl, setShowUrl] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const canQuery = Boolean(session) && isAdmin;

  const statusQuery = useQuery({
    queryKey: QUERY_KEY,
    queryFn: () => request<Bitrix24Status>(ENDPOINT),
    enabled: canQuery,
    retry: false,
  });

  const saveMutation = useMutation({
    mutationFn: (url: string) =>
      request<Bitrix24Status>(ENDPOINT, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ webhook_url: url }),
      }),
    onSuccess: (updated) => {
      queryClient.setQueryData(QUERY_KEY, updated);
      setWebhookUrl('');
      setShowUrl(false);
      setErrorMessage(null);
      toast({ title: t('integrations.bitrix24.saved') });
    },
    onError: (error) => {
      // Never echo the webhook URL or raw backend detail in case it contains the secret.
      if (error instanceof ApiError && error.status === 422) {
        setErrorMessage(t('integrations.bitrix24.invalidUrl'));
      } else {
        setErrorMessage(t('integrations.bitrix24.saveFailed'));
      }
    },
  });

  const removeMutation = useMutation({
    mutationFn: () => request<Bitrix24Status>(ENDPOINT, { method: 'DELETE' }),
    onSuccess: (updated) => {
      queryClient.setQueryData(QUERY_KEY, updated);
      setErrorMessage(null);
      toast({ title: t('integrations.bitrix24.removed') });
    },
    onError: () => {
      setErrorMessage(t('integrations.bitrix24.removeFailed'));
    },
  });

  const isPending = saveMutation.isPending || removeMutation.isPending;

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = webhookUrl.trim();
    if (!canQuery || !trimmed || isPending || !canWrite) return;
    setErrorMessage(null);
    saveMutation.mutate(trimmed);
  };

  const status = statusQuery.data;
  const statusText = !status
    ? null
    : !status.configured
      ? t('integrations.bitrix24.statusNotConfigured')
      : status.source === 'org'
        ? t('integrations.bitrix24.statusOrg')
        : t('integrations.bitrix24.statusEnv');

  return (
    <section
      className="mt-8 border-t border-border pt-6"
      data-testid="bitrix24-settings"
      aria-labelledby="bitrix24-heading"
    >
      <h3 id="bitrix24-heading" className="text-sm font-semibold">
        {t('integrations.bitrix24.title')}
      </h3>
      <p className="mt-1.5 max-w-2xl text-sm text-muted-foreground">
        {t('integrations.bitrix24.help')}
      </p>

      {!session ? (
        <p className="mt-3 text-sm text-muted-foreground">{t('integrations.bitrix24.loading')}</p>
      ) : !isAdmin ? (
        <p
          data-testid="bitrix24-admin-only"
          className="mt-3 rounded-md border border-border bg-card px-3 py-2 text-sm text-muted-foreground"
        >
          {t('integrations.bitrix24.adminOnly')}
        </p>
      ) : (
        <div className="mt-4 max-w-xl space-y-4">
          {(statusQuery.isLoading || Boolean(statusText)) && (
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span className="text-muted-foreground">
                {t('integrations.bitrix24.statusLabel')}:
              </span>
              {statusQuery.isLoading ? (
                <span className="text-muted-foreground">{t('integrations.bitrix24.loading')}</span>
              ) : (
                <span
                  data-testid="bitrix24-status"
                  className="inline-flex items-center rounded-md border border-border bg-card px-2 py-0.5 text-xs font-medium"
                >
                  {statusText}
                </span>
              )}
            </div>
          )}

          {statusQuery.isError && (
            <div
              role="alert"
              className="rounded-md border border-destructive/40 bg-card px-3 py-2 text-sm text-destructive"
            >
              {t('integrations.bitrix24.loadFailed')}
            </div>
          )}

          {!canWrite && (
            <p className="text-xs text-muted-foreground">{t('integrations.bitrix24.readOnly')}</p>
          )}

          <form onSubmit={handleSubmit} className="space-y-3" noValidate>
            <div className="space-y-1.5">
              <label htmlFor="bitrix24-webhook-url" className="text-sm font-medium">
                {t('integrations.bitrix24.urlLabel')}
              </label>
              <div className="flex gap-2">
                <Input
                  id="bitrix24-webhook-url"
                  type={showUrl ? 'text' : 'password'}
                  autoComplete="off"
                  spellCheck={false}
                  value={webhookUrl}
                  onChange={(event) => setWebhookUrl(event.target.value)}
                  placeholder={t('integrations.bitrix24.placeholder')}
                  disabled={isPending || !canWrite}
                  aria-describedby="bitrix24-secret-note"
                />
                <Button
                  type="button"
                  variant="outline"
                  size="icon"
                  className="shrink-0"
                  disabled={isPending || !canWrite}
                  aria-pressed={showUrl}
                  aria-label={
                    showUrl
                      ? t('integrations.bitrix24.hideUrl')
                      : t('integrations.bitrix24.showUrl')
                  }
                  onClick={() => setShowUrl((prev) => !prev)}
                >
                  {showUrl ? (
                    <EyeOff aria-hidden="true" className="size-4" />
                  ) : (
                    <Eye aria-hidden="true" className="size-4" />
                  )}
                </Button>
              </div>
              <p id="bitrix24-secret-note" className="text-xs text-muted-foreground">
                {t('integrations.bitrix24.secretNote')}
              </p>
            </div>

            {errorMessage && (
              <div
                role="alert"
                data-testid="bitrix24-error"
                className="rounded-md border border-destructive/40 bg-card px-3 py-2 text-sm text-destructive"
              >
                {errorMessage}
              </div>
            )}

            <div className="flex flex-wrap gap-2">
              <Button type="submit" disabled={!webhookUrl.trim() || isPending || !canWrite}>
                {saveMutation.isPending
                  ? t('integrations.bitrix24.saving')
                  : t('integrations.bitrix24.save')}
              </Button>

              {status?.configured && status.source === 'org' && (
                <Button
                  type="button"
                  variant="outline"
                  data-testid="bitrix24-remove"
                  disabled={isPending || !canWrite}
                  onClick={() => {
                    if (!canQuery || isPending || !canWrite) return;
                    setErrorMessage(null);
                    removeMutation.mutate();
                  }}
                >
                  <Trash2 aria-hidden="true" className="size-4" />
                  {removeMutation.isPending
                    ? t('integrations.bitrix24.removing')
                    : t('integrations.bitrix24.remove')}
                </Button>
              )}
            </div>
          </form>
        </div>
      )}
    </section>
  );
}
