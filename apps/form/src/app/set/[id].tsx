// Analysis: the overlay video first, then the score, then at most three cues, then the per-rep report.
// Every number on this screen comes from the server; a metric without a scale shows "—".
import { router, Stack, useLocalSearchParams } from "expo-router";
import { useVideoPlayer, VideoView } from "expo-video";
import { useEffect, useState } from "react";
import { Linking, View } from "react-native";
import { Analysis, api, mediaUrl, Rep, WorkoutSet } from "../../api";
import { num, pending, setLine } from "../../format";
import { band, c, radius, space } from "../../theme";
import { Card, Dot, Empty, Icon, Loading, Notice, Primary, Row, Screen, Secondary, Section, SpecBadge, Stat, T, useLoad } from "../../ui";

export default function SetAnalysis() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { data: set, error } = useLoad(() => api.set(id), pending);
  if (!set) return <Loading error={error} />;
  const a = set.analysis;
  const title = a?.exercise.name ?? set.exercise_id;

  return (
    <Screen
      edges={["bottom"]}
      footer={<Primary icon="videocam" label="Record next set" onPress={() => router.push({ pathname: "/record", params: { workout: set.workout_id, exercise: set.exercise_id } })} />}
    >
      <Stack.Screen options={{ title }} />
      {pending(set) ? <Working set={set} /> : null}
      {set.status === "failed" ? <Notice icon="alert-circle-outline" color={c.red}>Analysis failed: {set.error}</Notice> : null}
      {a?.status === "ok" ? <Overlay sid={set.id} /> : null}
      {a ? <Result set={set} a={a} /> : null}
      {set.status === "logged" ? <Card><Empty icon="videocam-off-outline" title="No video for this set" body="Logged by hand. Film the next one to get a score and cues." /></Card> : null}
    </Screen>
  );
}

function Working({ set }: { set: WorkoutSet }) {
  return (
    <Card style={{ alignItems: "center", paddingVertical: space(8) }}>
      <Icon name="body-outline" size={36} color={c.muted} />
      <T bold style={{ marginTop: space(2) }}>{set.status === "queued" ? "Waiting for the server" : "Measuring every rep"}</T>
      <T muted small style={{ textAlign: "center", marginTop: space(1) }}>
        Pose tracking, rep detection, scale, speed and the overlay render. About a second per second of video.
      </T>
    </Card>
  );
}

function Overlay({ sid }: { sid: string }) {
  const [uri, setUri] = useState<string | null>(null);
  useEffect(() => { mediaUrl(sid, "overlay.mp4").then(setUri); }, [sid]);
  const player = useVideoPlayer(uri, (p) => { p.loop = true; p.muted = true; });
  return (
    <View style={{ aspectRatio: 16 / 10, borderRadius: radius, overflow: "hidden", backgroundColor: "#000", marginBottom: space(4) }}>
      {uri ? <VideoView player={player} style={{ flex: 1 }} contentFit="contain" nativeControls allowsPictureInPicture={false} /> : null}
    </View>
  );
}

function Result({ set, a }: { set: WorkoutSet; a: Analysis }) {
  if (a.status === "abstained") {
    return (
      <Card>
        <Empty icon="eye-off-outline" title="Form could not score this set" body={a.reason ?? "Not enough of the body was tracked."} />
        <Notice>Film side-on with your whole body in frame and good light, then try again. No score is better than a wrong one.</Notice>
      </Card>
    );
  }
  const st = a.set!;
  const reps = (a.reps ?? []).filter((r) => !r.partial);
  return (
    <>
      <Row style={{ alignItems: "flex-end", marginBottom: space(4) }}>
        <T style={{ fontSize: 64, fontWeight: "800", lineHeight: 68, color: c.text }}>{a.score}</T>
        <View style={{ paddingBottom: 10, gap: 4, flex: 1 }}>
          <T muted small>/ 100 · {st.rep_count} reps · {setLine(set)}</T>
          <Row>
            <SpecBadge status={a.exercise.status} />
            {a.variant ? <T faint small>{a.variant.name}</T> : null}
            <T faint small>· {a.view} view</T>
          </Row>
        </View>
      </Row>

      <Section title="Fix first">
        {(a.cues ?? []).length === 0 ? <Card><T>Nothing to fix on this set.</T></Card> : null}
        {(a.cues ?? []).slice(0, 3).map((cue, i) => (
          <Card key={cue.check} style={{ borderLeftWidth: 4, borderLeftColor: band[cue.status] }}>
            <T bold style={{ marginBottom: 2 }}>{i + 1}. {cue.text}</T>
            <T faint small>{cue.reps.length ? `Reps ${cue.reps.join(", ")}` : "Whole set"}</T>
          </Card>
        ))}
        {(a.good ?? []).slice(0, 3).map((g) => (
          <Row key={g} style={{ paddingVertical: 4 }}>
            <Icon name="checkmark-circle" size={16} color={c.green} />
            <T small muted style={{ flex: 1 }}>{g}</T>
          </Row>
        ))}
      </Section>

      <Section title="Set">
        <Card>
          <Row style={{ flexWrap: "wrap", rowGap: space(4) }}>
            <Stat label="best speed" value={num(st.best_mcv_ms, 2)} unit="m/s" />
            <Stat label="speed lost" value={num(st.velocity_loss_pct, 0)} unit="%" />
            <Stat label="mean power" value={num(st.mean_power_w, 0)} unit="W" />
            <Stat label="range" value={num(st.mean_rom_cm, 0)} unit="cm" />
          </Row>
        </Card>
        <T faint small>Scale: {a.scale?.detail ?? "none"}</T>
      </Section>

      <Section title="Every rep">
        <Card style={{ paddingVertical: space(2) }}>
          <RepRow head />
          {reps.map((r) => <RepRow key={r.rep} r={r} checks={a.cues?.map((x) => x.check) ?? []} />)}
        </Card>
      </Section>

      <Row style={{ gap: space(2), marginBottom: space(4) }}>
        <View style={{ flex: 1 }}><Secondary icon="share-outline" label="Share" onPress={() => router.push(`/share/${set.id}`)} /></View>
        <View style={{ flex: 1 }}><Secondary icon="document-text-outline" label="PDF report" onPress={async () => Linking.openURL(await mediaUrl(set.id, "report.pdf"))} /></View>
      </Row>

      <Notice icon="flask-outline">
        {a.research}.{(a.limits ?? []).length ? ` ${a.limits!.map((l) => l[0].toUpperCase() + l.slice(1)).join(". ")}.` : ""}
      </Notice>
    </>
  );
}

const COLS = ["Rep", "Speed", "Range", "Power", "Down", "Score"];

function RepRow({ r, head, checks = [] }: { r?: Rep; head?: boolean; checks?: string[] }) {
  const cells = head || !r ? COLS : [
    String(r.rep),
    num(r.mcv_ms, 2) ?? "—",
    num(r.rom_cm, 0) ?? "—",
    num(r.mean_power_w, 0) ?? "—",
    r.ecc_s != null ? `${num(r.ecc_s, 1)}s` : "—",
    r.score != null ? String(r.score) : "—",
  ];
  const marks = r ? checks.map((k) => r.checks[k]) : [];
  const worst = marks.includes("red") ? "red" : marks.includes("yellow") ? "yellow" : "green";
  return (
    <Row style={{ paddingVertical: space(2), borderBottomWidth: head ? 1 : 0, borderBottomColor: c.line }}>
      {cells.map((x, i) => (
        <T key={i} small={head} muted={head} style={{ flex: i === 0 ? 0.6 : 1, textAlign: i === 0 ? "left" : "right", fontVariant: ["tabular-nums"] }}>{x}</T>
      ))}
      <View style={{ width: 22, alignItems: "flex-end" }}>{head ? null : <Dot b={worst} />}</View>
    </Row>
  );
}
