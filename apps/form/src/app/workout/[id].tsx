// Workout log: every set grouped by exercise, a quick hand-logged set, and Finish, which writes the workout to
// Limitless as one strength-training activity row. One action: finish (or, once finished, nothing to do).
import { router, Stack, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { Pressable, View } from "react-native";
import { api, Workout, WorkoutSet } from "../../api";
import { ExercisePicker, NumberField } from "../../ExercisePicker";
import { byExercise, clock, day, duration, nameOf, pending, setLine, volume } from "../../format";
import { useLibrary } from "../../library";
import { band, c, space } from "../../theme";
import { Card, Icon, Loading, Notice, Primary, Row, Screen, Secondary, Section, Stat, T, useLoad } from "../../ui";

export default function WorkoutLog() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const lib = useLibrary();
  const { data: w, error, reload } = useLoad(() => api.workout(id), (x) => x.sets.some(pending));
  const [finishing, setFinishing] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  if (!w) return <Loading error={error} />;

  const finish = async () => {
    setFinishing(true);
    try {
      const r = await api.finish(w.id);
      setNote(r.limitless.written ? "Saved. It is in Limitless as a strength-training session." : `Saved. Limitless: ${r.limitless.why}.`);
      await reload();
    } catch (e) {
      setNote((e as Error).message);
    } finally {
      setFinishing(false);
    }
  };

  return (
    <Screen
      edges={["bottom"]}
      footer={w.ended_at ? undefined : <Primary icon="checkmark" label="Finish workout" busy={finishing} onPress={finish} />}
    >
      <Stack.Screen options={{ title: w.title }} />
      <T muted style={{ marginBottom: space(3) }}>
        {day(w.started_at)} · {clock(w.started_at)}{w.ended_at ? `–${clock(w.ended_at)}` : " · in progress"}
      </T>
      <Card>
        <Row>
          <Stat label="sets" value={String(w.sets.length)} />
          <Stat label="volume" value={Math.round(volume(w)).toLocaleString()} unit="kg" />
          <Stat label="time" value={duration(w) ?? "—"} />
        </Row>
      </Card>
      <LimitlessStatus w={w} />
      {note ? <Notice icon="checkmark-circle-outline" color={c.green}>{note}</Notice> : null}

      <View style={{ height: space(4) }} />
      {byExercise(w.sets).map(([ex, sets]) => (
        <Section key={ex} title={nameOf(lib, ex)}>
          <Card style={{ paddingVertical: space(1) }}>
            {sets.map((st, i) => <SetRow key={st.id} st={st} n={i + 1} last={i === sets.length - 1} />)}
          </Card>
        </Section>
      ))}

      {w.ended_at ? null : <QuickSet w={w} lib={lib} onAdded={reload} />}
    </Screen>
  );
}

function LimitlessStatus({ w }: { w: Workout }) {
  if (w.exported_at) return <Notice icon="sync-outline" color={c.green}>In Limitless as activity since {clock(w.exported_at)}.</Notice>;
  if (w.ended_at) return <Notice icon="sync-outline">Finished, not yet in Limitless.</Notice>;
  return <Notice icon="sync-outline">Goes to Limitless as one activity when you finish.</Notice>;
}

function SetRow({ st, n, last }: { st: WorkoutSet; n: number; last: boolean }) {
  const a = st.analysis;
  const right = a?.status === "ok"
    ? <Row><T bold>{a.score}</T>{a.cues?.[0] ? <View style={{ width: 8, height: 8, borderRadius: 4, backgroundColor: band[a.cues[0].status] }} /> : null}</Row>
    : <T faint small>{pending(st) ? "Analysing…" : a?.status === "abstained" ? "No score" : st.status === "failed" ? "Failed" : ""}</T>;
  return (
    <Pressable
      onPress={() => (st.status === "logged" ? null : router.push(`/set/${st.id}`))}
      style={{ paddingVertical: space(3), borderBottomWidth: last ? 0 : 1, borderBottomColor: c.line }}
    >
      <Row style={{ justifyContent: "space-between" }}>
        <Row style={{ flex: 1 }}>
          <T faint style={{ width: 22 }}>{n}</T>
          <T>{setLine(st)}</T>
          {st.status !== "logged" ? <Icon name="videocam" size={14} color={c.muted} /> : null}
        </Row>
        {right}
      </Row>
      {st.rest_s ? <T faint small style={{ marginLeft: 30 }}>rest {Math.round(st.rest_s / 60)} min</T> : null}
    </Pressable>
  );
}

function QuickSet({ w, lib, onAdded }: { w: Workout; lib: ReturnType<typeof useLibrary>; onAdded: () => void }) {
  const lastEx = [...w.sets].sort((a, b) => b.position - a.position)[0]?.exercise_id ?? "back_squat";
  const [ex, setEx] = useState(lastEx);
  const [picking, setPicking] = useState(false);
  const [load, setLoad] = useState("");
  const [reps, setReps] = useState("");
  const [rpe, setRpe] = useState("");
  const [busy, setBusy] = useState(false);
  const add = async () => {
    setBusy(true);
    try {
      await api.addSet(w.id, { exercise_id: ex, load_kg: load ? Number(load) : null, reps: reps ? Number(reps) : null, rpe: rpe ? Number(rpe) : null });
      setReps("");
      onAdded();
    } finally {
      setBusy(false);
    }
  };
  return (
    <Section title="Log a set">
      <Card>
        <Pressable onPress={() => setPicking(true)}>
          <Row style={{ justifyContent: "space-between", marginBottom: space(3) }}>
            <T bold>{nameOf(lib, ex)}</T>
            <Icon name="chevron-down" size={18} color={c.muted} />
          </Row>
        </Pressable>
        <Row style={{ marginBottom: space(3) }}>
          <NumberField label="kg" value={load} onChange={setLoad} placeholder="60" />
          <NumberField label="reps" value={reps} onChange={setReps} placeholder="5" />
          <NumberField label="RPE" value={rpe} onChange={setRpe} placeholder="8" />
        </Row>
        <Row style={{ gap: space(2) }}>
          <View style={{ flex: 1 }}><Secondary icon="add" label={busy ? "Adding…" : "Add set"} onPress={add} disabled={busy || !reps} /></View>
          <View style={{ flex: 1 }}><Secondary icon="videocam-outline" label="Film it" onPress={() => router.push({ pathname: "/record", params: { workout: w.id, exercise: ex } })} /></View>
        </Row>
      </Card>
      <ExercisePicker open={picking} lib={lib} onClose={() => setPicking(false)} onPick={(x) => { setEx(x); setPicking(false); }} />
    </Section>
  );
}
