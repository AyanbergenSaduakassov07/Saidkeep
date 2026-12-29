import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import {
  flushQueue,
  listQueued,
  QUEUE_EVENT,
  type QueuedUpload,
  removeQueued,
} from '@/lib/uploadQueue';

const RETRY_MS = 30_000;

/** Lists recordings waiting to upload and sends them whenever the network allows. */
export function UploadQueue() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [items, setItems] = useState<QueuedUpload[]>([]);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    listQueued().then(setItems, (caught: unknown) => console.warn('Upload queue unreadable', caught));
  }, []);

  const flush = useCallback(async () => {
    try {
      const result = await flushQueue();
      setError(result.error);
      if (result.sent) await queryClient.invalidateQueries({ queryKey: ['meetings'] });
    } catch (caught) {
      console.warn('Upload queue flush failed', caught);
    }
  }, [queryClient]);

  useEffect(() => {
    refresh();
    void flush();
    // A new job or a newly signed-in account (in any tab): show it and try to send it.
    const onChange = () => {
      refresh();
      void flush();
    };
    window.addEventListener(QUEUE_EVENT, onChange);
    window.addEventListener('online', flush);
    return () => {
      window.removeEventListener(QUEUE_EVENT, onChange);
      window.removeEventListener('online', flush);
    };
  }, [refresh, flush]);

  // 'online' does not fire when only the server was unreachable or busy.
  const waiting = items.length > 0;
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(flush, RETRY_MS);
    return () => clearInterval(timer);
  }, [waiting, flush]);

  if (!waiting) return null;
  return (
    <section
      aria-label={t('uploadQueue.title')}
      data-testid="upload-queue"
      className="max-h-40 shrink-0 overflow-y-auto border-b border-border bg-muted px-4 py-2 text-sm"
    >
      <output className="block font-medium">
        {t('uploadQueue.title')}
      </output>
      {error && <p className="text-destructive">{error}</p>}
      <ul>
        {items.map((item) => (
          <li key={item.id} className="flex items-center justify-between gap-3">
            <span className="wrap-anywhere">{item.title}</span>
            <Button
              type="button"
              variant="ghost"
              className="min-h-11"
              aria-label={t('uploadQueue.discardName', { name: item.title })}
              onClick={() => {
                if (window.confirm(t('uploadQueue.discardConfirm', { name: item.title }))) {
                  void removeQueued(item.id);
                }
              }}
            >
              {t('uploadQueue.discard')}
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
