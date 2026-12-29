import { useMutation, useQueryClient } from '@tanstack/react-query';
import { BadgeCheck, Pencil, PenLine, ShieldAlert } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { type Approval, api, type Minutes } from '@/lib/api';
import { NcaError, signWithNcaLayer } from '@/lib/ncalayer';
import { useSession } from '@/lib/session';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Textarea } from './ui/textarea';

/** The AI label every surface shows until a named person approves (AI Law 230-VIII). */
export function AiLabel({ approval }: { approval: Approval | null }) {
  const { t, i18n } = useTranslation();
  const approved = approval?.state === 'approved' || approval?.state === 'signed';
  if (!approved) {
    return (
      <output className="flex items-center gap-2 text-sm text-warn" data-testid="ai-label">
        <ShieldAlert aria-hidden="true" className="size-4 shrink-0" />
        {t('approval.draftLabel')}
      </output>
    );
  }
  const date = approval.approved_at
    ? new Date(approval.approved_at).toLocaleDateString(i18n.language)
    : '';
  return (
    <output
      className="flex items-center gap-2 text-sm text-muted-foreground"
      data-testid="ai-label"
    >
      <BadgeCheck aria-hidden="true" className="size-4 shrink-0" />
      {t('approval.approvedLabel', { name: approval.approver_name, date })}
    </output>
  );
}

// Body of the export without the "> label" line the backend prepends.
const bodyOf = (minutes: Minutes) =>
  minutes.approval?.text ?? minutes.markdown.replace(/^> .*\n\n/, '');

export function MinutesApproval({ minutes }: { minutes: Minutes }) {
  const { t, i18n } = useTranslation();
  const { isAdmin, canWrite } = useSession();
  const queryClient = useQueryClient();
  const [text, setText] = useState<string | null>(null);
  const [name, setName] = useState('');
  const approval = minutes.approval;
  const lang = i18n.resolvedLanguage?.startsWith('ru')
    ? 'ru'
    : i18n.resolvedLanguage?.startsWith('kk')
      ? 'kk'
      : 'en';

  const act = useMutation({
    mutationFn: async (step: 'save' | 'review' | 'approve') => {
      if (step === 'save') return api.saveMinutesDraft(minutes.meeting_id, text ?? bodyOf(minutes));
      if (!approval) throw new Error('no draft');
      if (step === 'review') return api.sendForReview(approval.id, [name.trim()]);
      return api.approveMinutes(approval.id, name.trim());
    },
    onSuccess: () => {
      setText(null);
      setName('');
      return queryClient.invalidateQueries({ queryKey: ['minutes', minutes.meeting_id] });
    },
  });

  const sign = useMutation({
    mutationFn: async () => {
      if (!approval) throw new Error('no draft');
      return api.signMinutes(approval.id, await signWithNcaLayer(approval.text));
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['minutes', minutes.meeting_id] }),
  });
  const signError =
    sign.error instanceof NcaError && sign.error.code !== 'failed'
      ? `approval.sign_${sign.error.code}`
      : 'approval.sign_failed';

  return (
    <div className="space-y-2" data-testid="minutes-approval">
      <AiLabel approval={approval} />
      {text !== null ? (
        <>
          <Textarea
            aria-label={t('approval.edit')}
            className="min-h-48 font-mono text-xs"
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          <div className="flex gap-2">
            <Button
              type="button"
              size="sm"
              disabled={act.isPending || !text.trim()}
              onClick={() => act.mutate('save')}
            >
              {t('approval.saveDraft')}
            </Button>
            <Button type="button" size="sm" variant="outline" onClick={() => setText(null)}>
              {t('approval.cancel')}
            </Button>
          </div>
        </>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={!canWrite}
            onClick={() => setText(bodyOf(minutes))}
          >
            <Pencil aria-hidden="true" />
            {t('approval.edit')}
          </Button>
          {(approval?.state === 'draft' || approval?.state === 'in_review') && (
            <>
              <Input
                aria-label={t('approval.yourName')}
                placeholder={t('approval.yourName')}
                className="h-8 w-44"
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
              <Button
                type="button"
                size="sm"
                disabled={act.isPending || !name.trim()}
                onClick={() => act.mutate(approval.state === 'draft' ? 'review' : 'approve')}
              >
                {t(approval.state === 'draft' ? 'approval.sendForReview' : 'approval.approve')}
              </Button>
            </>
          )}
          {approval?.state === 'approved' && isAdmin && canWrite && (
            <Button type="button" size="sm" disabled={sign.isPending} onClick={() => sign.mutate()}>
              <PenLine aria-hidden="true" />
              {t('approval.sign')}
            </Button>
          )}
          {approval?.state === 'signed' && (
            <>
              <a
                className="text-sm underline"
                href={`/api/approvals/${encodeURIComponent(approval.id)}/signature.cms`}
              >
                {t('approval.downloadSignature')}
              </a>
              <a
                className="text-sm underline"
                href={`/api/approvals/${encodeURIComponent(approval.id)}/signature.pdf?language=${encodeURIComponent(lang)}`}
              >
                {t('approval.downloadSignedPdf')}
              </a>
            </>
          )}
        </div>
      )}
      {sign.isError && (
        <p role="alert" className="text-sm text-destructive">
          {t(signError)}
        </p>
      )}
      {act.isError && (
        <p role="alert" className="text-sm text-destructive">
          {t('approval.failed')}
        </p>
      )}
    </div>
  );
}
