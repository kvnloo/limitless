// Today: the open workout and its latest analysed set. One action: record the next set (or start a workout).
import { router } from "expo-router";
import { useState } from "react";
import { Pressable, View } from "react-native";
import { api, Workout } from "../../api";
import { byExercise, clock, day, isToday, nameOf, pending, setLine, volume } from "../../format";
import { useLibrary } from "../../library";
import { c, band, space } from "../../theme";
import { Card, Dot, Empty, H1, Icon, Loading, Notice, Primary, Row, Screen, Section, Stat, T, useLoad } from "../../ui";

const WEEK_MS = 7 * 24 * 3600 * 1000;

export default function Today() {
  const lib = useLibrary();
  const { data, error, refresh, refreshing } = useLoad(
    () => api.workouts(30),
    (ws) => ws.some((w) => w.sets.some(pending)),
  );
  const [starting, setStarting] = useState(false);
  if (!data) return <Loading error={error} />;

  const open = data.find((w) => !w.ended_at && isToday(w.started_at)) ?? null;
  const week = data.filter((w) => Date.now() - Date.parse(w.started_at) < WEEK_MS);
  const latest = open?.sets.filter((s) => s.analysis || pending(s)).sort((a, b) => b.position - a.position)[0];

  const start = async () => {
    setStarting(true);
    try {
      const w = await api.startWorkout(new Date().toLocaleDateString(undefined, { weekday: "long" }));
      router.push({ pathname: "/record", params: { workout: w.id } });
    } finally {
      setStarting(false);
    }
  };

  return (
    <Screen
      edges={["top"]}
      refresh={refresh}
      refreshing={refreshing}
      footer={open
        ? <Primary icon="videocam" label="Record next set" onPress={() => router.push({ pathname: "/record", params: { workout: open.id } })} />
        : <Primary icon="add" label="Start workout" busy={starting} onPress={start} />}
    >
      <Row style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
        <H1 sub={day(new Date().toISOString())}>Today</H1>
        <Pressable accessibilityLabel="Settings" onPress={() => router.push("/settings")} hitSlop={12} style={{ paddingTop: 8 }}>
          <Icon name="settings-outline" size={24} color={c.muted} />
        </Pressable>
      </Row>

      {open ? <OpenWorkout w={open} lib={lib} /> : (
        <Card><Empty icon="barbell-outline" title="No workout yet today" body="Start one, then film each set from the side. Form measures every rep." /></Card>
      )}

      {latest ? (
        <Section title="Last analysed set">
          <Card onPress={() => router.push(`/set/${latest.id}`)}>
            <Row style={{ justifyContent: "space-between" }}>
              <View style={{ flex: 1 }}>
                <T bold>{nameOf(lib, latest.exercise_id)}</T>
                <T muted small>{setLine(latest)}</T>
              </View>
              {latest.analysis?.status === "ok"
                ? <T style={{ fontSize: 34, fontWeight: "800", color: c.text }}>{latest.analysis.score}</T>
                : <T muted small>{pending(latest) ? "Analysing…" : "No score"}</T>}
            </Row>
            {latest.analysis?.cues?.[0] ? (
              <Row style={{ marginTop: space(3), alignItems: "flex-start" }}>
                <View style={{ marginTop: 6 }}><Dot b={latest.analysis.cues[0].status} /></View>
                <T small style={{ flex: 1, color: band[latest.analysis.cues[0].status] }}>{latest.analysis.cues[0].text}</T>
              </Row>
            ) : null}
          </Card>
        </Section>
      ) : null}

      <Section title="Last 7 days">
        <Card>
          <Row>
            <Stat label="workouts" value={String(week.length)} />
            <Stat label="sets" value={String(week.reduce((t, w) => t + w.sets.length, 0))} />
            <Stat label="volume" value={Math.round(week.reduce((t, w) => t + volume(w), 0)).toLocaleString()} unit="kg" />
          </Row>
        </Card>
        <Notice icon="sync-outline">
          {week.filter((w) => w.exported_at).length} of {week.filter((w) => w.ended_at).length} finished workouts are in Limitless as activity.
        </Notice>
      </Section>
    </Screen>
  );
}

function OpenWorkout({ w, lib }: { w: Workout; lib: ReturnType<typeof useLibrary> }) {
  const groups = byExercise(w.sets);
  return (
    <Section title={`In progress · since ${clock(w.started_at)}`}>
      <Card onPress={() => router.push(`/workout/${w.id}`)}>
        <Row style={{ justifyContent: "space-between", marginBottom: groups.length ? space(3) : 0 }}>
          <T bold style={{ fontSize: 18 }}>{w.title}</T>
          <Row><T muted small>Log</T><Icon name="chevron-forward" size={16} color={c.muted} /></Row>
        </Row>
        {groups.map(([ex, sets]) => (
          <Row key={ex} style={{ justifyContent: "space-between", paddingVertical: space(1.5) }}>
            <T>{nameOf(lib, ex)}</T>
            <T muted small>{sets.length} {sets.length === 1 ? "set" : "sets"} · {setLine(sets[sets.length - 1])}</T>
          </Row>
        ))}
        {groups.length === 0 ? <T muted small>No sets yet.</T> : null}
      </Card>
    </Section>
  );
}
