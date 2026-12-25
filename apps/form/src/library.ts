// The exercise library changes only when the server's spec files change, so it is fetched once per launch.
import { useEffect, useState } from "react";
import { api, ExerciseSummary } from "./api";

let pending: Promise<ExerciseSummary[]> | null = null;

export function useLibrary(): ExerciseSummary[] | null {
  const [lib, setLib] = useState<ExerciseSummary[] | null>(null);
  useEffect(() => {
    pending ??= api.exercises().catch((e) => {
      pending = null;
      throw e;
    });
    pending.then(setLib, () => setLib(null));
  }, []);
  return lib;
}
