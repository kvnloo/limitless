// Coach videos: paste a YouTube link. The server fetches it privately, pulls the coach's words from the captions
// and, when the body is tracked well enough, a reference ghost. Nothing is ever re-uploaded.
import * as Clipboard from "expo-clipboard";
import { useState } from "react";
import { Linking, TextInput, View } from "react-native";
import { api, Ref } from "../../api";
import { day, nameOf } from "../../format";
import { ExercisePicker } from "../../ExercisePicker";
import { useLibrary } from "../../library";
import { c, space } from "../../theme";
import { Badge, Card, Empty, H1, Icon, Loading, Notice, Primary, Row, Screen, Secondary, Section, T, useLoad } from "../../ui";

const YT = /^(https?:\/\/)?(www\.|m\.)?(youtube\.com\/(watch\?v=|shorts\/)|youtu\.be\/)[\w-]{11}/;

export default function Videos() {
  const lib = useLibrary();
  const { data, error, refresh, refreshing, reload } = useLoad(api.refs, (rs) => rs.some((r) => r.status === "queued" || r.status === "fetching"));
  const [url, setUrl] = useState("");
  const [ex, setEx] = useState("back_squat");
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  if (!data) return <Loading error={error} />;

  const add = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.addRef(url.trim(), ex);
      setUrl("");
      await reload();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen
      edges={["top"]}
      refresh={refresh}
      refreshing={refreshing}
      footer={<Primary icon="download-outline" label="Import coach video" busy={busy} disabled={!YT.test(url.trim())} onPress={add} />}
    >
      <H1 sub="Learn the cues, compare your shape">Coach videos</H1>
      <Card>
        <T muted small style={{ marginBottom: space(1) }}>YouTube link</T>
        <Row>
          <TextInput
            value={url}
            onChangeText={setUrl}
            placeholder="https://youtube.com/watch?v=…"
            placeholderTextColor={c.faint}
            autoCapitalize="none"
            autoCorrect={false}
            style={{ flex: 1, backgroundColor: c.raised, color: c.text, borderRadius: 10, padding: space(3), fontSize: 15 }}
          />
          <Secondary icon="clipboard-outline" label="Paste" onPress={async () => setUrl(await Clipboard.getStringAsync())} />
        </Row>
        <Row style={{ justifyContent: "space-between", marginTop: space(3) }} >
          <T muted small>For</T>
          <T style={{ color: c.blue }} onPress={() => setPicking(true)}>{nameOf(lib, ex)}  ▾</T>
        </Row>
        {url && !YT.test(url.trim()) ? <T small style={{ color: c.yellow, marginTop: space(2) }}>That is not a YouTube video link.</T> : null}
        {err ? <T small style={{ color: c.red, marginTop: space(2) }}>{err}</T> : null}
      </Card>
      <Notice icon="lock-closed-outline">Kept private on your server as a reference. Form never re-uploads or posts it.</Notice>

      <View style={{ height: space(5) }} />
      <Section title="Imported">
        {data.length === 0 ? <Card><Empty icon="logo-youtube" title="No coach videos yet" body="Paste a technique video. Form keeps the coaching lines and builds a reference shape when it can." /></Card> : null}
        {data.map((r) => <RefCard key={r.id} r={r} name={nameOf(lib, r.exercise_id)} />)}
      </Section>
      <ExercisePicker open={picking} lib={lib} onClose={() => setPicking(false)} onPick={(x) => { setEx(x); setPicking(false); }} />
    </Screen>
  );
}

function RefCard({ r, name }: { r: Ref; name: string }) {
  const res = r.result;
  const status = r.status === "done"
    ? res?.status === "ok" ? <Badge label="Reference ready" color={c.green} /> : <Badge label="Cues only" color={c.yellow} />
    : r.status === "failed" ? <Badge label="Failed" color={c.red} /> : <Badge label="Importing" color={c.blue} />;
  return (
    <Card>
      <Row style={{ alignItems: "flex-start", justifyContent: "space-between" }}>
        <View style={{ flex: 1 }}>
          <T bold numberOfLines={2}>{r.title ?? r.url}</T>
          <T faint small>{name} · {day(r.created_at)}</T>
        </View>
        <Icon name="open-outline" size={18} color={c.muted} onPress={() => Linking.openURL(r.url)} accessibilityLabel="Open on YouTube" />
      </Row>
      <Row style={{ marginTop: space(2) }}>{status}{res?.rep_count ? <T faint small>{res.rep_count} reps · {res.variant}</T> : null}</Row>
      {res?.status === "abstained" && res.reason ? <T faint small style={{ marginTop: space(1) }}>No reference shape: {res.reason}.</T> : null}
      {r.error ? <T small style={{ color: c.red, marginTop: space(1) }}>{r.error}</T> : null}
      {res?.cues.length ? (
        <View style={{ marginTop: space(3), gap: space(1.5) }}>
          <T muted small>What the coach says</T>
          {res.cues.slice(0, 4).map((q, i) => (
            <Row key={i} style={{ alignItems: "flex-start" }}>
              <T faint>“</T>
              <T small style={{ flex: 1 }}>{q.line}</T>
            </Row>
          ))}
        </View>
      ) : null}
    </Card>
  );
}
