import { useEffect, useLayoutEffect, useRef } from 'react';
import type { TranscriptMessage } from '../api';
import { useI18n } from '../i18n';

// Inside-message rendering carries the clock time only: the calendar date is
// already given by the day-boundary headers above the messages.
export function formatInstant(iso: string, locale: string): string {
  return new Date(iso).toLocaleString(locale, {
    hour: '2-digit',
    minute: '2-digit',
  });
}

function PencilIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" className="h-3.5 w-3.5" aria-hidden="true">
      <path d="M13.586 3.586a2 2 0 1 1 2.828 2.828l-.793.793-2.828-2.828.793-.793zM11.379 5.793 3 14.172V17h2.828l8.38-8.379-2.83-2.828z" />
    </svg>
  );
}

function TrashIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" className="h-3.5 w-3.5" aria-hidden="true">
      <path
        fillRule="evenodd"
        d="M9 2a1 1 0 0 0-.894.553L7.382 4H4a1 1 0 0 0 0 2v10a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V6a1 1 0 1 0 0-2h-3.382l-.724-1.447A1 1 0 0 0 11 2H9zM7 8a1 1 0 0 1 2 0v6a1 1 0 1 1-2 0V8zm5-1a1 1 0 0 0-1 1v6a1 1 0 1 0 2 0V8a1 1 0 0 0-1-1z"
        clipRule="evenodd"
      />
    </svg>
  );
}

function ReplyIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" className="h-6 w-6 shrink-0" aria-hidden="true">
      <path d="M10 9V5l-7 7 7 7v-4.1c5 0 8.5 1.6 11 5.1-1-5-4-10-11-11z" />
    </svg>
  );
}

function Spinner() {
  return (
    <div
      data-testid="answer-spinner"
      className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-slate-600 border-t-emerald-300"
    />
  );
}

interface MessageActionsProps {
  visible: boolean;
  confirmingDelete: boolean;
  onEdit: () => void;
  onDeleteRequest: () => void;
  onDeleteConfirm: () => void;
  onDeleteCancel: () => void;
}

function EditDeleteButtons(props: MessageActionsProps) {
  const { t } = useI18n();
  const visibility = props.visible
    ? 'opacity-100'
    : 'opacity-0 group-hover:opacity-100 focus-within:opacity-100';
  if (props.confirmingDelete) {
    return (
      <div
        onClick={(event) => event.stopPropagation()}
        className={`flex flex-col items-center gap-1 transition-opacity ${visibility}`}
      >
        <span className="text-center text-[10px] leading-tight text-slate-300">
          {t('webui.delete_confirm')}
        </span>
        <button
          type="button"
          onClick={props.onDeleteConfirm}
          className="rounded bg-red-800/80 px-1.5 py-0.5 text-[10px] text-slate-100 hover:bg-red-700"
        >
          {t('webui.yes')}
        </button>
        <button
          type="button"
          onClick={props.onDeleteCancel}
          className="rounded border border-slate-600 px-1.5 py-0.5 text-[10px] text-slate-300 hover:bg-slate-700"
        >
          {t('webui.cancel')}
        </button>
      </div>
    );
  }
  return (
    <div
      onClick={(event) => event.stopPropagation()}
      className={`flex flex-col items-center gap-1 transition-opacity ${visibility}`}
    >
      <button
        type="button"
        aria-label={t('webui.edit')}
        title={t('webui.edit')}
        onClick={props.onEdit}
        className="rounded p-1 text-slate-300 hover:bg-emerald-800 hover:text-slate-100"
      >
        <PencilIcon />
      </button>
      <button
        type="button"
        aria-label={t('webui.delete')}
        title={t('webui.delete_title')}
        onClick={props.onDeleteRequest}
        className="rounded p-1 text-slate-300 hover:bg-emerald-800 hover:text-red-300"
      >
        <TrashIcon />
      </button>
    </div>
  );
}

export interface MessageBubbleProps {
  message: TranscriptMessage;
  answer: TranscriptMessage | null;
  editing: boolean;
  editDraft: string;
  active: boolean;
  confirmingDelete: boolean;
  onToggleActive: () => void;
  onEditDraftChange: (value: string) => void;
  onEditStart: () => void;
  onEditCancel: () => void;
  onEditSave: () => void;
  onDeleteRequest: () => void;
  onDeleteConfirm: () => void;
  onDeleteCancel: () => void;
  onReplyClick: (sourceId: number) => void;
}

function reducedMotion(): boolean {
  return (
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  );
}

export function MessageBubble(props: MessageBubbleProps) {
  const { locale } = useI18n();
  const { t } = useI18n();
  const { message, answer } = props;
  const inbound = message.direction === 'inbound';

  const rowRef = useRef<HTMLDivElement>(null);
  const unmergedWidthRef = useRef(0);
  const merged = inbound && answer !== null;

  // FLIP width animation: while unmerged a ResizeObserver remembers the row's
  // shrink-to-fit width; the moment the answer merges, the row is pinned back
  // to that width before paint and then transitioned to full width, so the
  // composite visibly stretches instead of snapping.
  useEffect(() => {
    if (merged || typeof ResizeObserver === 'undefined') {
      return;
    }
    const row = rowRef.current;
    if (!row) {
      return;
    }
    const observer = new ResizeObserver(() => {
      unmergedWidthRef.current = row.offsetWidth;
    });
    observer.observe(row);
    return () => observer.disconnect();
  }, [merged]);

  useLayoutEffect(() => {
    if (!merged || reducedMotion()) {
      return;
    }
    const row = rowRef.current;
    const startWidth = unmergedWidthRef.current;
    if (!row || startWidth === 0) {
      return;
    }
    row.style.transition = 'none';
    row.style.width = `${startWidth}px`;
    const frame = requestAnimationFrame(() => {
      row.style.transition = 'width 450ms ease';
      row.style.width = '100%';
    });
    const cleanup = () => {
      row.style.transition = '';
      row.style.width = '';
    };
    row.addEventListener('transitionend', cleanup, { once: true });
    return () => {
      cancelAnimationFrame(frame);
      row.removeEventListener('transitionend', cleanup);
      cleanup();
    };
  }, [merged]);

  if (!inbound) {
    // Non-direct outbound rows render as plain bubbles with a timestamp. A
    // reminder notification additionally carries the excerpt of the message
    // that scheduled it, stuck to the top of the bubble in a darker shade of
    // the green user-message tint, clickable to jump to the source.
    const source = message.reminder_source;
    return (
      <div
        data-message-id={message.id}
        className="group relative max-w-[80%] self-start rounded-2xl bg-slate-800 px-4 py-2 text-slate-200"
      >
        <span className="absolute top-1.5 right-3 text-[10px] text-slate-400">
          {formatInstant(message.sent_at, locale)}
        </span>
        {source !== null && (
          <button
            type="button"
            data-testid="reminder-reply-row"
            onClick={(event) => {
              event.stopPropagation();
              props.onReplyClick(source.id);
            }}
            className="-mx-4 -mt-2 mb-1.5 flex items-center gap-2 rounded-t-2xl bg-emerald-950/80 py-1.5 pr-10 pl-3 text-left text-emerald-100/90 hover:bg-emerald-900/80"
          >
            <ReplyIcon />
            <span className="line-clamp-2 text-xs">{source.body}</span>
          </button>
        )}
        <p className="pr-10 whitespace-pre-wrap text-sm">{message.body}</p>
      </div>
    );
  }

  const body = props.editing ? (
    <div onClick={(event) => event.stopPropagation()} className="flex flex-col gap-2">
      <textarea
        value={props.editDraft}
        onChange={(event) => props.onEditDraftChange(event.target.value)}
        rows={3}
        className="w-full resize-y rounded-md border border-slate-600 bg-slate-900 px-2 py-1 text-sm text-slate-100 focus:border-emerald-500 focus:outline-none"
      />
      <div className="flex justify-end gap-2">
        <button
          type="button"
          onClick={props.onEditCancel}
          className="rounded-md border border-slate-600 px-2 py-1 text-xs text-slate-300 hover:bg-slate-700"
        >
          {t('webui.cancel')}
        </button>
        <button
          type="button"
          onClick={props.onEditSave}
          disabled={!props.editDraft.trim()}
          className="rounded-md bg-emerald-700 px-2 py-1 text-xs text-slate-100 hover:bg-emerald-600 disabled:opacity-50"
        >
          {t('webui.save')}
        </button>
      </div>
    </div>
  ) : (
    <p className="pr-10 whitespace-pre-wrap text-sm">{message.body}</p>
  );

  // The action column lives inside the bubble on its left: edit/delete
  // buttons on top, the waiting spinner pinned to the bottom corner while the
  // answer is outstanding. The answer half is always mounted inside a zero-or
  // full-height grid track so its arrival animates as a downward roll-out.
  return (
    <div
      ref={rowRef}
      data-message-id={message.id}
      className={`group flex items-stretch self-end ${merged ? 'w-full' : 'max-w-[80%]'}`}
    >
      <div onClick={props.onToggleActive} className="flex min-w-0 flex-1 flex-col">
        <div
          data-testid="inbound-bubble"
          className={`relative flex items-stretch gap-1 bg-emerald-900/60 px-3 py-2 text-slate-100 transition-[border-radius] duration-500 ${
            merged ? 'rounded-t-2xl' : 'rounded-2xl'
          }`}
        >
          {!props.editing && (
            <span className="absolute top-1.5 right-3 text-[10px] text-slate-400">
              {formatInstant(message.sent_at, locale)}
            </span>
          )}
          <div className="flex flex-col items-center justify-between pb-0.5">
            <EditDeleteButtons
              visible={props.active}
              confirmingDelete={props.confirmingDelete}
              onEdit={props.onEditStart}
              onDeleteRequest={props.onDeleteRequest}
              onDeleteConfirm={props.onDeleteConfirm}
              onDeleteCancel={props.onDeleteCancel}
            />
            {!merged && !props.editing && <Spinner />}
          </div>
          <div className="min-w-0 flex-1 pt-0.5">{body}</div>
        </div>
        <div
          className={`grid transition-[grid-template-rows] duration-500 ease-out ${
            merged ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]'
          }`}
        >
          <div className="min-h-0 overflow-hidden">
            {merged && (
              <div
                data-testid="merged-answer"
                className="rounded-b-2xl bg-slate-800 px-4 py-2 text-slate-200"
              >
                <p className="whitespace-pre-wrap text-sm">{answer.body}</p>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
