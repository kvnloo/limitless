// Record a set: pick the exercise and the camera angle, then film or import. One action: record.
// The video goes straight to the Form server; the server measures every rep and the app opens the analysis.
import { CameraView, useCameraPermissions, useMicrophonePermissions } from "expo-camera";
import * as ImagePicker from "expo-image-picker";
import { router, Stack, useLocalSearchParams } from "expo-router";
import { useMemo, useRef, useState } from "react";
import { Platform, Pressable, ScrollView, View } from "react-native";
import { api, VIEWS, View as CamView } from "../api";
import { ExercisePicker, NumberField } from "../ExercisePicker";
import { isToday } from "../format";
import { useLibrary } from "../library";
import { c, radius, space } from "../theme";
import { Chip, Icon, Notice, Row, s, Secondary, SpecBadge, T } from "../ui";

const VIEW_HINT: Record<CamView, string> = {
  side: "Side-on, hip height, 3–4 m away. Best for depth, bar path and speed.",
  front: "Facing you. Best for knee tracking and left–right balance.",
  back: "From behind. Best for symmetry on presses and pulls.",
  oblique: "Three-quarter. Works, but angles are foreshortened.",
};

export default function Record() {
  const params = useLocalSearchParams<{ workout?: string; exercise?: string }>();
  const lib = useLibrary();
  const [exerciseId, setExerciseId] = useState(params.exercise ?? "back_squat");
  const ex = lib?.find((e) => e.id === exerciseId);
  const [view, setView] = useState<CamView>("side");
  const [load, setLoad] = useState("");
  const [rpe, setRpe] = useState("");
  const [picking, setPicking] = useState(false);
  const [recording, setRecording] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const cam = useRef<CameraView>(null);
  const [camPerm, askCam] = useCameraPermissions();
  const [micPerm, askMic] = useMicrophonePermissions();

  const views = useMemo(() => {
    const ok = new Set(ex?.checks.flatMap((k) => k.views) ?? VIEWS);
    return VIEWS.filter((v) => ok.has(v));
  }, [ex]);

  const send = async (uri: string, name: string, mime: string) => {
    setBusy("Uploading…");
    setError(null);
    try {
      const set = await api.addSet(await workoutFor(params.workout), {
        exercise_id: exerciseId,
        view,
        load_kg: load ? Number(load) : null,
        rpe: rpe ? Number(rpe) : null,
      });
      await api.upload(set.id, uri, name, mime);
      router.replace(`/set/${set.id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(null);
    }
  };

  const importVideo = async () => {
    const r = await ImagePicker.launchImageLibraryAsync({ mediaTypes: "videos", quality: 1 });
    const a = r.assets?.[0];
    if (!r.canceled && a) await send(a.uri, a.fileName ?? "set.mp4", a.mimeType ?? "video/mp4");
  };

  const toggleRecord = async () => {
    if (!camPerm?.granted && !(await askCam()).granted) return;
    if (!micPerm?.granted) await askMic();
    if (recording) {
      cam.current?.stopRecording();
      return;
    }
    setRecording(true);
    try {
      const v = await cam.current?.recordAsync({ maxDuration: 120 });
      if (v?.uri) await send(v.uri, "set.mov", "video/quicktime");
    } finally {
      setRecording(false);
    }
  };

  const camUsable = Platform.OS !== "web" && camPerm?.granted;

  return (
    <View style={s.screen}>
      <Stack.Screen
        options={{
          headerLeft: () => (
            <Pressable accessibilityLabel="Close" hitSlop={12} onPress={() => (router.canGoBack() ? router.back() : router.replace("/"))}>
              <Icon name="close" size={26} color={c.text} />
            </Pressable>
          ),
        }}
      />
      <ScrollView contentContainerStyle={{ padding: space(4), gap: space(4) }}>
        <Pressable onPress={() => setPicking(true)} style={[s.card, { marginBottom: 0 }]}>
          <T muted small>Exercise</T>
          <Row style={{ justifyContent: "space-between", marginTop: 2 }}>
            <Row>
              <T bold style={{ fontSize: 20 }}>{ex?.name ?? exerciseId}</T>
              {ex ? <SpecBadge status={ex.status} /> : null}
            </Row>
            <Icon name="chevron-down" size={20} color={c.muted} />
          </Row>
          {ex ? <T muted small style={{ marginTop: space(1) }}>Tracks the {ex.implement.track}: {ex.implement.rule}.</T> : null}
        </Pressable>

        <View style={{ aspectRatio: 1, borderRadius: radius, overflow: "hidden", backgroundColor: "#000" }}>
          {camUsable ? (
            <CameraView ref={cam} style={{ flex: 1 }} mode="video" facing="back" />
          ) : (
            <View style={{ flex: 1, alignItems: "center", justifyContent: "center", gap: space(2), padding: space(6) }}>
              <Icon name="videocam-outline" size={36} color={c.faint} />
              <T muted style={{ textAlign: "center" }}>
                {Platform.OS === "web" ? "Filming needs the phone app. Import a video instead." : "Allow the camera to film your set."}
              </T>
            </View>
          )}
          <Guide />
          {recording ? <View style={{ position: "absolute", top: 12, left: 12 }}><Row><View style={[s.dot, { backgroundColor: c.red }]} /><T bold>REC</T></Row></View> : null}
        </View>

        <View style={{ gap: space(2) }}>
          <T muted small>Camera angle</T>
          <Row style={{ flexWrap: "wrap" }}>
            {views.map((v) => <Chip key={v} label={v[0].toUpperCase() + v.slice(1)} on={v === view} onPress={() => setView(v)} />)}
          </Row>
          <T faint small>{VIEW_HINT[view]}</T>
        </View>

        <Row>
          <NumberField label="Load (kg)" value={load} onChange={setLoad} placeholder={ex?.implement.kind === "bodyweight" ? "Bodyweight" : "60"} />
          <NumberField label="RPE" value={rpe} onChange={setRpe} placeholder="8" />
        </Row>
        <Notice icon="resize-outline">
          For cm, m/s and watts, Form needs a scale: set your height in Settings. Without one it shows angles and reps only.
        </Notice>
        {error ? <Notice icon="alert-circle-outline" color={c.red}>{error}</Notice> : null}
      </ScrollView>

      <View style={s.footer}>
        <Row style={{ gap: space(3) }}>
          <View style={{ flex: 1 }}>
            <Secondary icon="images-outline" label="Import" onPress={importVideo} disabled={!!busy || recording} />
          </View>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={recording ? "Stop recording" : "Record"}
            onPress={toggleRecord}
            disabled={!!busy || Platform.OS === "web"}
            style={{ width: 74, height: 74, borderRadius: 37, borderWidth: 4, borderColor: c.text, alignItems: "center", justifyContent: "center", opacity: Platform.OS === "web" ? 0.35 : 1 }}
          >
            <View style={{ width: recording ? 28 : 58, height: recording ? 28 : 58, borderRadius: recording ? 6 : 29, backgroundColor: c.red }} />
          </Pressable>
          <View style={{ flex: 1, alignItems: "center" }}>
            <T muted small>{busy ?? (recording ? "Tap to stop" : "Max 2 min")}</T>
          </View>
        </Row>
      </View>

      <ExercisePicker open={picking} lib={lib} onClose={() => setPicking(false)} onPick={(id) => { setExerciseId(id); setPicking(false); }} />
    </View>
  );
}

/** The workout a filmed set joins: the one passed in, else today's open workout, else a new one. */
async function workoutFor(id: string | undefined): Promise<string> {
  if (id) return id;
  const open = (await api.workouts(10)).find((w) => !w.ended_at && isToday(w.started_at));
  return (open ?? (await api.startWorkout(new Date().toLocaleDateString(undefined, { weekday: "long" })))).id;
}

function Guide() {
  // A head-to-feet frame so the whole body stays in shot; coverage below threshold makes the server abstain.
  return (
    <View pointerEvents="none" style={{ position: "absolute", top: "8%", bottom: "6%", left: "28%", right: "28%", borderWidth: 2, borderColor: "rgba(255,255,255,0.35)", borderStyle: "dashed", borderRadius: 18, alignItems: "center", justifyContent: "flex-end", paddingBottom: 8 }}>
      <T small style={{ color: "rgba(255,255,255,0.7)" }}>Head to feet in frame</T>
    </View>
  );
}
