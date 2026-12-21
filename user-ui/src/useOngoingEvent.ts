import { useCallback, useEffect, useState } from 'react';
import { fetchOngoing, finishOngoing } from './api';

const POLL_INTERVAL_MS = 3000;

export interface OngoingEventState {
  finishLabel: string | null;
  finishing: boolean;
  finish: () => Promise<void>;
}

// The open continuous activity, polled on the transcript cadence. Finishing
// hides the button optimistically; the next poll is the source of truth, so a
// failed request simply brings the button back.
export function useOngoingEvent(): OngoingEventState {
  const [finishLabel, setFinishLabel] = useState<string | null>(null);
  const [finishing, setFinishing] = useState(false);

  useEffect(() => {
    const poll = async () => {
      try {
        const state = await fetchOngoing();
        setFinishLabel(state?.finish_label ?? null);
      } catch {
        // A failed poll retries on the next tick; the button stays as is.
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, []);

  const finish = useCallback(async () => {
    setFinishing(true);
    try {
      await finishOngoing();
      setFinishLabel(null);
    } finally {
      setFinishing(false);
    }
  }, []);

  return { finishLabel, finishing, finish };
}
