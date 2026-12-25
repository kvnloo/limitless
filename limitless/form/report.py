"""The PDF export of one analysed set: score, the cues with their numbers, the per-rep table and the speed chart.
Matplotlib only (no LaTeX, no network). Marked RESEARCH on every page.
"""
from __future__ import annotations

from pathlib import Path


def write(payload: dict, out: Path, title: str) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    reps = [r for r in payload.get("reps", []) if not r.get("partial")]
    with PdfPages(out) as pdf:
        fig = plt.figure(figsize=(8.27, 11.69))          # A4
        fig.text(0.07, 0.95, title, fontsize=18, weight="bold")
        fig.text(0.07, 0.925, payload.get("research", ""), fontsize=8, color="#b00")
        if payload.get("status") != "ok":
            fig.text(0.07, 0.88, f"Not analysed: {payload.get('reason', '')}", fontsize=12)
        else:
            s = payload["set"]
            fig.text(0.07, 0.88, f"Score {payload['score']} / 100", fontsize=30, weight="bold")
            meta = [f"Variant: {payload['variant']['name']}", f"Camera: {payload['view']}",
                    f"Reps: {s['rep_count']}" + (f" (+{s['partial_reps']} partial)" if s["partial_reps"] else ""),
                    f"Tracked: {payload['coverage']:.0%} of frames",
                    f"Scale: {payload['scale']['detail']}"]
            if s.get("best_mcv_ms") is not None:
                meta.append(f"Best rep speed: {s['best_mcv_ms']:.2f} m/s")
            if s.get("velocity_loss_pct") is not None:
                meta.append(f"Velocity loss: {s['velocity_loss_pct']:.0f}%")
            if s.get("mean_power_w") is not None:
                meta.append(f"Mean power: {s['mean_power_w']:.0f} W")
            for i, ln in enumerate(meta):
                fig.text(0.07, 0.84 - i * 0.022, ln, fontsize=10)
            y = 0.84 - len(meta) * 0.022 - 0.03
            fig.text(0.07, y, "Fix first", fontsize=13, weight="bold")
            for c in payload["cues"] or [{"text": "Nothing flagged on this set.", "status": "green"}]:
                y -= 0.03
                col = {"red": "#c62828", "yellow": "#b8860b"}.get(c["status"], "#2e7d32")
                fig.text(0.09, y, "• " + c["text"], fontsize=10, color=col, wrap=True)
            for g in payload.get("good", []):
                y -= 0.025
                fig.text(0.09, y, "✓ " + g, fontsize=9, color="#2e7d32")
            if reps:
                ax = fig.add_axes([0.1, 0.08, 0.8, 0.25])
                xs = [r["rep"] for r in reps]
                if reps[0].get("mcv_ms") is not None:
                    ax.bar(xs, [r["mcv_ms"] for r in reps], color="#4a90d9")
                    ax.set_ylabel("mean concentric speed (m/s)")
                else:
                    ax.bar(xs, [r["con_s"] for r in reps], color="#4a90d9")
                    ax.set_ylabel("concentric time (s)")
                ax.set_xlabel("rep")
                ax.set_xticks(xs)
        pdf.savefig(fig)
        plt.close(fig)
        if reps:
            cols = ["rep", "score", "con_s", "ecc_s", "rom_cm", "mcv_ms", "mean_power_w", "bottom.knee",
                    "bottom.hip", "bottom.trunk", "top.elbow", "bottom.elbow"]
            cols = [c for c in cols if any(r.get(c) is not None for r in reps)]
            fig = plt.figure(figsize=(11.69, 8.27))
            fig.text(0.05, 0.94, "Per rep", fontsize=16, weight="bold")
            fig.text(0.05, 0.91, payload.get("research", ""), fontsize=8, color="#b00")
            ax = fig.add_axes([0.05, 0.1, 0.9, 0.78])
            ax.axis("off")
            cells = [[("" if r.get(c) is None else f"{r[c]:.2f}" if isinstance(r[c], float) else str(r[c]))
                      for c in cols] for r in reps]
            t = ax.table(cellText=cells, colLabels=cols, loc="upper center")
            t.auto_set_font_size(False)
            t.set_fontsize(9)
            t.scale(1, 1.4)
            pdf.savefig(fig)
            plt.close(fig)
    return out
