// Shared building blocks. One primary action per screen: `Primary` is the only filled button style.
import Ionicons from "@expo/vector-icons/Ionicons";
import { useFocusEffect } from "expo-router";
import { ReactNode, useCallback, useEffect, useRef, useState } from "react";
import {
  ActivityIndicator, Pressable, RefreshControl, ScrollView, StyleProp, StyleSheet, Text, TextStyle, View, ViewStyle,
} from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";
import type { Band, SpecStatus } from "./api";
import { band, c, radius, space, specBadge } from "./theme";

export type IconName = keyof typeof Ionicons.glyphMap;

/** Load on focus, refresh on pull, and poll while `pollWhile(data)` is true (analysis or import in flight). */
export function useLoad<T>(load: () => Promise<T>, pollWhile?: (d: T) => boolean) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const loadRef = useRef(load);
  loadRef.current = load;
  const run = useCallback(async () => {
    try {
      setData(await loadRef.current());
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useFocusEffect(useCallback(() => { run(); }, [run]));
  const polling = data !== null && !!pollWhile?.(data);
  useEffect(() => {
    if (!polling) return;
    const t = setInterval(run, 2000);
    return () => clearInterval(t);
  }, [polling, run]);
  const refresh = useCallback(async () => {
    setRefreshing(true);
    await run();
    setRefreshing(false);
  }, [run]);
  return { data, error, refresh, refreshing, reload: run };
}

export function Screen({ children, refresh, refreshing, edges = [], footer }: {
  children: ReactNode; refresh?: () => void; refreshing?: boolean; edges?: ("top" | "bottom")[]; footer?: ReactNode;
}) {
  return (
    <SafeAreaView style={s.screen} edges={edges}>
      <ScrollView
        contentContainerStyle={s.scroll}
        refreshControl={refresh ? <RefreshControl refreshing={!!refreshing} onRefresh={refresh} tintColor={c.muted} /> : undefined}
      >
        {children}
      </ScrollView>
      {footer ? <View style={s.footer}>{footer}</View> : null}
    </SafeAreaView>
  );
}

export function H1({ children, sub }: { children: ReactNode; sub?: ReactNode }) {
  return (
    <View style={{ marginBottom: space(4) }}>
      <Text style={s.h1}>{children}</Text>
      {sub ? <Text style={s.muted}>{sub}</Text> : null}
    </View>
  );
}

export function Section({ title, right, children }: { title: string; right?: ReactNode; children: ReactNode }) {
  return (
    <View style={{ marginBottom: space(6) }}>
      <View style={s.sectionHead}>
        <Text style={s.section}>{title}</Text>
        {right}
      </View>
      {children}
    </View>
  );
}

export function Card({ children, onPress, style }: { children: ReactNode; onPress?: () => void; style?: StyleProp<ViewStyle> }) {
  if (!onPress) return <View style={[s.card, style]}>{children}</View>;
  return (
    <Pressable onPress={onPress} style={({ pressed }) => [s.card, style, pressed && { opacity: 0.7 }]}>
      {children}
    </Pressable>
  );
}

export function Row({ children, style }: { children: ReactNode; style?: StyleProp<ViewStyle> }) {
  return <View style={[{ flexDirection: "row", alignItems: "center", gap: space(2) }, style]}>{children}</View>;
}

export function T({ children, style, muted, faint, small, bold, numberOfLines, onPress }: {
  children: ReactNode; style?: StyleProp<TextStyle>; muted?: boolean; faint?: boolean; small?: boolean; bold?: boolean;
  numberOfLines?: number; onPress?: () => void;
}) {
  return (
    <Text
      onPress={onPress}
      numberOfLines={numberOfLines}
      style={[s.text, muted && s.muted, faint && { color: c.faint }, small && { fontSize: 13 }, bold && { fontWeight: "600" }, style]}
    >
      {children}
    </Text>
  );
}

export function Primary({ label, icon, onPress, busy, disabled }: {
  label: string; icon?: IconName; onPress: () => void; busy?: boolean; disabled?: boolean;
}) {
  const off = disabled || busy;
  return (
    <Pressable
      accessibilityRole="button"
      disabled={off}
      onPress={onPress}
      style={({ pressed }) => [s.primary, off && { opacity: 0.5 }, pressed && { opacity: 0.8 }]}
    >
      {busy ? <ActivityIndicator color={c.accentInk} /> : icon ? <Ionicons name={icon} size={20} color={c.accentInk} /> : null}
      <Text style={s.primaryText}>{label}</Text>
    </Pressable>
  );
}

export function Secondary({ label, icon, onPress, disabled, color = c.text }: {
  label: string; icon?: IconName; onPress: () => void; disabled?: boolean; color?: string;
}) {
  return (
    <Pressable
      accessibilityRole="button"
      disabled={disabled}
      onPress={onPress}
      style={({ pressed }) => [s.secondary, disabled && { opacity: 0.4 }, pressed && { opacity: 0.7 }]}
    >
      {icon ? <Ionicons name={icon} size={18} color={color} /> : null}
      <Text style={[s.secondaryText, { color }]}>{label}</Text>
    </Pressable>
  );
}

export function Chip({ label, on, onPress }: { label: string; on?: boolean; onPress?: () => void }) {
  return (
    <Pressable onPress={onPress} style={[s.chip, on && { backgroundColor: c.text, borderColor: c.text }]}>
      <Text style={[s.chipText, on && { color: c.bg }]}>{label}</Text>
    </Pressable>
  );
}

export function Badge({ label, color }: { label: string; color: string }) {
  return (
    <View style={[s.badge, { borderColor: color }]}>
      <Text style={[s.badgeText, { color }]}>{label}</Text>
    </View>
  );
}

export const SpecBadge = ({ status }: { status: SpecStatus }) => <Badge {...specBadge[status]} />;

export function Dot({ b }: { b: Band | null | undefined }) {
  return <View style={[s.dot, { backgroundColor: b ? band[b] : c.line }]} />;
}

export function Stat({ label, value, unit }: { label: string; value: string | null; unit?: string }) {
  return (
    <View style={s.stat}>
      <Text style={s.statValue}>
        {value ?? "—"}
        {value && unit ? <Text style={s.statUnit}> {unit}</Text> : null}
      </Text>
      <Text style={s.statLabel}>{label}</Text>
    </View>
  );
}

export function Notice({ icon = "information-circle-outline", children, color = c.muted }: {
  icon?: IconName; children: ReactNode; color?: string;
}) {
  return (
    <Row style={s.notice}>
      <Ionicons name={icon} size={18} color={color} />
      <Text style={[s.small, { color, flex: 1 }]}>{children}</Text>
    </Row>
  );
}

export function Empty({ icon, title, body }: { icon: IconName; title: string; body: string }) {
  return (
    <View style={{ alignItems: "center", padding: space(8), gap: space(2) }}>
      <Ionicons name={icon} size={32} color={c.faint} />
      <T bold>{title}</T>
      <T muted small style={{ textAlign: "center" }}>{body}</T>
    </View>
  );
}

export function Loading({ error }: { error: string | null }) {
  return (
    <View style={[s.screen, { alignItems: "center", justifyContent: "center", padding: space(6) }]}>
      {error ? <Notice icon="cloud-offline-outline" color={c.red}>{error}</Notice> : <ActivityIndicator color={c.muted} />}
    </View>
  );
}

export const Icon = Ionicons;

export const s = StyleSheet.create({
  screen: { flex: 1, backgroundColor: c.bg },
  scroll: { padding: space(4), paddingBottom: space(10) },
  footer: { padding: space(4), paddingTop: space(2), borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: c.line, backgroundColor: c.bg },
  h1: { color: c.text, fontSize: 30, fontWeight: "700", letterSpacing: -0.5 },
  sectionHead: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: space(2) },
  section: { color: c.muted, fontSize: 13, fontWeight: "600", textTransform: "uppercase", letterSpacing: 0.6 },
  text: { color: c.text, fontSize: 16 },
  muted: { color: c.muted, fontSize: 15 },
  small: { fontSize: 13 },
  card: { backgroundColor: c.card, borderRadius: radius, padding: space(4), marginBottom: space(2) },
  primary: {
    backgroundColor: c.accent, borderRadius: radius, minHeight: 54, flexDirection: "row", alignItems: "center",
    justifyContent: "center", gap: space(2),
  },
  primaryText: { color: c.accentInk, fontSize: 17, fontWeight: "700" },
  secondary: {
    borderRadius: radius, minHeight: 46, flexDirection: "row", alignItems: "center", justifyContent: "center",
    gap: space(2), borderWidth: 1, borderColor: c.line, paddingHorizontal: space(4),
  },
  secondaryText: { fontSize: 15, fontWeight: "600" },
  chip: { borderRadius: 999, borderWidth: 1, borderColor: c.line, paddingHorizontal: space(3), paddingVertical: space(1.5) },
  chipText: { color: c.text, fontSize: 14, fontWeight: "500" },
  badge: { borderWidth: 1, borderRadius: 6, paddingHorizontal: 6, paddingVertical: 1 },
  badgeText: { fontSize: 11, fontWeight: "700", textTransform: "uppercase", letterSpacing: 0.4 },
  dot: { width: 10, height: 10, borderRadius: 5 },
  stat: { flex: 1, minWidth: 90 },
  statValue: { color: c.text, fontSize: 22, fontWeight: "700", fontVariant: ["tabular-nums"] },
  statUnit: { color: c.muted, fontSize: 14, fontWeight: "500" },
  statLabel: { color: c.muted, fontSize: 12, marginTop: 2 },
  notice: { backgroundColor: c.raised, borderRadius: 10, padding: space(3), alignItems: "flex-start" },
});
