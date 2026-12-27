import { useEffect, useRef, useState } from "react";

export function useWorkspaceEvents(
  enabled: boolean,
  onChange: () => Promise<boolean>,
) {
  const [lost, setLost] = useState(false);
  const callback = useRef(onChange);
  callback.current = onChange;
  useEffect(() => {
    if (!enabled) return;
    // Keep the same EventSource across reconnects so Last-Event-ID is sent.
    let stream = connect();
    let timer: number | undefined;
    function invalidate() {
      if (timer !== undefined) return;
      timer = window.setTimeout(() => {
        timer = undefined;
        callback.current();
      }, 250);
    }
    let interrupted = false;
    function disconnected() {
      interrupted = true;
      setLost(true);
    }
    function connected() {
      if (interrupted) invalidate();
      interrupted = false;
      setLost(false);
    }
    function connect() {
      const source = new EventSource("/api/v1/events");
      source.addEventListener("error", disconnected);
      source.addEventListener("open", connected);
      source.addEventListener("invalidate", invalidate);
      source.addEventListener("reset", invalidate);
      return source;
    }
    function resume() {
      if (!interrupted) return;
      // The browser may keep a stale socket open while offline.
      stream.close();
      stream = connect();
    }
    window.addEventListener("offline", disconnected);
    window.addEventListener("online", resume);
    return () => {
      window.removeEventListener("offline", disconnected);
      window.removeEventListener("online", resume);
      stream.close();
      window.clearTimeout(timer);
    };
  }, [enabled]);
  useEffect(() => {
    if (!enabled || !lost) return;
    let cancelled = false;
    let delay = 15000;
    let timer = window.setTimeout(poll, delay);
    async function poll() {
      const ok = await callback.current();
      delay = ok ? 15000 : Math.min(120000, delay * 2);
      if (!cancelled) timer = window.setTimeout(poll, delay);
    }
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [enabled, lost]);
  return enabled && lost;
}
