import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { type AgreedSet, ApiError, api } from '@/lib/api';
import { useSession } from '@/lib/session';
import { utc } from '@/lib/time';
import { ErrorNotice } from './ErrorNotice';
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
import { Badge } from './ui/badge';
import { Button } from './ui/button';
import { Checkbox } from './ui/checkbox';
import { Label } from './ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { Textarea } from './ui/textarea';

function SetCard({
  meetingId,
  set,
  language,
}: {
  meetingId: string;
  set: AgreedSet;
  language: string;
}) {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const revoke = useMutation({
    mutationFn: () => api.revokeAgreedSet(meetingId, set.set_id),
    onSuccess: () => {
      setOpen(false);
      return queryClient.invalidateQueries({ queryKey: ['agreed-sets', meetingId] });
    },
  });
  const revoked = set.revoked_at !== null;
  const error = revoke.error;

  return (
    <li className="space-y-2 rounded-lg border border-border p-3" data-testid="agreed-set">
      <div className="flex flex-wrap items-center gap-2">
        {revoked ? (
          <Badge variant="secondary" data-testid="agreed-revoked">
            {t('agreedStaff.revokedAt', {
              date: utc(set.revoked_at as string).toLocaleString(i18n.language),
            })}
          </Badge>
        ) : (
          <Badge variant="outline">{t('agreedStaff.active')}</Badge>
        )}
        {set.expires_at && (
          <span className="text-xs text-muted-foreground">
            {t('agreedStaff.expires', {
              date: utc(set.expires_at).toLocaleDateString(i18n.language),
            })}
          </span>
        )}
        <span className="text-xs text-muted-foreground">
          {t('agreedStaff.confirmations', { count: set.confirmations.length })}
        </span>
        {!revoked && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="ml-auto"
            disabled={revoke.isPending}
            onClick={() => {
              revoke.reset();
              setOpen(true);
            }}
          >
            {t('agreedStaff.revoke')}
          </Button>
        )}
      </div>
      <ul className="list-disc space-y-1 pl-5 text-sm">
        {set.points.map((point, index) => (
          <li key={point.id ?? index}>
            {point.text[language.split('-')[0]] ?? Object.values(point.text)[0]}
          </li>
        ))}
      </ul>
      {set.confirmations.length > 0 && (
        <ul
          className="space-y-1 border-t border-border pt-2 text-xs text-muted-foreground"
          data-testid="agreed-confirmations"
        >
          {set.confirmations.map((c, index) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: confirmations have no id
            <li key={index}>
              <span className="font-medium text-foreground">{c.guest_name}</span> ·{' '}
              {t(c.status === 'confirmed' ? 'agreedStaff.statusConfirmed' : 'agreedStaff.statusCommented')}
              {c.comment ? ` · ${c.comment}` : ''}
            </li>
          ))}
        </ul>
      )}
      <AlertDialog open={open} onOpenChange={setOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('agreedStaff.revokeTitle')}</AlertDialogTitle>
            <AlertDialogDescription>{t('agreedStaff.revokeBody')}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={revoke.isPending}>{t('common.cancel')}</AlertDialogCancel>
            <AlertDialogAction
              disabled={revoke.isPending}
              onClick={(event) => {
                event.preventDefault(); // keep the dialog open until the call settles
                revoke.mutate();
              }}
            >
              {revoke.isPending ? t('agreedStaff.revoking') : t('agreedStaff.revoke')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {error && (
        <ErrorNotice
          message={
            error instanceof ApiError && error.status === 404
              ? t('agreedStaff.notFound')
              : t('agreedStaff.failed')
          }
          error={error}
        />
      )}
    </li>
  );
}

const LANGS = ['en', 'ru', 'kk'];
const MAX_POINTS = 50; // backend SetIn limit
type Extra = { lang: string; text: string };

function CreateSet({ meetingId, language }: { meetingId: string; language: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const chair = useQuery({
    queryKey: ['chair', meetingId],
    queryFn: () => api.getChair(meetingId),
  });
  // Ticked item id -> its required second-language text (backend wants >= 2 languages per point).
  const [picked, setPicked] = useState<Record<string, Extra>>({});
  const [guestUrl, setGuestUrl] = useState<string | null>(null);
  const [copy, setCopy] = useState<'idle' | 'ok' | 'failed'>('idle');
  const { canWrite } = useSession();
  // Language the chair item text is actually written in; defaults to the meeting language.
  const [src, setSrc] = useState(
    LANGS.includes(language.split('-')[0]) ? language.split('-')[0] : 'en',
  );
  const others = LANGS.filter((l) => l !== src);
  const items = (chair.data?.items ?? []).filter((item) => item.confirmed);
  const create = useMutation({
    mutationFn: () =>
      api.createAgreedSet(
        meetingId,
        items
          .filter((item) => item.id in picked)
          .map((item) => ({
            text: { [src]: item.text, [picked[item.id].lang]: picked[item.id].text.trim() },
          })),
      ),
    onSuccess: (res) => {
      setGuestUrl(res.guest_url);
      setCopy('idle');
      setPicked({});
      return queryClient.invalidateQueries({ queryKey: ['agreed-sets', meetingId] });
    },
  });
  const changeSrc = (l: string) => {
    setSrc(l);
    // Translation language may not equal the source language.
    setPicked((p) =>
      Object.fromEntries(
        Object.entries(p).map(([id, x]) => [
          id,
          x.lang === l ? { ...x, lang: LANGS.find((o) => o !== l) as string } : x,
        ]),
      ),
    );
  };
  const setExtra = (id: string, patch: Partial<Extra>) =>
    setPicked((p) => ({ ...p, [id]: { ...p[id], ...patch } }));
  const copyUrl = (url: string) =>
    (navigator.clipboard?.writeText(url) ?? Promise.reject(new Error('no clipboard')))
      .then(() => setCopy('ok'))
      .catch(() => setCopy('failed'));

  if (chair.isError) {
    return (
      <ErrorNotice
        message={t('agreedStaff.failed')}
        error={chair.error}
        onRetry={() => chair.refetch()}
      />
    );
  }
  if (!chair.data) return <p className="text-sm text-muted-foreground">{t('common.loading')}</p>;
  if (chair.data.closed_at || !canWrite) return null;
  if (items.length === 0)
    return <p className="text-sm text-muted-foreground">{t('agreedStaff.noPoints')}</p>;
  // Drop ids that vanished after a refetch so they cannot be sent or block `ready`.
  const ticked = items.filter((item) => item.id in picked).map((item) => picked[item.id]);
  const tooMany = ticked.length > MAX_POINTS;
  const ready = ticked.length > 0 && !tooMany && ticked.every((x) => x.text.trim() !== '');

  return (
    <div className="space-y-2 rounded-lg border border-border p-3" data-testid="agreed-create">
      <p className="text-sm text-muted-foreground">{t('agreedStaff.createHint')}</p>
      <div className="flex items-center gap-2">
        <Label>{t('agreedStaff.sourceLang')}</Label>
        <Select value={src} onValueChange={changeSrc}>
          <SelectTrigger aria-label={t('agreedStaff.sourceLang')} className="w-24">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {LANGS.map((l) => (
              <SelectItem key={l} value={l}>
                {l}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      {items.map((item) => (
        <div key={item.id} className="space-y-1.5">
          <div className="flex items-start gap-3">
            <Checkbox
              id={`agreed-pick-${item.id}`}
              checked={item.id in picked}
              onCheckedChange={(on) =>
                setPicked((p) => {
                  const { [item.id]: _drop, ...rest } = p;
                  return on ? { ...rest, [item.id]: { lang: others[0], text: '' } } : rest;
                })
              }
              className="mt-0.5"
            />
            <Label htmlFor={`agreed-pick-${item.id}`} className="leading-snug">
              {item.text}
            </Label>
          </div>
          {item.id in picked && (
            <div className="ml-7 flex flex-wrap items-start gap-2">
              <Select
                value={picked[item.id].lang}
                onValueChange={(l) => setExtra(item.id, { lang: l })}
              >
                <SelectTrigger aria-label={t('agreedStaff.translationLang')} className="w-24">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {others.map((l) => (
                    <SelectItem key={l} value={l}>
                      {l}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Textarea
                aria-label={t('agreedStaff.translationText')}
                placeholder={t('agreedStaff.translationText')}
                maxLength={2000}
                value={picked[item.id].text}
                onChange={(e) => setExtra(item.id, { text: e.target.value })}
                className="min-h-[60px] flex-1"
              />
            </div>
          )}
        </div>
      ))}
      {tooMany && (
        <p className="text-xs text-destructive">{t('agreedStaff.tooMany', { max: MAX_POINTS })}</p>
      )}
      <Button
        type="button"
        size="sm"
        disabled={!ready || create.isPending}
        onClick={() => {
          setGuestUrl(null);
          create.mutate();
        }}
      >
        {create.isPending ? t('agreedStaff.creating') : t('agreedStaff.create')}
      </Button>
      {guestUrl && (
        <div role="status" className="space-y-1 text-sm" data-testid="agreed-guest-url">
          <p className="text-xs text-muted-foreground">{t('agreedStaff.guestUrl')}</p>
          <div className="flex items-center gap-2">
            <code className="break-all text-xs">{guestUrl}</code>
            <Button type="button" size="sm" variant="outline" onClick={() => copyUrl(guestUrl)}>
              {copy === 'ok' ? t('agreedStaff.copied') : t('agreedStaff.copy')}
            </Button>
            {copy === 'failed' && (
              <span className="text-xs text-destructive">{t('agreedStaff.copyFailed')}</span>
            )}
          </div>
        </div>
      )}
      {create.error && <ErrorNotice message={t('agreedStaff.createFailed')} error={create.error} />}
    </div>
  );
}

/** Staff view of a meeting's agreed-points links. The guest URL is only returned at creation, so it is shown once in the create form. */
export function AgreedPoints({ meetingId, language }: { meetingId: string; language: string }) {
  const { t } = useTranslation();
  const sets = useQuery({
    queryKey: ['agreed-sets', meetingId],
    queryFn: () => api.listAgreedSets(meetingId),
  });

  if (sets.isError) {
    return (
      <ErrorNotice
        message={t('agreedStaff.failed')}
        error={sets.error}
        onRetry={() => sets.refetch()}
      />
    );
  }
  if (!sets.data) return <p className="text-sm text-muted-foreground">{t('common.loading')}</p>;
  return (
    <div className="space-y-3">
      <CreateSet meetingId={meetingId} language={language} />
      {sets.data.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('agreedStaff.empty')}</p>
      ) : (
        <ul className="space-y-2" data-testid="agreed-points">
          {sets.data.map((set) => (
            <SetCard key={set.set_id} meetingId={meetingId} set={set} language={language} />
          ))}
        </ul>
      )}
    </div>
  );
}
