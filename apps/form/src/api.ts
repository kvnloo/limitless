// The Form backend's data shapes (limitless/form/server.py) and a small client. The server is the source of
// truth: the app keeps no workout data of its own beyond the connection settings.
import { Platform } from "react-native";
import { getSettings } from "./settings";

export type Band = "green" | "yellow" | "red";
export type SetStatus = "logged" | "queued" | "analysing" | "done" | "abstained" | "failed";
export type SpecStatus = "golden" | "hand" | "draft";
export type View = "front" | "back" | "side" | "oblique";
export const VIEWS: View[] = ["side", "front", "back", "oblique"];

export interface ExerciseSummary {
  id: string;
  name: string;
  family: string;
  status: SpecStatus;
  equipment: string;
  implement: { kind: string; track: string; rule: string };
  start: "top" | "bottom";
  variants: { id: string; name: string }[];
  checks: { id: string; metric: string; views: View[] }[];
  sources: string[];
}

export interface Cue {
  check: string;
  status: Band;
  value: number | null;
  text: string;
  reps: number[];
}

export interface Rep {
  rep: number;
  partial: boolean;
  bottom_frame: number;
  top_frame: number;
  rom_cm: number | null;
  drift_cm: number | null;
  mcv_ms: number | null;
  peak_v_ms: number | null;
  mean_power_w: number | null;
  ecc_s: number | null;
  con_s: number | null;
  score: number | null;
  checks: Record<string, Band | null>;
  [angle: string]: unknown;
}

export interface Analysis {
  research: string;
  status: "ok" | "abstained";
  reason?: string;
  coverage: number;
  frames: number;
  fps: number;
  view?: View;
  exercise: ExerciseSummary;
  score?: number;
  cues?: Cue[];
  good?: string[];
  reps?: Rep[];
  variant?: { id: string; name: string; source: string };
  scale?: { px_per_cm: number | null; source: "plate" | "height" | null; detail: string };
  set?: {
    rep_count: number;
    partial_reps: number;
    best_mcv_ms: number | null;
    velocity_loss_pct: number | null;
    mean_power_w: number | null;
    mean_rom_cm: number | null;
  };
  limits?: string[];
}

export interface WorkoutSet {
  id: string;
  workout_id: string;
  exercise_id: string;
  position: number;
  load_kg: number | null;
  reps: number | null;
  rpe: number | null;
  rest_s: number | null;
  view: View | null;
  plate_px: number | null;
  status: SetStatus;
  analysis: Analysis | null;
  error: string | null;
}

export interface Workout {
  id: string;
  title: string;
  started_at: string;
  ended_at: string | null;
  notes: string;
  exported_at: string | null;
  sets: WorkoutSet[];
}

export interface Finish {
  workout: Workout;
  limitless: { written: boolean; why: string | null };
}

export interface Ref {
  id: string;
  url: string;
  exercise_id: string;
  title: string | null;
  status: "queued" | "fetching" | "done" | "failed";
  error: string | null;
  created_at: string;
  result: {
    video_id: string;
    status: "ok" | "abstained";
    reason: string | null;
    rep_count: number | null;
    variant: string | null;
    ghost: Record<"top" | "bottom", Record<string, number>> | null;
    cues: { words: string[]; line: string }[];
    captions: boolean;
  } | null;
}

export interface ExerciseHistory {
  sets: number;
  heaviest: { load_kg: number; reps: number; day: string; set_id: string } | null;
  fastest: { mcv_ms: number; load_kg: number; day: string; set_id: string } | null;
  fatigue: { day: string; set_id: string; pct: number }[];
  volume_kg: number;
}

export interface ActivityRow { start: string; duration_s: number; kind: string; source: string }
export interface Profile { height_cm: number | null; bodyweight_kg: number | null }

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const { server, token } = await getSettings();
  if (!server) throw new ApiError(0, "Add your Form server in Settings.");
  const headers: Record<string, string> = { ...(init.headers as Record<string, string>) };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (init.body && typeof init.body === "string") headers["Content-Type"] = "application/json";
  const res = await fetch(`${server}${path}`, { ...init, headers });
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, (body && (body.detail ?? body.error)) || `HTTP ${res.status}`);
  return body as T;
}

const post = <T>(path: string, body: unknown) => call<T>(path, { method: "POST", body: JSON.stringify(body) });

export const api = {
  health: () => call<{ ok: boolean; exercises: number }>("/health"),
  exercises: () => call<ExerciseSummary[]>("/exercises"),
  profile: () => call<Profile>("/profile"),
  setProfile: (p: Profile) => call<Profile>("/profile", { method: "PUT", body: JSON.stringify(p) }),
  workouts: (limit = 50) => call<Workout[]>(`/workouts?limit=${limit}`),
  workout: (id: string) => call<Workout>(`/workouts/${id}`),
  startWorkout: (title: string) => post<Workout>("/workouts", { title }),
  finish: (id: string) => post<Finish>(`/workouts/${id}/finish`, {}),
  addSet: (wid: string, s: Partial<WorkoutSet> & { exercise_id: string }) => post<WorkoutSet>(`/workouts/${wid}/sets`, s),
  set: (id: string) => call<WorkoutSet>(`/sets/${id}`),
  patchSet: (id: string, p: Partial<WorkoutSet>) =>
    call<WorkoutSet>(`/sets/${id}`, { method: "PATCH", body: JSON.stringify(p) }),
  history: () => call<Record<string, ExerciseHistory>>("/history"),
  refs: () => call<Ref[]>("/refs"),
  addRef: (url: string, exercise_id: string) => post<Ref>("/refs", { url, exercise_id }),
  activity: () => call<ActivityRow[]>("/limitless/activity"),

  async upload(sid: string, uri: string, name: string, mime: string): Promise<WorkoutSet> {
    const form = new FormData();
    if (Platform.OS === "web") {
      form.append("file", await (await fetch(uri)).blob(), name);
    } else {
      // React Native's FormData takes a file descriptor object in place of a Blob.
      form.append("file", { uri, name, type: mime } as unknown as Blob);
    }
    return call<WorkoutSet>(`/sets/${sid}/video`, { method: "POST", body: form });
  },
};

/** A media URL the player or the OS can open without headers (the server accepts ?token= for these two only). */
export async function mediaUrl(sid: string, kind: "overlay.mp4" | "report.pdf"): Promise<string> {
  const { server, token } = await getSettings();
  return `${server}/sets/${sid}/${kind}${token ? `?token=${encodeURIComponent(token)}` : ""}`;
}
