import { useMutation, useQuery } from '@tanstack/react-query';
import { Send, Sparkles } from 'lucide-react';
import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { type Approval, ApiError, api } from '@/lib/api';
import { AiLabel } from './MinutesApproval';
import { ErrorNotice } from './ErrorNotice';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';

const LANGUAGES = ['en', 'ru', 'kk'] as const;
const EMAIL_RE = /^[^\s@<>,;]+@[^\s@<>,;]+$/;

/** Maps a failed call to a translated message: 409 = not approved or nothing to follow up, 404 = gone. */
function useMessage() {
  const { t } = useTranslation();
  return (error: unknown) => {
    if (error instanceof ApiError && error.status === 409) return error.message || t('followupLetter.conflict');
    if (error instanceof ApiError && error.status === 404) return t('followupLetter.notFound');
    if (error instanceof ApiError && error.status === 502) return t('followupLetter.deliveryFailed');
    if (error instanceof ApiError && error.status === 503) return t('followupLetter.emailNotConfigured');
    return t('followupLetter.failed');
  };
}

export function FollowUpLetter({ meetingId, language }: { meetingId: string; language: string }) {
  const { t } = useTranslation();
  const message = useMessage();
  const entities = useQuery({ queryKey: ['entities'], queryFn: api.listEntities });
  const [entityId, setEntityId] = useState('');
  const [lang, setLang] = useState(
    LANGUAGES.includes(language as (typeof LANGUAGES)[number]) ? language : 'en',
  );
  const [name, setName] = useState('');
  const [to, setTo] = useState('');
  const recipient = to.trim();
  const recipientValid = EMAIL_RE.test(recipient) && recipient.length <= 254; // mirrors backend SendIn
  const [approval, setApproval] = useState<Approval | null>(null);
  const [sentAt, setSentAt] = useState<string | null>(null);

  // Results of in-flight calls are ignored when the selection or the letter changed meanwhile.
  const selection = useRef('');
  selection.current = `${entityId}|${lang}`;
  const currentId = useRef<string | null>(null);
  currentId.current = approval?.id ?? null;

  const draft = useMutation({
    mutationFn: (vars: { key: string }) => api.draftFollowup(meetingId, entityId, lang).then((row) => ({ row, key: vars.key })),
    onSuccess: ({ row, key }) => {
      if (key !== selection.current) return;
      setApproval(row);
      setSentAt(null);
    },
  });
  // The draft starts in `draft`; a named reviewer must be set before the same person approves.
  const approve = useMutation({
    mutationFn: async (vars: { id: string; state: string; reviewer: string }) => {
      let row: Approval | null = null;
      // Keep the review step so a failed approve can be retried without a second sendForReview (409).
      if (vars.state === 'draft') {
        row = await api.sendForReview(vars.id, [vars.reviewer]);
        if (currentId.current === vars.id) setApproval(row);
      }
      return api.approveMinutes(vars.id, vars.reviewer);
    },
    onSuccess: (row, vars) => {
      if (currentId.current === vars.id) setApproval(row);
    },
  });
  const send = useMutation({
    mutationFn: (vars: { id: string; to: string }) => api.sendFollowup(vars.id, vars.to),
    onSuccess: (result, vars) => {
      if (currentId.current === vars.id) setSentAt(result.sent_at);
    },
  });

  const resetAll = () => {
    draft.reset();
    approve.reset();
    send.reset();
  };
  const clearLetter = () => {
    setApproval(null);
    setSentAt(null);
    resetAll();
  };
  const busy = draft.isPending || approve.isPending || send.isPending;

  const approved = approval?.state === 'approved' || approval?.state === 'signed';
  const error = draft.error ?? approve.error ?? send.error; // reset() on each action leaves only the latest

  return (
    <div className="space-y-3" data-testid="followup-letter">
      <p className="text-sm text-muted-foreground">{t('followupLetter.hint')}</p>
      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1.5">
          <Label htmlFor="followup-entity">{t('followupLetter.counterparty')}</Label>
          <Select
            value={entityId}
            onValueChange={(value) => {
              setEntityId(value);
              clearLetter();
            }}
          >
            <SelectTrigger id="followup-entity" className="w-52">
              <SelectValue placeholder={t('followupLetter.choose')} />
            </SelectTrigger>
            <SelectContent>
              {(entities.data ?? []).map((entity) => (
                <SelectItem key={entity.id} value={entity.id}>
                  {entity.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="followup-language">{t('followupLetter.language')}</Label>
          <Select
            value={lang}
            onValueChange={(value) => {
              setLang(value);
              clearLetter();
            }}
          >
            <SelectTrigger id="followup-language" className="w-28">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {LANGUAGES.map((code) => (
                <SelectItem key={code} value={code}>
                  {code.toUpperCase()}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <Button
          type="button"
          size="sm"
          disabled={!entityId || busy || sentAt !== null}
          onClick={() => {
            resetAll();
            draft.mutate({ key: selection.current });
          }}
        >
          <Sparkles aria-hidden="true" />
          {draft.isPending ? t('followupLetter.drafting') : t('followupLetter.draft')}
        </Button>
        {sentAt !== null && (
          <Button type="button" size="sm" variant="outline" onClick={clearLetter}>
            {t('followupLetter.newLetter')}
          </Button>
        )}
      </div>
      {entities.isError && <p className="text-sm text-destructive">{t('followupLetter.entitiesFailed')}</p>}
      {entities.isSuccess && entities.data.length === 0 && (
        <p className="text-sm text-muted-foreground">{t('followupLetter.noEntities')}</p>
      )}

      {approval && (
        <div className="space-y-2">
          <AiLabel approval={approval} />
          <pre
            className="whitespace-pre-wrap rounded-lg border border-border bg-muted/30 p-3 text-sm"
            data-testid="followup-text"
          >
            {approval.text}
          </pre>
          <div className="flex flex-wrap items-center gap-2">
            {!approved && (
              <>
                <Input
                  aria-label={t('followupLetter.reviewerName')}
                  aria-describedby="followup-reviewer-hint"
                  placeholder={t('followupLetter.reviewerName')}
                  className="h-8 w-44"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                />
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={!name.trim() || approve.isPending}
                  onClick={() => {
                    resetAll();
                    approve.mutate({ id: approval.id, state: approval.state, reviewer: name.trim() });
                  }}
                >
                  {t('followupLetter.approve')}
                </Button>
                <span id="followup-reviewer-hint" className="basis-full text-xs text-muted-foreground">
                  {t('followupLetter.reviewerHint')}
                </span>
              </>
            )}
            <Input
              type="email"
              aria-label={t('followupLetter.recipient')}
              aria-invalid={recipient !== '' && !recipientValid}
              placeholder={t('followupLetter.recipientPlaceholder')}
              className="h-8 w-56"
              value={to}
              onChange={(event) => setTo(event.target.value)}
            />
            <Button
              type="button"
              size="sm"
              disabled={!approved || busy || sentAt !== null || !recipientValid}
              aria-describedby={!approved ? 'followup-needs-approval' : undefined}
              onClick={() => {
                resetAll();
                send.mutate({ id: approval.id, to: recipient });
              }}
            >
              <Send aria-hidden="true" />
              {t('followupLetter.send')}
            </Button>
            {!approved && (
              <span id="followup-needs-approval" className="text-xs text-muted-foreground">
                {t('followupLetter.needsApproval')}</span>
            )}
          </div>
          {recipient !== '' && !recipientValid && (
            <p className="text-xs text-destructive">{t('followupLetter.recipientInvalid')}</p>
          )}
          {sentAt && (
            <output className="block text-sm text-muted-foreground">
              {t('followupLetter.sent', { date: new Date(sentAt).toLocaleString() })}
            </output>
          )}
        </div>
      )}
      {error && <ErrorNotice message={message(error)} error={error} />}
    </div>
  );
}
