import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { ProgressEvent } from "./api";

/**
 * Live import progress from GET /api/events (Server-Sent Events).
 * Returns the latest event per paper, and refreshes paper data whenever a paper's
 * status changes (for example when an import finishes or fails).
 */
export function useImportProgress(): Record<string, ProgressEvent> {
  const qc = useQueryClient();
  const [progress, setProgress] = useState<Record<string, ProgressEvent>>({});
  const lastStatus = useRef<Record<string, string>>({});

  useEffect(() => {
    const source = new EventSource("/api/events");
    source.addEventListener("paper", (e) => {
      const event = JSON.parse((e as MessageEvent).data) as ProgressEvent;
      setProgress((prev) => ({ ...prev, [event.paper_id]: event }));
      if (lastStatus.current[event.paper_id] !== event.status) {
        lastStatus.current[event.paper_id] = event.status;
        qc.invalidateQueries({ queryKey: ["papers"] });
        qc.invalidateQueries({ queryKey: ["paper", event.paper_id] });
      }
    });
    return () => source.close();
  }, [qc]);

  return progress;
}
