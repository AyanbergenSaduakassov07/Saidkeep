import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { X } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { liveApi, type NegotiationItem } from '@/lib/live';

/** Red lines and the "we gave / they gave" ledger of one meeting. Staff only. */
export function NegotiationPanel({ meetingId }: { meetingId: string }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const key = ['negotiation', meetingId];
  const items = useQuery({ queryKey: key, queryFn: () => liveApi.negotiation(meetingId) });
  const refresh = () => client.invalidateQueries({ queryKey: key });
  const remove = useMutation({
    mutationFn: (id: string) => liveApi.removeNegotiationItem(meetingId, id),
    onSuccess: refresh,
  });
  const of = (kind: NegotiationItem['kind']) =>
    (items.data?.items ?? []).filter((i) => i.kind === kind);
  const redLines = of('red_line');

  return (
    <Card className="space-y-4 p-4" data-testid="negotiation-panel">
      <p className="text-xs text-muted-foreground">{t('negotiation.staffOnly')}</p>
      {(items.isError || remove.isError) && (
        <p role="alert" className="text-sm text-destructive">
          {t('negotiation.failed')}
        </p>
      )}
      <section className="space-y-1.5">
        <h2 className="font-medium">{t('negotiation.redLines')}</h2>
        {redLines.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('negotiation.noRedLines')}</p>
        ) : (
          <ul className="list-disc space-y-1 pl-5 text-sm" data-testid="red-lines">
            {redLines.map((i) => (
              <li key={i.id} className="break-words">
                {i.text}
              </li>
            ))}
          </ul>
        )}
      </section>
      {(['we_gave', 'they_gave'] as const).map((kind) => (
        <Column
          key={kind}
          meetingId={meetingId}
          kind={kind}
          items={of(kind)}
          onAdded={refresh}
          onRemove={(id) => remove.mutate(id)}
        />
      ))}
    </Card>
  );
}

function Column({
  meetingId,
  kind,
  items,
  onAdded,
  onRemove,
}: {
  meetingId: string;
  kind: 'we_gave' | 'they_gave';
  items: NegotiationItem[];
  onAdded: () => void;
  onRemove: (id: string) => void;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState('');
  const title = t(kind === 'we_gave' ? 'negotiation.weGave' : 'negotiation.theyGave');
  const add = useMutation({
    mutationFn: () => liveApi.addNegotiationItem(meetingId, kind, text.trim()),
    onSuccess: () => {
      setText('');
      onAdded();
    },
  });

  return (
    <section className="space-y-1.5" data-testid={`ledger-${kind}`}>
      <h2 className="font-medium">{title}</h2>
      <ul className="space-y-1 text-sm">
        {items.map((i) => (
          <li key={i.id} className="flex items-start gap-2">
            <span className="min-w-0 flex-1 break-words">{i.text}</span>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              aria-label={t('negotiation.remove', { text: i.text })}
              onClick={() => onRemove(i.id)}
            >
              <X aria-hidden="true" className="size-4" />
            </Button>
          </li>
        ))}
      </ul>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim() && !add.isPending) add.mutate();
        }}
      >
        <Input
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={1000}
          aria-label={title}
        />
        <Button type="submit" size="sm" variant="outline" disabled={!text.trim() || add.isPending}>
          {t('negotiation.add')}
        </Button>
      </form>
      {add.isError && (
        <p role="alert" className="text-sm text-destructive">
          {t('negotiation.failed')}
        </p>
      )}
    </section>
  );
}
