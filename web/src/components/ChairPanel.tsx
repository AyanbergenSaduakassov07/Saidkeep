import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ApiError, type ChairItem, isMeetingClosedError, type MyWorkPerson, api } from '@/lib/api';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from './ui/alert-dialog';
import { useSession } from '@/lib/session';
import { utc } from '@/lib/time';
import { ErrorNotice } from './ErrorNotice';
import { Badge } from './ui/badge';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';

/** Translated line by status; ErrorNotice shows the backend detail (a plain string only) as secondary text. */
function useMessage() {
  const { t } = useTranslation();
  return (error: unknown) => {
    if (isMeetingClosedError(error)) return t('closed.locked');
    if (error instanceof ApiError) {
      if (error.status === 403) return t('chair.forbidden');
      if (error.status === 404) return t('chair.notFound');
      if (error.status === 422) return t('chair.invalid');
    }
    return t('chair.failed');
  };
}

type ChairPerson = Pick<MyWorkPerson, 'id' | 'name' | 'is_active'>;

function ownerName(person: ChairPerson | undefined, t: (key: string) => string): string {
  return person ? (person.name ?? t('chair.unnamedUser')) : '';
}

function ChairRow({
  meetingId,
  item,
  people,
  closed,
}: {
  meetingId: string;
  item: ChairItem;
  people: ChairPerson[];
  closed: boolean;
}) {
  const { t } = useTranslation();
  const message = useMessage();
  const { canWrite } = useSession();
  const queryClient = useQueryClient();
  const isDecision = item.kind === 'decision';
  const [owner, setOwner] = useState(item.owner_id ?? '');
  const originalDate = item.deadline ? item.deadline.slice(0, 10) : '';
  const [date, setDate] = useState(originalDate);
  const textId = `chair-text-${item.id}`;
  const confirm = useMutation({
    mutationFn: () =>
      api.confirmChair(meetingId, {
        record_id: item.id,
        ...(owner ? { owner_id: owner } : {}),
        // Only non-decisions take a deadline (422 otherwise); resend it only when the date changed so an
        // owner-only confirm keeps the existing due time.
        ...(!isDecision && date && date !== originalDate ? { deadline: `${date}T00:00:00Z` } : {}),
      }),
    onSuccess: () =>
      Promise.all(
        [['chair', meetingId], ['my-work'], ['ledger'], ['ledger-events'], ['record-details']].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      ),
  });
  const ready = Boolean(owner) && (isDecision || Boolean(date));

  return (
    <li className="space-y-2 rounded-lg border border-border p-3" data-testid="chair-item">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="outline">{t(`chair.kind.${item.kind}`, { defaultValue: item.kind })}</Badge>
        {item.confirmed && (
          <>
            <Badge variant="secondary" data-testid="chair-confirmed">
              <Check aria-hidden="true" className="mr-1 size-3" />
              {t('chair.confirmed')}
            </Badge>
            <span className="text-xs text-muted-foreground" data-testid="chair-confirmed-detail">
              {[ownerName(people.find((p) => p.id === item.owner_id), t), originalDate].filter(Boolean).join(' · ')}
            </span>
          </>
        )}
      </div>
      <p id={textId} className="text-sm">
        {item.text}
      </p>
      {!item.confirmed && (
        <div className="flex flex-wrap items-end gap-3">
          <div className="space-y-1.5">
            <Label htmlFor={`chair-owner-${item.id}`}>{t('chair.owner')}</Label>
            <Select value={owner} onValueChange={setOwner} disabled={!canWrite}>
              <SelectTrigger id={`chair-owner-${item.id}`} aria-describedby={textId} className="w-52">
                <SelectValue placeholder={t('chair.chooseOwner')} />
              </SelectTrigger>
              <SelectContent>
                {people.filter((person) => person.is_active).map((person) => (
                  <SelectItem key={person.id} value={person.id}>
                    {ownerName(person, t)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          {!isDecision && (
            <div className="space-y-1.5">
              <Label htmlFor={`chair-deadline-${item.id}`}>{t('chair.deadline')}</Label>
              <Input
                id={`chair-deadline-${item.id}`}
                type="date"
                aria-describedby={textId}
                className="w-40"
                disabled={!canWrite}
                value={date}
                onChange={(event) => setDate(event.target.value)}
              />
            </div>
          )}
          <Button type="button" size="sm" disabled={!canWrite || closed || !ready || confirm.isPending} onClick={() => confirm.mutate()}>
            {confirm.isPending ? t('chair.confirming') : t('chair.confirm')}
          </Button>
        </div>
      )}
      {confirm.error && <ErrorNotice message={message(confirm.error)} error={confirm.error} />}
    </li>
  );
}

function CloseMeeting({
  meetingId,
  canForce,
  closedAt,
  unconfirmed,
}: {
  meetingId: string;
  canForce: boolean;
  closedAt: string | null;
  unconfirmed: number;
}) {
  const { t, i18n } = useTranslation();
  const message = useMessage();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const invalidateMeeting = () =>
    Promise.all(
      [['chair', meetingId], ['meeting', meetingId], ['meetings'], ['ledger'], ['ledger-events'], ['record-details']].map(
        (queryKey) => queryClient.invalidateQueries({ queryKey }),
      ),
    );
  const close = useMutation({
    mutationFn: (force: boolean) => api.closeMeeting(meetingId, force),
    onSuccess: () => {
      setOpen(false);
      return invalidateMeeting();
    },
    // A 409 means the panel's count is stale; refetch so the blocked notice and force offer can show.
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) {
        return queryClient.invalidateQueries({ queryKey: ['chair', meetingId] });
      }
    },
  });
  const { isAdmin, canWrite } = useSession();
  const [reopenOpen, setReopenOpen] = useState(false);
  const reopen = useMutation({
    mutationFn: () => api.reopenMeeting(meetingId),
    onSuccess: () => {
      setReopenOpen(false);
      return invalidateMeeting();
    },
  });
  const conflict = close.error instanceof ApiError && close.error.status === 409;
  const blocked = conflict && unconfirmed > 0;
  const forbidden = close.error instanceof ApiError && close.error.status === 403;
  // A 409 / force offer describes the old count; drop it when confirming lowers the count.
  const { reset: resetClose, isPending: closePending } = close;
  const prevUnconfirmed = useRef(unconfirmed);
  useEffect(() => {
    if (unconfirmed < prevUnconfirmed.current && !closePending) resetClose();
    prevUnconfirmed.current = unconfirmed;
  }, [unconfirmed, closePending, resetClose]);

  return (
    <div className="space-y-2">
      {closedAt ? (
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="secondary" data-testid="chair-closed">
            <Check aria-hidden="true" className="mr-1 size-3" />
            {t('chair.closedOn', { date: utc(closedAt).toLocaleDateString(i18n.language) })}
          </Badge>
          {isAdmin && canWrite && (
            <Button type="button" size="sm" variant="outline" onClick={() => setReopenOpen(true)}>
              {t('closed.reopen')}
            </Button>
          )}
        </div>
      ) : canWrite ? (
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" size="sm" disabled={close.isPending} onClick={() => close.mutate(false)}>
            {close.isPending ? t('chair.closing') : t('chair.close')}
          </Button>
          {blocked && canForce && (
            <Button type="button" size="sm" variant="outline" onClick={() => setOpen(true)}>
              {t('chair.closeAnyway')}
            </Button>
          )}
        </div>
      ) : null}
      {reopen.isSuccess && <output className="block text-sm">{t('closed.reopenDone')}</output>}
      {close.isSuccess && <output className="block text-sm">{t('chair.closed')}</output>}
      {!open &&
        (blocked ? (
          <p role="alert" className="text-sm text-destructive">
            {t('chair.closeBlocked', { count: unconfirmed })}
          </p>
        ) : (
          close.error && (
            <ErrorNotice message={forbidden ? t('chair.closeNotAllowed') : message(close.error)} error={close.error} />
          )
        ))}
      <AlertDialog open={reopenOpen} onOpenChange={setReopenOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('closed.reopen')}</AlertDialogTitle>
            <AlertDialogDescription>{t('closed.reopenConfirm')}</AlertDialogDescription>
          </AlertDialogHeader>
          {reopen.error && (
            <p role="alert" className="text-sm text-destructive">
              {message(reopen.error)}
            </p>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={reopen.isPending}>{t('common.cancel')}</AlertDialogCancel>
            <AlertDialogAction
              disabled={reopen.isPending}
              onClick={(event) => {
                event.preventDefault(); // keep the dialog open until the call settles
                reopen.mutate();
              }}
            >
              {t('closed.reopen')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog open={open} onOpenChange={setOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('chair.closeAnywayTitle')}</AlertDialogTitle>
            <AlertDialogDescription>{t('chair.closeAnywayBody')}</AlertDialogDescription>
          </AlertDialogHeader>
          {close.error && !conflict && (
            <p role="alert" className="text-sm text-destructive">
              {forbidden ? t('chair.closeForbidden') : message(close.error)}
            </p>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={close.isPending}>{t('common.cancel')}</AlertDialogCancel>
            <AlertDialogAction
              disabled={close.isPending}
              onClick={(event) => {
                event.preventDefault(); // keep the dialog open until the call settles
                close.mutate(true);
              }}
            >
              {close.isPending ? t('chair.closing') : t('chair.closeAnyway')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

export function ChairPanel({ meetingId }: { meetingId: string }) {
  const { t } = useTranslation();
  const message = useMessage();
  const chair = useQuery({ queryKey: ['chair', meetingId], queryFn: () => api.getChair(meetingId) });
  const people = useQuery({ queryKey: ['people'], queryFn: api.getPeople });

  if (chair.isError) {
    return <ErrorNotice message={message(chair.error)} error={chair.error} onRetry={() => chair.refetch()} />;
  }
  if (!chair.data) return <p className="text-sm text-muted-foreground">{t('common.loading')}</p>;
  const { items, truncated, unconfirmed, can_force: canForce, closed_at: closedAt } = chair.data;

  return (
    <div className="space-y-3" data-testid="chair-panel">
      <p className="text-sm text-muted-foreground">{t('chair.hint')}</p>
      <output className="block text-sm font-medium" data-testid="chair-summary">
        {t('chair.unconfirmed', { count: unconfirmed })}
      </output>
      {truncated && (
        <p className="text-sm text-muted-foreground" data-testid="chair-truncated">
          {t('chair.truncated', { count: items.length })}
        </p>
      )}
      {people.isError && <p className="text-sm text-destructive">{t('chair.peopleFailed')}</p>}
      {items.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('chair.empty')}</p>
      ) : (
        <ul className="space-y-2">
          {items.map((item) => (
            <ChairRow key={`${item.id}:${item.owner_id}:${item.deadline}`} meetingId={meetingId} item={item} people={people.data ?? []} closed={Boolean(closedAt)} />
          ))}
        </ul>
      )}
      <CloseMeeting meetingId={meetingId} canForce={canForce} closedAt={closedAt} unconfirmed={unconfirmed} />
    </div>
  );
}
