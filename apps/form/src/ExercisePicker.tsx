import { useState } from "react";
import { Modal, Pressable, ScrollView, TextInput, View } from "react-native";
import type { ExerciseSummary } from "./api";
import { c, space } from "./theme";
import { Row, s, SpecBadge, T } from "./ui";

export function ExercisePicker({ open, lib, onClose, onPick }: {
  open: boolean; lib: ExerciseSummary[] | null; onClose: () => void; onPick: (id: string) => void;
}) {
  const [q, setQ] = useState("");
  const shown = (lib ?? []).filter((e) => e.name.toLowerCase().includes(q.toLowerCase()));
  return (
    <Modal visible={open} animationType="slide" presentationStyle="pageSheet" onRequestClose={onClose}>
      <View style={[s.screen, { padding: space(4) }]}>
        <Row style={{ justifyContent: "space-between", marginBottom: space(3) }}>
          <T bold style={{ fontSize: 20 }}>Choose exercise</T>
          <Pressable onPress={onClose} hitSlop={12}><T style={{ color: c.blue }}>Done</T></Pressable>
        </Row>
        <TextInput
          value={q}
          onChangeText={setQ}
          placeholder="Search"
          placeholderTextColor={c.faint}
          style={{ backgroundColor: c.card, color: c.text, borderRadius: 10, padding: space(3), marginBottom: space(3) }}
        />
        <ScrollView>
          {shown.map((e) => (
            <Pressable key={e.id} onPress={() => onPick(e.id)} style={{ paddingVertical: space(3), borderBottomWidth: 1, borderBottomColor: c.line }}>
              <Row style={{ justifyContent: "space-between" }}>
                <T>{e.name}</T>
                <SpecBadge status={e.status} />
              </Row>
            </Pressable>
          ))}
        </ScrollView>
      </View>
    </Modal>
  );
}

export function NumberField({ label, value, onChange, placeholder }: {
  label: string; value: string; onChange: (v: string) => void; placeholder: string;
}) {
  return (
    <View style={{ flex: 1, gap: space(1) }}>
      <T muted small>{label}</T>
      <TextInput
        value={value}
        onChangeText={(t) => onChange(t.replace(/[^0-9.]/g, ""))}
        placeholder={placeholder}
        placeholderTextColor={c.faint}
        keyboardType="decimal-pad"
        style={{ backgroundColor: c.raised, color: c.text, borderRadius: 10, padding: space(3), fontSize: 18 }}
      />
    </View>
  );
}
