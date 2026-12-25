// Settings: the Form server and token, and the scale. Height is what turns pixels into cm, m/s and watts.
import { useEffect, useState } from "react";
import { TextInput, View } from "react-native";
import { api, Profile } from "../api";
import { NumberField } from "../ExercisePicker";
import { getSettings, saveSettings } from "../settings";
import { c, space } from "../theme";
import { Card, Notice, Primary, Row, Screen, Section, T } from "../ui";

export default function SettingsScreen() {
  const [server, setServer] = useState("");
  const [token, setToken] = useState("");
  const [height, setHeight] = useState("");
  const [weight, setWeight] = useState("");
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    getSettings().then((s) => { setServer(s.server); setToken(s.token); });
    api.profile().then((p) => {
      setHeight(p.height_cm ? String(p.height_cm) : "");
      setWeight(p.bodyweight_kg ? String(p.bodyweight_kg) : "");
    }, () => undefined);
  }, []);

  const save = async () => {
    setBusy(true);
    try {
      await saveSettings({ server, token });
      const h = await api.health();
      const p: Profile = { height_cm: height ? Number(height) : null, bodyweight_kg: weight ? Number(weight) : null };
      await api.setProfile(p);
      setStatus({ ok: true, text: `Connected. ${h.exercises} exercises on the server.` });
    } catch (e) {
      setStatus({ ok: false, text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen edges={["bottom"]} footer={<Primary label="Save" icon="checkmark" busy={busy} onPress={save} />}>
      <Section title="Form server">
        <Card>
          <Field label="Address" value={server} onChange={setServer} placeholder="http://studio:8787" />
          <View style={{ height: space(3) }} />
          <Field label="Token" value={token} onChange={setToken} placeholder="optional" secure />
        </Card>
        <Notice icon="lock-closed-outline">The server runs on your own machine, reachable over your tailnet. Videos and numbers stay there.</Notice>
      </Section>
      <Section title="Scale">
        <Card>
          <Row>
            <NumberField label="Height (cm)" value={height} onChange={setHeight} placeholder="178" />
            <NumberField label="Bodyweight (kg)" value={weight} onChange={setWeight} placeholder="75" />
          </Row>
        </Card>
        <Notice>Height sets the cm scale; bodyweight adds the share of body that moves on squats and lunges to the power number.</Notice>
      </Section>
      {status ? <Notice icon={status.ok ? "checkmark-circle-outline" : "alert-circle-outline"} color={status.ok ? c.green : c.red}>{status.text}</Notice> : null}
    </Screen>
  );
}

function Field({ label, value, onChange, placeholder, secure }: {
  label: string; value: string; onChange: (v: string) => void; placeholder: string; secure?: boolean;
}) {
  return (
    <View style={{ gap: space(1) }}>
      <T muted small>{label}</T>
      <TextInput
        value={value}
        onChangeText={onChange}
        placeholder={placeholder}
        placeholderTextColor={c.faint}
        autoCapitalize="none"
        autoCorrect={false}
        secureTextEntry={secure}
        style={{ backgroundColor: c.raised, color: c.text, borderRadius: 10, padding: space(3), fontSize: 16 }}
      />
    </View>
  );
}
