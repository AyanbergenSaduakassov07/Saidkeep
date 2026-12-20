import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useParams } from 'react-router-dom';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { ApiError, request } from '@/lib/api';
import { utc } from '@/lib/time';

export interface AgreedPoint {
  id: string;
  text: Record<string, string>;
}
export interface AgreedConfirmation {
  point_id: string | null;
  status: 'confirmed' | 'commented';
  comment?: string | null;
  guest_name: string;
  at: string;
}
interface AgreedView {
  points: AgreedPoint[];
  expires_at: string;
  confirmations: AgreedConfirmation[];
}

/** Languages present across all points, in first-seen order. */
export function presentLanguages(points: AgreedPoint[]): string[] {
  return [...new Set(points.flatMap((p) => Object.keys(p.text)))];
}

/** Maps a failed call to a message key; 404 never says whether the link is bad or expired. */
export function errorKey(error: unknown): string {
  const status = error instanceof ApiError ? error.status : 0;
  if (status === 404) return 'guestAgreed.invalid';
  if (status === 429) return 'guestAgreed.limit';
  if (status === 422) return 'guestAgreed.rejected';
  return 'guestAgreed.failed';
}

const api = (token: string) => `/api/guest/agreed/${encodeURIComponent(token)}`;
const fmt = (iso: string, lang: string) => {
  const d = utc(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(lang);
};

/** Public guest page: the token in the URL is the credential, so it sits outside AuthGate. */
export function GuestAgreed() {
  const { t, i18n } = useTranslation();
  const { token = '' } = useParams();
  const [view, setView] = useState<AgreedView | null>(null);
  const [fatal, setFatal] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [shown, setShown] = useState<string[] | null>(null);
  const [commenting, setCommenting] = useState<string | null>(null);
  const [comment, setComment] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ ok: boolean; key: string } | null>(null);

  const [stale, setStale] = useState(false);
  const nameRef = useRef<HTMLInputElement>(null);
  const noticeRef = useRef<HTMLDivElement>(null);
  const commentRef = useRef<HTMLTextAreaElement>(null);

  // Only the first load is fatal; a failed refresh keeps the current view.
  const load = (first: boolean) =>
    request<AgreedView>(api(token))
      .then((v) => {
        setView(v);
        setStale(false);
      })
      .catch((e) => (first ? setFatal(errorKey(e)) : setStale(true)));
  // biome-ignore lint/correctness/useExhaustiveDependencies: load only depends on token.
  useEffect(() => {
    load(true);
  }, [token]);
  // The page is long on mobile: bring feedback into view (name errors focus the input instead).
  useEffect(() => {
    if (notice && notice.key !== 'guestAgreed.nameRequired') noticeRef.current?.scrollIntoView({ block: 'nearest' });
  }, [notice, stale]);
  useEffect(() => {
    if (commenting) commentRef.current?.focus();
  }, [commenting]);

  if (fatal) return <Page title={t('guestAgreed.title')}><p role="alert">{t(fatal)}</p></Page>;
  if (!view) return <Page title={t('guestAgreed.title')}><p>{t('guestAgreed.loading')}</p></Page>;

  const languages = presentLanguages(view.points);
  const active = (shown ?? languages.slice(0, 2)).filter((l) => languages.includes(l));
  const toggleLang = (l: string) => {
    if (active.includes(l) && active.length === 1) return; // keep at least one language
    setShown(active.includes(l) ? active.filter((x) => x !== l) : [...active, l]);
  };

  const send = async (pointId: string | null, status: 'confirmed' | 'commented') => {
    if (!name.trim()) {
      setNotice({ ok: false, key: 'guestAgreed.nameRequired' });
      nameRef.current?.focus();
      nameRef.current?.scrollIntoView({ block: 'center' });
      return;
    }
    setBusy(true);
    setNotice(null);
    try {
      await request(`${api(token)}/confirm`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          point_id: pointId,
          status,
          guest_name: name.trim(),
          ...(status === 'commented' ? { comment: comment.trim() } : {}),
        }),
      });
      setCommenting(null);
      setComment('');
      setNotice({ ok: true, key: 'guestAgreed.sent' });
      await load(false);
    } catch (e) {
      setNotice({ ok: false, key: errorKey(e) });
    } finally {
      setBusy(false);
    }
  };

  const forPoint = (id: string) => view.confirmations.filter((c) => c.point_id === id);
  const forAll = view.confirmations.filter((c) => c.point_id === null);
  const line = (c: AgreedConfirmation) => (
    <li key={`${c.at}-${c.guest_name}-${c.status}`} className="text-sm text-muted-foreground">
      {t(c.status === 'confirmed' ? 'guestAgreed.confirmedBy' : 'guestAgreed.commentedBy', {
        name: c.guest_name,
        when: fmt(c.at, i18n.language),
      })}
      {c.comment ? <span className="block whitespace-pre-wrap text-foreground">{c.comment}</span> : null}
    </li>
  );

  return (
    <Page title={t('guestAgreed.title')}>
      <p className="text-sm text-muted-foreground">{t('guestAgreed.intro')}</p>
      <p className="text-xs text-muted-foreground">
        {t('guestAgreed.expires', { when: fmt(view.expires_at, i18n.language) })}
      </p>
      <div className="space-y-2">
        <Label htmlFor="guest-name">{t('guestAgreed.name')}</Label>
        <Input
          id="guest-name"
          ref={nameRef}
          value={name}
          maxLength={100}
          required
          autoComplete="name"
          placeholder={t('guestAgreed.namePlaceholder')}
          onChange={(e) => setName(e.target.value)}
        />
      </div>
      {languages.length > 1 && (
        <fieldset className="flex flex-wrap items-center gap-2">
          <legend className="sr-only">{t('guestAgreed.languages')}</legend>
          {languages.map((l) => (
            <Button
              key={l}
              type="button"
              size="sm"
              variant={active.includes(l) ? 'default' : 'outline'}
              aria-pressed={active.includes(l)}
              onClick={() => toggleLang(l)}
            >
              {l.toUpperCase()}
            </Button>
          ))}
        </fieldset>
      )}
      <div ref={noticeRef} className="space-y-1">
        {notice && (
          <p role={notice.ok ? 'status' : 'alert'} className={notice.ok ? 'text-sm' : 'text-sm text-destructive'}>
            {t(notice.key)}
          </p>
        )}
        {stale && <output className="block text-xs text-muted-foreground">{t('guestAgreed.refreshFailed')}</output>}
      </div>
      {view.points.length === 0 && <p>{t('guestAgreed.empty')}</p>}
      <ol className="space-y-4">
        {view.points.map((p) => (
          <li key={p.id} className="space-y-3 rounded-lg border border-border bg-card p-4">
            <div className="grid gap-3 sm:grid-cols-[repeat(auto-fit,minmax(14rem,1fr))]">
              {active.map((l) =>
                p.text[l] ? (
                  <p key={l} lang={l} className="whitespace-pre-wrap break-words">
                    {p.text[l]}
                  </p>
                ) : null,
              )}
            </div>
            <ul className="space-y-1">{forPoint(p.id).map(line)}</ul>
            {commenting === p.id ? (
              <div className="space-y-2">
                <Label htmlFor={`c-${p.id}`}>{t('guestAgreed.commentLabel')}</Label>
                <Textarea id={`c-${p.id}`} ref={commentRef} value={comment} maxLength={2000} onChange={(e) => setComment(e.target.value)} />
                <div className="flex gap-2">
                  <Button type="button" size="sm" disabled={busy || !comment.trim()} onClick={() => send(p.id, 'commented')}>
                    {t('guestAgreed.send')}
                  </Button>
                  <Button type="button" size="sm" variant="outline" onClick={() => setCommenting(null)}>
                    {t('guestAgreed.cancel')}
                  </Button>
                </div>
              </div>
            ) : (
              <div className="flex gap-2">
                <Button type="button" size="sm" disabled={busy} onClick={() => send(p.id, 'confirmed')}>
                  {t('guestAgreed.confirm')}
                </Button>
                <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => { setCommenting(p.id); setComment(''); }}>
                  {t('guestAgreed.comment')}
                </Button>
              </div>
            )}
          </li>
        ))}
      </ol>
      {view.points.length > 0 && (
        <div className="space-y-2">
          <ul className="space-y-1">{forAll.map(line)}</ul>
          <Button type="button" disabled={busy} onClick={() => send(null, 'confirmed')}>
            {t('guestAgreed.confirmAll')}
          </Button>
        </div>
      )}
    </Page>
  );
}

function Page({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="min-h-dvh bg-background text-foreground">
      <main className="mx-auto max-w-3xl space-y-4 px-4 py-6 sm:px-6">
        <h1 className="font-display text-xl font-semibold">{title}</h1>
        {children}
      </main>
    </div>
  );
}
