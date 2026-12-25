// Share your own set: the overlay clip through the OS share sheet, or a text summary. Nothing is posted publicly
// from here; a YouTube upload is unlisted-draft only and needs Kevin's explicit yes, so it stays off in the app.
import * as Clipboard from "expo-clipboard";
import { Directory, File, Paths } from "expo-file-system";
import { Stack, useLocalSearchParams } from "expo-router";
import * as Sharing from "expo-sharing";
import { useState } from "react";
import { Platform, View } from "react-native";
import { api, mediaUrl, WorkoutSet } from "../../api";
import { num, setLine } from "../../format";
import { c, space } from "../../theme";
import { Card, Icon, Loading, Notice, Primary, Row, Screen, Secondary, Section, T, useLoad } from "../../ui";

export function summary(st: WorkoutSet): string {
  const a = st.analysis;
  if (!a || a.status !== "ok") return `${a?.exercise.name ?? st.exercise_id}: ${setLine(st)}`;
  const lines = [
    `${a.exercise.name} · ${setLine(st)} · ${a.set?.rep_count} reps`,
    `Form score ${a.score}/100`,
  ];
  const speed = num(a.set?.best_mcv_ms, 2);
  if (speed) lines.push(`Best rep ${speed} m/s, ${num(a.set?.velocity_loss_pct, 0)}% speed lost over the set`);
  for (const q of a.cues ?? []) lines.push(`• ${q.text}`);
  lines.push("Measured with Form (research, not medical advice).");
  return lines.join("\n");
}

export default function Share() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { data: st, error } = useLoad(() => api.set(id));
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  if (!st) return <Loading error={error} />;
  const hasClip = st.analysis?.status === "ok";
  const text = summary(st);

  const shareClip = async () => {
    setBusy(true);
    setNote(null);
    try {
      const url = await mediaUrl(st.id, "overlay.mp4");
      if (Platform.OS === "web") {
        globalThis.open?.(url, "_blank");
        return;
      }
      const dir = new Directory(Paths.cache, "form-share");
      dir.create({ idempotent: true, intermediates: true });
      const dest = new File(dir, `${st.exercise_id}-${st.id}.mp4`);
      if (dest.exists) dest.delete();
      const file = await File.downloadFileAsync(url, dest);
      await Sharing.shareAsync(file.uri, { mimeType: "video/mp4", dialogTitle: "Share set video", UTI: "public.mpeg-4" });
    } catch (e) {
      setNote((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen edges={["bottom"]} footer={<Primary icon="share-outline" label="Share video" busy={busy} disabled={!hasClip} onPress={shareClip} />}>
      <Stack.Screen options={{ title: "Share" }} />
      <Section title="Set video">
        <Card>
          <Row style={{ alignItems: "flex-start" }}>
            <Icon name="film-outline" size={22} color={c.text} />
            <View style={{ flex: 1 }}>
              <T bold>Overlay clip</T>
              <T muted small>Your set with the skeleton, bar path, ghost and the live panel. Sent through your phone's share sheet, to whoever you pick.</T>
            </View>
          </Row>
        </Card>
        {!hasClip ? <Notice>This set has no overlay to share.</Notice> : null}
      </Section>

      <Section title="Summary">
        <Card>
          <T small style={{ fontVariant: ["tabular-nums"], lineHeight: 20 }}>{text}</T>
        </Card>
        <Secondary icon="copy-outline" label="Copy summary" onPress={async () => { await Clipboard.setStringAsync(text); setNote("Copied."); }} />
      </Section>

      <Section title="YouTube">
        <Card>
          <Row style={{ alignItems: "flex-start" }}>
            <Icon name="logo-youtube" size={22} color={c.faint} />
            <View style={{ flex: 1 }}>
              <T bold style={{ color: c.muted }}>Upload as unlisted draft</T>
              <T faint small>Off. Uploads are never public, and each one needs Kevin's explicit yes first.</T>
            </View>
            <Icon name="lock-closed" size={16} color={c.faint} />
          </Row>
        </Card>
      </Section>
      {note ? <Notice icon="checkmark-circle-outline" color={note === "Copied." ? c.green : c.red}>{note}</Notice> : null}
    </Screen>
  );
}
