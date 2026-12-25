// Exercise library: every spec file on the server, searchable, grouped by movement family.
import { router } from "expo-router";
import { useState } from "react";
import { Pressable, TextInput, View } from "react-native";
import type { ExerciseSummary, SpecStatus } from "../../api";
import { useLibrary } from "../../library";
import { c, space } from "../../theme";
import { Card, Chip, H1, Icon, Loading, Notice, Row, Screen, Section, SpecBadge, T } from "../../ui";

const FILTERS: (SpecStatus | "all")[] = ["all", "golden", "hand", "draft"];
const FILTER_LABEL = { all: "All", golden: "Tested", hand: "Checked", draft: "Draft" };

export default function Library() {
  const lib = useLibrary();
  const [q, setQ] = useState("");
  const [f, setF] = useState<SpecStatus | "all">("all");
  if (!lib) return <Loading error={null} />;
  const shown = lib.filter((e) => (f === "all" || e.status === f) && e.name.toLowerCase().includes(q.toLowerCase()));
  const families = new Map<string, ExerciseSummary[]>();
  for (const e of shown) families.set(e.family, [...(families.get(e.family) ?? []), e]);

  return (
    <Screen edges={["top"]}>
      <H1 sub={`${lib.length} exercises · ${lib.filter((e) => e.status !== "draft").length} checked by hand`}>Exercises</H1>
      <TextInput
        value={q}
        onChangeText={setQ}
        placeholder="Search exercises"
        placeholderTextColor={c.faint}
        style={{ backgroundColor: c.card, color: c.text, borderRadius: 10, padding: space(3), fontSize: 16, marginBottom: space(3) }}
      />
      <Row style={{ marginBottom: space(3), flexWrap: "wrap" }}>
        {FILTERS.map((x) => <Chip key={x} label={FILTER_LABEL[x]} on={f === x} onPress={() => setF(x)} />)}
      </Row>
      <Notice>Tested: matched against a hand-labelled video. Checked: hand-written rules. Draft: generated from a template; scores are rougher.</Notice>
      <View style={{ height: space(4) }} />
      {[...families.entries()].map(([fam, list]) => (
        <Section key={fam} title={fam.replace(/_/g, " ")}>
          <Card style={{ paddingVertical: space(1) }}>
            {list.map((e, i) => (
              <Pressable
                key={e.id}
                onPress={() => router.push(`/exercise/${e.id}`)}
                style={{ paddingVertical: space(3), borderBottomWidth: i === list.length - 1 ? 0 : 1, borderBottomColor: c.line }}
              >
                <Row style={{ justifyContent: "space-between" }}>
                  <View style={{ flex: 1 }}>
                    <T>{e.name}</T>
                    <T faint small>{e.equipment} · tracks {e.implement.track}</T>
                  </View>
                  <SpecBadge status={e.status} />
                  <Icon name="chevron-forward" size={16} color={c.faint} />
                </Row>
              </Pressable>
            ))}
          </Card>
        </Section>
      ))}
    </Screen>
  );
}
