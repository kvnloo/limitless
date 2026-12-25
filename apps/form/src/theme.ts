// Dark-first palette. Green/yellow/red are the same bands the overlay draws, so a cue reads the same everywhere.
import type { Band, SpecStatus } from "./api";

export const c = {
  bg: "#0B0D10",
  card: "#15181D",
  raised: "#1D2127",
  line: "#2A2F37",
  text: "#F2F4F7",
  muted: "#8A94A3",
  faint: "#5B6472",
  accent: "#4ADE80",
  accentInk: "#06210F",
  blue: "#60A5FA",
  green: "#4ADE80",
  yellow: "#FACC15",
  red: "#F87171",
};

export const band: Record<Band, string> = { green: c.green, yellow: c.yellow, red: c.red };

export const specBadge: Record<SpecStatus, { label: string; color: string }> = {
  golden: { label: "Tested", color: c.green },
  hand: { label: "Checked", color: c.blue },
  draft: { label: "Draft", color: c.yellow },
};

export const space = (n: number) => n * 4;
export const radius = 14;
