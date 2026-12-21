import type { TranscriptMessage } from '../api';
import { useI18n } from '../i18n';

export function formatInstant(iso: string, locale: string): string {
  return new Date(iso).toLocaleString(locale, {
    day: 'numeric',
    month: 'short',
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

interface MessageActionsProps {
  visible: boolean;
  confirmingDelete: boolean;
  onEdit: () => void;
  onDeleteRequest: () => void;
  onDeleteConfirm: () => void;
  onDeleteCancel: () => void;
}

function MessageActions(props: MessageActionsProps) {
  const { t } = useI18n();
  const visibility = props.visible
    ? 'opacity-100'
    : 'opacity-0 group-hover:opacity-100 focus-within:opacity-100';
  if (props.confirmingDelete) {
    return (
      <div
        onClick={(event) => event.stopPropagation()}
        className={`mt-1 flex items-center gap-2 text-[11px] transition-opacity ${visibility}`}
      >
        <span className="text-slate-300">{t('webui.delete_confirm')}</span>
        <button
          type="button"
          onClick={props.onDeleteConfirm}
          className="rounded bg-red-800/80 px-2 py-0.5 text-slate-100 hover:bg-red-700"
        >
          {t('webui.yes')}
        </button>
        <button
          type="button"
          onClick={props.onDeleteCancel}
          className="rounded border border-slate-600 px-2 py-0.5 text-slate-300 hover:bg-slate-700"
        >
          {t('webui.cancel')}
        </button>
      </div>
    );
  }
  return (
    <div
      onClick={(event) => event.stopPropagation()}
      className={`mt-1 flex items-center gap-2 transition-opacity ${visibility}`}
    >
      <button
        type="button"
        aria-label={t('webui.edit')}
        title={t('webui.edit')}
        onClick={props.onEdit}
        className="rounded p-1 text-slate-400 hover:bg-slate-700 hover:text-slate-200"
      >
        <PencilIcon />
      </button>
      <button
        type="button"
        aria-label={t('webui.delete')}
        title={t('webui.delete_title')}
        onClick={props.onDeleteRequest}
        className="rounded p-1 text-slate-400 hover:bg-slate-700 hover:text-red-300"
      >
        <TrashIcon />
      </button>
    </div>
  );
}

export interface MessageBubbleProps {
  message: TranscriptMessage;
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
}

export function MessageBubble(props: MessageBubbleProps) {
  const { t, locale } = useI18n();
  const { message } = props;
  const inbound = message.direction === 'inbound';
  return (
    <div
      onClick={props.onToggleActive}
      className={`group max-w-[80%] rounded-2xl px-4 py-2 ${
        inbound
          ? 'self-end bg-emerald-900/60 text-slate-100'
          : 'self-start bg-slate-800 text-slate-200'
      }`}
    >
      {props.editing ? (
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
        <>
          <p className="whitespace-pre-wrap text-sm">{message.body}</p>
          <p className="mt-1 text-right text-[10px] text-slate-400">
            {formatInstant(message.sent_at, locale)}
          </p>
          {inbound && (
            <MessageActions
              visible={props.active}
              confirmingDelete={props.confirmingDelete}
              onEdit={props.onEditStart}
              onDeleteRequest={props.onDeleteRequest}
              onDeleteConfirm={props.onDeleteConfirm}
              onDeleteCancel={props.onDeleteCancel}
            />
          )}
        </>
      )}
    </div>
  );
}
