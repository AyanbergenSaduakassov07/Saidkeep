import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { api, type ExtractedItem, type PriorCommitmentMatch } from '@/lib/api';
import { ItemEvidence, type ItemKind } from './ItemCard';
import { PriorCommitmentsList } from './PriorCommitmentNotice';
import { RecordApprovals, useRecordDetails } from './RecordApprovals';
import { Button } from './ui/button';
import { Dialog, DialogContent, DialogTitle } from './ui/dialog';

export function RecordInspector({
  item,
  kind,
  priorMatches,
  trigger,
  onClose,
  onSeek,
}: {
  item: ExtractedItem;
  kind: ItemKind;
  priorMatches?: PriorCommitmentMatch[];
  trigger: HTMLButtonElement;
  onClose: () => void;
  onSeek: (ms: number) => void;
}) {
  const { t } = useTranslation();
  const titleRef = useRef<HTMLHeadingElement>(null);
  const followingLink = useRef(false);
  const ledgerKind =
    kind === 'action' ? (item.kind === 'poruchenie' ? 'poruchenie' : 'action_item') : kind;
  const details = useRecordDetails(ledgerKind, item.id);
  const queryClient = useQueryClient();
  const confirm = useMutation({
    mutationFn: () => api.confirmVague(ledgerKind, item.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['record-details'] }),
  });
  const vague = details.data?.vague ?? [];

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        data-testid="record-inspector"
        aria-describedby={undefined}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          titleRef.current?.focus();
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          if (!followingLink.current) trigger.focus({ preventScroll: true });
        }}
        className="top-auto right-0 bottom-0 left-0 block max-h-[85dvh] max-w-none translate-x-0 translate-y-0 space-y-6 overflow-y-auto rounded-t-lg [--inspector-offset:0_100%] motion-safe:animate-[record-inspector-enter_var(--duration-base)_var(--ease-quiet)] sm:rounded-b-none md:top-0 md:left-auto md:max-h-none md:w-[27rem] md:rounded-none md:[--inspector-offset:100%_0]"
      >
        <DialogTitle ref={titleRef} tabIndex={-1} className="pr-8 leading-snug">
          {item.title}
        </DialogTitle>
        <section aria-label={t('decisionRecord.evidence')}>
          <h2 className="text-base font-semibold">{t('decisionRecord.evidence')}</h2>
          <ItemEvidence item={item} onSeek={onSeek} />
        </section>
        {vague.length > 0 && (
          <section data-testid="vague-flags" className="space-y-2 text-sm">
            <h2 className="text-base font-semibold">{t('record.vagueTitle')}</h2>
            <ul className="list-disc ps-5 text-warn">
              {vague.map((flag) => (
                <li key={flag}>{t(`record.vague.${flag}`)}</li>
              ))}
            </ul>
            <Button size="sm" disabled={confirm.isPending} onClick={() => confirm.mutate()}>
              {t('record.vagueConfirm')}
            </Button>
            {confirm.isError && <p role="alert">{t('record.vagueConfirmFailed')}</p>}
          </section>
        )}
        <RecordApprovals details={details} />
        {priorMatches && priorMatches.length > 0 && (
          <PriorCommitmentsList
            matches={priorMatches}
            onNavigate={() => {
              followingLink.current = true;
              onClose();
            }}
          />
        )}
        {details.data && (
          <section>
            <h2 className="text-base font-semibold">{t('record.linkedRecords')}</h2>
            {details.data.linked_records.length ? (
              <ul className="mt-2 space-y-2">
                {details.data.linked_records.map((record) => {
                  const id = encodeURIComponent(record.id);
                  const href =
                    record.kind === 'decision'
                      ? `/decisions/${id}`
                      : record.meeting_id &&
                        `/meetings/${encodeURIComponent(record.meeting_id)}#item-action-${id}`;
                  return (
                    <li key={record.id} className="text-sm">
                      {href ? (
                        <Link
                          to={href}
                          className="text-link underline-offset-4 hover:underline"
                          onClick={(event) => {
                            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
                              return;
                            followingLink.current = true;
                            onClose();
                          }}
                        >
                          {record.title}
                        </Link>
                      ) : (
                        record.title
                      )}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="mt-2 text-sm text-muted-foreground">{t('record.noLinkedRecords')}</p>
            )}
          </section>
        )}
      </DialogContent>
    </Dialog>
  );
}
