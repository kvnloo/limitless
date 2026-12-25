// One exercise: what Form tracks, which variants it tells apart, what it checks and from which angle.
import { router, Stack, useLocalSearchParams } from "expo-router";
import { View } from "react-native";
import { useLibrary } from "../../library";
import { c, space } from "../../theme";
import { Card, H1, Loading, Notice, Primary, Row, Screen, Section, SpecBadge, T } from "../../ui";

export default function Exercise() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const ex = useLibrary()?.find((e) => e.id === id);
  if (!ex) return <Loading error={null} />;
  return (
    <Screen edges={["bottom"]} footer={<Primary icon="videocam" label="Film a set" onPress={() => router.push({ pathname: "/record", params: { exercise: ex.id } })} />}>
      <Stack.Screen options={{ title: "" }} />
      <H1 sub={`${ex.family.replace(/_/g, " ")} · ${ex.equipment}`}>{ex.name}</H1>
      <Row style={{ marginBottom: space(4) }}><SpecBadge status={ex.status} /></Row>
      {ex.status === "draft" ? <Notice icon="construct-outline" color={c.yellow}>Generated from a template and not yet checked against a labelled video. Treat scores as rough.</Notice> : null}
      <View style={{ height: space(3) }} />
      <Section title="Tracks">
        <Card><T>The {ex.implement.track}: {ex.implement.rule}.</T></Card>
      </Section>
      {ex.variants.length ? (
        <Section title="Variants it tells apart">
          <Card>{ex.variants.map((v) => <T key={v.id} style={{ paddingVertical: 3 }}>{v.name}</T>)}</Card>
        </Section>
      ) : null}
      <Section title="Checks">
        <Card style={{ paddingVertical: space(1) }}>
          {ex.checks.map((k, i) => (
            <Row key={k.id} style={{ justifyContent: "space-between", paddingVertical: space(3), borderBottomWidth: i === ex.checks.length - 1 ? 0 : 1, borderBottomColor: c.line }}>
              <T style={{ flex: 1 }}>{k.id.replace(/_/g, " ")}</T>
              <T faint small>{k.views.join(", ")}</T>
            </Row>
          ))}
        </Card>
      </Section>
      {ex.sources.length ? (
        <Section title="Coaching sources">
          <Card>{ex.sources.map((src) => <T key={src} small muted style={{ paddingVertical: 2 }}>{src}</T>)}</Card>
        </Section>
      ) : null}
    </Screen>
  );
}
