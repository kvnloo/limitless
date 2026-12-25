import { Tabs, TabsScreenOptions } from "expo-router/tabs";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { Icon, IconName } from "../../ui";
import { c } from "../../theme";

const tab = (title: string, icon: IconName): TabsScreenOptions => ({
  title,
  tabBarIcon: ({ color, size }) => <Icon name={icon} size={size} color={String(color)} />,
});

export default function TabsLayout() {
  // With no bottom inset (web, Android with buttons) the default bar is too short and clips the label descenders.
  const inset = useSafeAreaInsets().bottom;
  return (
    <Tabs
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: c.text,
        tabBarInactiveTintColor: c.faint,
        tabBarStyle: { backgroundColor: c.bg, borderTopColor: c.line, ...(inset ? null : { height: 60, paddingBottom: 8 }) },
        sceneStyle: { backgroundColor: c.bg },
      }}
    >
      <Tabs.Screen name="index" options={tab("Today", "today-outline")} />
      <Tabs.Screen name="history" options={tab("History", "stats-chart-outline")} />
      <Tabs.Screen name="library" options={tab("Exercises", "barbell-outline")} />
      <Tabs.Screen name="videos" options={tab("Coach videos", "logo-youtube")} />
    </Tabs>
  );
}
