import { Copy } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Bitrix24Settings } from '@/components/Bitrix24Settings';
import { Button } from '@/components/ui/button';
import { toast } from '@/components/ui/use-toast';
import { request } from '@/lib/api';

/** MCP endpoint and a ready-to-paste client config. The API key is always a placeholder. */
export function IntegrationsSettings() {
  const { t } = useTranslation();
  const [code, setCode] = useState<string | null>(null);
  const url = `${window.location.origin}/mcp`;
  const config = JSON.stringify(
    {
      mcpServers: {
        saidkeep: { url, headers: { Authorization: 'Bearer YOUR_API_KEY' } },
      },
    },
    null,
    2,
  );

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(config);
      toast({ title: t('integrations.copied') });
    } catch {
      toast({ title: t('integrations.copyFailed'), variant: 'destructive' });
    }
  };

  const linkTelegram = async () => {
    try {
      setCode(
        (await request<{ code: string }>('/api/session/telegram-link', { method: 'POST' })).code,
      );
    } catch {
      toast({ title: t('integrations.telegramFailed'), variant: 'destructive' });
    }
  };

  const unlinkTelegram = async () => {
    try {
      await request<void>('/api/session/telegram-link', { method: 'DELETE' });
      setCode(null);
      toast({ title: t('integrations.telegramUnlinked') });
    } catch {
      toast({ title: t('integrations.telegramFailed'), variant: 'destructive' });
    }
  };

  return (
    <div className="mx-auto max-w-4xl px-6 py-6" data-testid="integrations-settings">
      <h2 className="font-display text-xl font-semibold">{t('integrations.title')}</h2>
      <p className="mt-2 max-w-2xl text-sm text-muted-foreground">{t('integrations.help')}</p>

      <h3 className="mt-6 text-sm font-semibold">{t('integrations.endpoint')}</h3>
      <code
        data-testid="mcp-url"
        className="mt-1.5 block break-all rounded-md border border-border bg-card px-3 py-2 text-sm"
      >
        {url}
      </code>

      <h3 className="mt-6 text-sm font-semibold">{t('integrations.config')}</h3>
      <pre
        // biome-ignore lint/a11y/noNoninteractiveTabindex: scrollable region must be keyboard reachable
        tabIndex={0}
        className="mt-1.5 overflow-x-auto rounded-md border border-border bg-card p-3 text-sm"
      >
        {config}
      </pre>
      <p className="mt-2 text-xs text-muted-foreground">{t('integrations.keyNote')}</p>
      <Button type="button" variant="outline" className="mt-3" onClick={() => void copy()}>
        <Copy aria-hidden="true" className="size-4" />
        {t('integrations.copy')}
      </Button>

      <h3 className="mt-8 text-sm font-semibold">{t('integrations.telegram')}</h3>
      <p className="mt-1.5 max-w-2xl text-sm text-muted-foreground">
        {t('integrations.telegramHelp')}
      </p>
      {code && (
        <code
          data-testid="telegram-code"
          className="mt-2 block w-fit rounded-md border border-border bg-card px-3 py-2 text-sm"
        >
          /start {code}
        </code>
      )}
      <div className="mt-3 flex gap-2">
        <Button type="button" variant="outline" onClick={() => void linkTelegram()}>
          {t('integrations.telegramLink')}
        </Button>
        <Button type="button" variant="outline" onClick={() => void unlinkTelegram()}>
          {t('integrations.telegramUnlink')}
        </Button>
      </div>

      <Bitrix24Settings />
    </div>
  );
}
