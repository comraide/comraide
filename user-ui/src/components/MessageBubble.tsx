import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { TranscriptMessage } from '../api';
import type { GroupedMessagePart } from '../transcriptItems';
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
  onEdit?: () => void;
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
      {props.onEdit !== undefined && (
        <button
          type="button"
          aria-label={t('webui.edit')}
          title={t('webui.edit')}
          onClick={props.onEdit}
          className="rounded p-1 text-slate-300 hover:bg-emerald-800 hover:text-slate-100"
        >
          <PencilIcon />
        </button>
      )}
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

// The clock time floats in the top right corner of the body area and the body
// starts below it, so long messages keep the full width. A short message may
// instead share the first line with the corner cluster: the component measures
// whether the whole body renders as a single line that fits beside the cluster
// with a decent gap, in which case the top padding is dropped and the message
// rises to the top row.
const CORNER_GAP_PX = 16;

function CornerAdaptiveContent(props: {
  time: string;
  showSpinner: boolean;
  body: string;
  large: boolean;
}) {
  const [compact, setCompact] = useState(false);
  const textRef = useRef<HTMLSpanElement | null>(null);
  const clusterRef = useRef<HTMLSpanElement | null>(null);
  const containerRef = useRef<HTMLParagraphElement | null>(null);

  useLayoutEffect(() => {
    const measure = () => {
      const span = textRef.current;
      const cluster = clusterRef.current;
      const box = containerRef.current;
      if (!span || !cluster || !box) {
        return;
      }
      // An inline element yields one client rect per line fragment, so a
      // single rect proves the body never wraps; widths are then compared
      // against the container with the gap reserve.
      const singleLine = span.getClientRects().length <= 1;
      const fits = span.offsetWidth + cluster.offsetWidth + CORNER_GAP_PX <= box.clientWidth;
      setCompact(singleLine && fits);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') {
      return;
    }
    const observer = new ResizeObserver(measure);
    for (const element of [textRef.current, clusterRef.current, containerRef.current]) {
      if (element) {
        observer.observe(element);
      }
    }
    return () => observer.disconnect();
  }, [props.body, props.time, props.showSpinner]);

  // The relative wrapper is the positioning context of the corner cluster:
  // the time anchors to the text area itself, so inside a reminder
  // notification it sits over the notification body rather than over the
  // reply excerpt row flush above.
  return (
    <div className="relative">
      <span
        ref={clusterRef}
        className="absolute top-0 right-0 flex items-center gap-1.5 text-[10px] text-slate-400"
      >
        {props.showSpinner && <Spinner />}
        {props.time}
      </span>
      <p
        ref={containerRef}
        className={`${compact ? '' : 'pt-4'} whitespace-pre-wrap ${props.large ? 'text-lg' : 'text-sm'}`}
      >
        <span ref={textRef}>{props.body}</span>
      </p>
    </div>
  );
}

function EditForm(props: {
  editDraft: string;
  onEditDraftChange: (value: string) => void;
  onEditCancel: () => void;
  onEditSave: () => void;
}) {
  const { t } = useI18n();
  return (
    <div onClick={(event) => event.stopPropagation()} className="flex flex-col gap-2">
      <textarea
        value={props.editDraft}
        onChange={(event) => props.onEditDraftChange(event.target.value)}
        rows={3}
        className="w-full resize-y rounded-md border border-slate-600 bg-slate-900 px-2 py-1 text-lg text-slate-100 focus:border-emerald-500 focus:outline-none"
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
  );
}

export function MessageBubble(props: MessageBubbleProps) {
  const { locale } = useI18n();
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
    // Independent system messages mirror the user's rows: the action column —
    // delete only, there is nothing to edit in a system message — sits outside
    // the bubble on the right and reveals on hover or tap exactly the same way.
    return (
      <div
        data-message-id={message.id}
        className="group flex max-w-[80%] items-stretch self-start"
      >
        <div
          onClick={props.onToggleActive}
          className="relative min-w-0 flex-1 rounded-2xl bg-slate-800 px-4 py-2 text-slate-200"
        >
          {source !== null && (
          <button
            type="button"
            data-testid="reminder-reply-row"
            onClick={(event) => {
              event.stopPropagation();
              props.onReplyClick(source.id);
            }}
            className="-mx-4 -mt-2 mb-1.5 flex items-center gap-2 rounded-t-2xl bg-[#0c1714] px-3 py-1.5 text-left text-emerald-100/80 hover:bg-[#142420]"
          >
            <ReplyIcon />
            <span className="line-clamp-2 text-xs">{source.body}</span>
          </button>
        )}
          {message.html ? (
            // Rich rows carry server-rendered HTML instantiated from the fixed
            // shared template with escaped dynamic values, so direct injection
            // is safe without a client-side sanitizer. The content is always
            // tall enough that the corner time gets its own strip unconditionally.
            <div className="relative">
              <span className="absolute top-0 right-0 flex items-center gap-1.5 text-[10px] text-slate-400">
                {formatInstant(message.sent_at, locale)}
              </span>
              <div className="pt-4" dangerouslySetInnerHTML={{ __html: message.html }} />
            </div>
          ) : (
            <CornerAdaptiveContent
              time={formatInstant(message.sent_at, locale)}
              showSpinner={false}
              body={message.body}
              large={false}
            />
          )}
        </div>
        <div className="flex w-7 shrink-0 flex-col items-center pt-1.5 pl-1">
          <EditDeleteButtons
            visible={props.active}
            confirmingDelete={props.confirmingDelete}
            onDeleteRequest={props.onDeleteRequest}
            onDeleteConfirm={props.onDeleteConfirm}
            onDeleteCancel={props.onDeleteCancel}
          />
        </div>
      </div>
    );
  }

  const editForm = (
    <EditForm
      editDraft={props.editDraft}
      onEditDraftChange={props.onEditDraftChange}
      onEditCancel={props.onEditCancel}
      onEditSave={props.onEditSave}
    />
  );

  // The action column lives outside the bubble on its left, while the waiting
  // spinner sits inside at the top right, just before the clock time. The
  // answer half is always mounted inside a zero-or full-height grid track so
  // its arrival animates as a downward roll-out.
  return (
    <div
      ref={rowRef}
      data-message-id={message.id}
      className={`group flex items-stretch self-end ${merged ? 'w-full' : 'max-w-[80%]'}`}
    >
      <div className="flex w-7 shrink-0 flex-col items-center pt-1.5 pr-1">
        <EditDeleteButtons
          visible={props.active}
          confirmingDelete={props.confirmingDelete}
          onEdit={props.onEditStart}
          onDeleteRequest={props.onDeleteRequest}
          onDeleteConfirm={props.onDeleteConfirm}
          onDeleteCancel={props.onDeleteCancel}
        />
      </div>
      <div onClick={props.onToggleActive} className="flex min-w-0 flex-1 flex-col">
        <div
          data-testid="inbound-bubble"
          className={`relative bg-emerald-900/60 px-3 py-2 text-slate-100 transition-[border-radius] duration-500 ${
            merged ? 'rounded-t-2xl' : 'rounded-2xl'
          }`}
        >
          {props.editing ? (
            <div className="min-w-0">{editForm}</div>
          ) : (
            <CornerAdaptiveContent
              time={formatInstant(message.sent_at, locale)}
              showSpinner={!merged}
              body={message.body}
              large
            />
          )}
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

export interface EventGroupBubbleProps {
  parts: GroupedMessagePart[];
  editingId: number | null;
  editDraft: string;
  activeId: number | null;
  confirmingDeleteId: number | null;
  onToggleActive: (message: TranscriptMessage) => void;
  onEditDraftChange: (value: string) => void;
  onEditStart: (message: TranscriptMessage) => void;
  onEditCancel: () => void;
  onEditSave: () => void;
  onDeleteRequest: (message: TranscriptMessage) => void;
  onDeleteConfirm: (message: TranscriptMessage) => void;
  onDeleteCancel: () => void;
}

export function EventGroupBubble(props: EventGroupBubbleProps) {
  const { locale } = useI18n();
  const answeredParts = props.parts.filter(
    (part): part is GroupedMessagePart & { answer: TranscriptMessage } => part.answer !== null,
  );
  const root = props.parts[0]?.message;
  if (root === undefined) {
    return null;
  }
  const hasAnswers = answeredParts.length > 0;

  return (
    <div
      data-message-id={root.id}
      data-testid="event-group"
      className="flex w-full flex-col self-end"
    >
      {props.parts.map((part, index) => {
        const message = part.message;
        const rounding = [
          index === 0 ? 'rounded-t-2xl' : '',
          index === props.parts.length - 1 && !hasAnswers ? 'rounded-b-2xl' : '',
        ]
          .filter(Boolean)
          .join(' ');
        return (
          <div key={message.id} className="group flex items-stretch">
            <div className="flex w-7 shrink-0 flex-col items-center pt-1.5 pr-1">
              <EditDeleteButtons
                visible={props.activeId === message.id}
                confirmingDelete={props.confirmingDeleteId === message.id}
                onEdit={() => props.onEditStart(message)}
                onDeleteRequest={() => props.onDeleteRequest(message)}
                onDeleteConfirm={() => props.onDeleteConfirm(message)}
                onDeleteCancel={props.onDeleteCancel}
              />
            </div>
            <div
              className={`min-w-0 flex-1 overflow-hidden bg-emerald-900/60 text-slate-100 ${rounding}`}
            >
              {index > 0 && (
                <div
                  aria-hidden="true"
                  data-testid="event-group-source-separator"
                  className="h-px bg-slate-950"
                />
              )}
              <div
                data-message-id={message.id}
                data-testid="event-group-source"
                onClick={() => props.onToggleActive(message)}
                className="px-3 py-2"
              >
                {props.editingId === message.id ? (
                  <EditForm
                    editDraft={props.editDraft}
                    onEditDraftChange={props.onEditDraftChange}
                    onEditCancel={props.onEditCancel}
                    onEditSave={props.onEditSave}
                  />
                ) : (
                  <CornerAdaptiveContent
                    time={formatInstant(message.sent_at, locale)}
                    showSpinner={part.answer === null}
                    body={message.body}
                    large
                  />
                )}
              </div>
            </div>
          </div>
        );
      })}
      {hasAnswers && (
        <div className="flex items-stretch">
          <div aria-hidden="true" className="w-7 shrink-0 pr-1" />
          <div className="min-w-0 flex-1 overflow-hidden rounded-b-2xl">
            {answeredParts.map((part, index) => {
              const answer = part.answer;
              return (
                <div key={answer.id}>
                  {index > 0 && (
                    <div
                      aria-hidden="true"
                      data-testid="event-group-answer-separator"
                      className="h-px bg-slate-700"
                    />
                  )}
                  <div
                    data-testid="event-group-answer"
                    className="bg-slate-800 px-4 py-2 text-slate-200"
                  >
                    <p className="whitespace-pre-wrap text-sm">{answer.body}</p>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
