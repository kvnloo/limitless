// History: personal records and fatigue per exercise, then every workout. Read-only: no primary action.
import { router } from "expo-router";
import { View } from "react-native";
import { api, ExerciseHistory } from "../../api";
import { day, duration, kg, nameOf, num, plural, volume } from "../../format";
import { useLibrary } from "../../library";
import { c, space } from "../../theme";
import { Card, Empty, H1, Icon, Loading, Row, Screen, Section, T, useLoad } from "../../ui";

export default function History() {
  const lib = useLibrary();
  const { data, error, refresh, refreshing } = useLoad(async () => {
    const [workouts, history] = await Promise.all([api.workouts(100), api.history()]);
    return { workouts, history };
  });
  if (!data) return <Loading error={error} />;
  const lifts = Object.entries(data.history).sort((a, b) => b[1].volume_kg - a[1].volume_kg);

  return (
    <Screen edges={["top"]} refresh={refresh} refreshing={refreshing}>
      <H1 sub={`${data.workouts.length} workouts`}>History</H1>
      <Section title="Records">
        {lifts.length === 0 ? <Card><Empty icon="trophy-outline" title="No records yet" body="Log a set with a load to start." /></Card> : null}
        {lifts.map(([ex, h]) => <LiftCard key={ex} name={nameOf(lib, ex)} h={h} />)}
      </Section>
      <Section title="Workouts">
        {data.workouts.map((w) => (
          <Card key={w.id} onPress={() => router.push(`/workout/${w.id}`)}>
            <Row style={{ justifyContent: "space-between" }}>
              <View style={{ flex: 1 }}>
                <T bold>{w.title}</T>
                <T muted small>{day(w.started_at)} · {w.sets.length} sets · {Math.round(volume(w)).toLocaleString()} kg{duration(w) ? ` · ${duration(w)}` : ""}</T>
              </View>
              {w.exported_at ? <Icon name="sync-circle" size={18} color={c.green} accessibilityLabel="In Limitless" /> : null}
              <Icon name="chevron-forward" size={16} color={c.faint} />
            </Row>
          </Card>
        ))}
      </Section>
    </Screen>
  );
}

function LiftCard({ name, h }: { name: string; h: ExerciseHistory }) {
  const loss = h.fatigue.at(-1);
  return (
    <Card>
      <Row style={{ justifyContent: "space-between", marginBottom: space(2) }}>
        <T bold>{name}</T>
        <T faint small>{plural(h.sets, "set")}</T>
      </Row>
      <Row style={{ alignItems: "flex-start" }}>
        <Pr label="heaviest" value={h.heaviest ? `${kg(h.heaviest.load_kg)} × ${h.heaviest.reps}` : null} sub={h.heaviest ? day(h.heaviest.day) : null} />
        <Pr label="fastest" value={h.fastest ? `${num(h.fastest.mcv_ms, 2)} m/s` : null} sub={h.fastest ? `at ${h.fastest.load_kg} kg` : null} />
        <Pr label="speed lost, last" value={loss ? `${num(loss.pct, 0)}%` : null} sub={loss ? day(loss.day) : null} />
      </Row>
      {h.fatigue.length > 1 ? <Spark points={h.fatigue.map((f) => f.pct)} /> : null}
    </Card>
  );
}

function Pr({ label, value, sub }: { label: string; value: string | null; sub: string | null }) {
  return (
    <View style={{ flex: 1 }}>
      <T bold style={{ fontVariant: ["tabular-nums"] }}>{value ?? "—"}</T>
      <T faint small>{label}</T>
      {sub ? <T faint small>{sub}</T> : null}
    </View>
  );
}

function Spark({ points }: { points: number[] }) {
  const max = Math.max(...points, 1);
  return (
    <Row style={{ alignItems: "flex-end", height: 28, marginTop: space(2), gap: 3 }}>
      {points.map((p, i) => <View key={i} style={{ flex: 1, height: Math.max(3, (p / max) * 28), backgroundColor: c.yellow, borderRadius: 2, opacity: 0.8 }} />)}
    </Row>
  );
}
