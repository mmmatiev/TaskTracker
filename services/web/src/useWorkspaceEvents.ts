import { useEffect, useRef } from "react";

export function useWorkspaceEvents(enabled: boolean, onChange: () => void) {
  const callback = useRef(onChange);
  callback.current = onChange;
  useEffect(() => {
    if (!enabled) return;
    // Keep the same EventSource across reconnects so Last-Event-ID is sent.
    const stream = new EventSource("/api/v1/events");
    let timer: number | undefined;
    function invalidate() {
      if (timer !== undefined) return;
      timer = window.setTimeout(() => {
        timer = undefined;
        callback.current();
      }, 250);
    }
    stream.addEventListener("invalidate", invalidate);
    stream.addEventListener("reset", invalidate);
    return () => {
      stream.close();
      window.clearTimeout(timer);
    };
  }, [enabled]);
}
