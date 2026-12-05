// Display rules. A number is shown only when the server computed it; a missing scale shows "—", never a guess.
import type { ExerciseSummary, Workout, WorkoutSet } from "./api";

export const num = (v: number | null | undefined, digits = 0) => (v == null ? null : v.toFixed(digits));

export const kg = (v: number | null | undefined) => (v ? `${num(v, v % 1 ? 1 : 0)} kg` : "Bodyweight");
export const plural = (n: number, one: string) => `${n} ${n === 1 ? one : `${one}s`}`;

export function setLine(s: WorkoutSet): string {
  const load = kg(s.load_kg);
  const reps = s.reps != null ? ` × ${s.reps}` : "";
  const rpe = s.rpe != null ? ` @ RPE ${num(s.rpe, s.rpe % 1 ? 1 : 0)}` : "";
  return `${load}${reps}${rpe}`;
}

export function day(iso: string): string {
  // A bare "YYYY-MM-DD" is a calendar day, not UTC midnight; parsing it as UTC shows the day before west of Greenwich.
  const d = /^\d{4}-\d{2}-\d{2}$/.test(iso) ? new Date(`${iso}T12:00:00`) : new Date(iso);
  return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
}

export function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

export function duration(w: Workout): string | null {
  if (!w.ended_at) return null;
  const min = Math.round((Date.parse(w.ended_at) - Date.parse(w.started_at)) / 60000);
  return min >= 60 ? `${Math.floor(min / 60)} h ${min % 60} min` : `${min} min`;
}

export function isToday(iso: string): boolean {
  const d = new Date(iso);
  const n = new Date();
  return d.getFullYear() === n.getFullYear() && d.getMonth() === n.getMonth() && d.getDate() === n.getDate();
}

export function volume(w: Workout): number {
  return w.sets.reduce((t, s) => t + (s.load_kg ?? 0) * (s.reps ?? 0), 0);
}

/** Sets grouped by exercise, in the order the exercises were first done. */
export function byExercise(sets: WorkoutSet[]): [string, WorkoutSet[]][] {
  const m = new Map<string, WorkoutSet[]>();
  for (const s of [...sets].sort((a, b) => a.position - b.position)) {
    m.set(s.exercise_id, [...(m.get(s.exercise_id) ?? []), s]);
  }
  return [...m.entries()];
}

export function nameOf(lib: ExerciseSummary[] | null, id: string): string {
  return lib?.find((e) => e.id === id)?.name ?? id.replace(/_/g, " ").replace(/^./, (x) => x.toUpperCase());
}

export const pending = (s: WorkoutSet) => s.status === "queued" || s.status === "analysing";
