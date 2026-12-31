"""Detection figure and table of runs of 31 December 2026, from the analyzer's *_profile.csv and *_report.json.

usage: python make_rtw_figure.py [output folder]
needs: numpy, scipy, matplotlib. The statistics are those of ../2026-12-22/make_rtw_figure.py, imported from there.
"""
import csv
import importlib.util
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
spec = importlib.util.spec_from_file_location("day1", HERE.parent / "2026-12-22" / "make_rtw_figure.py")
day1 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(day1)
BLUE, GREY, RED, NOTE = day1.BLUE, day1.GREY, day1.RED, day1.NOTE

RUNS = [("101943Z", 85), ("102832Z", 175), ("103405Z", 85), ("113348Z", 85), ("113850Z", 85), ("114626Z", 85)]
UL_WINDOW = (137.3, 140.5)       # ms, where the two 85 deg runs around it put the echo (+-1.5 ms)
UNIDIRECTIONAL = "113850Z"       # same heading, antenna in one-direction mode

data = {s: day1.load(HERE / "data", s) for s, _ in RUNS}
ul, zmax, _ = day1.upper_limit(data["102832Z"][0], *UL_WINDOW)
weakest = min(day1.rtw1(data[s][1])["snr_per_burst_db"] for s in ("101943Z", "103405Z"))

rows = []
for stamp, az in RUNS:
    d, rep = data[stamp]
    r = day1.rtw1(rep)
    row = dict(start_utc=f"{stamp[:2]}:{stamp[2:4]}:{stamp[4:6]}", antenna="unidirectional" if stamp == UNIDIRECTIONAL else "bidirectional", heading_deg=az,
               bursts=int(d["bursts"].max()), threshold_z=f"{d['threshold_z'].min():.1f}")
    if r:
        slope = rep["drift_before_correction"] or rep["drift"] or {}         # none if the echo is too weak
        row.update(bursts=r["bursts"], echo="detected", delay_ms=f"{r['delay_ms']:.2f}", z=r["z"], snr_per_burst_db=r["snr_per_burst_db"],
                   rtw2_ul95_rel_rtw1_db=rep["rtw2"]["ul_rel_rtw1_db"], timing_slope_us_per_s=slope.get("slope_us_per_s", ""),
                   timing_slope_1sigma=slope.get("sigma_us_per_s", ""))
    else:
        row.update(echo="not detected", z=f"{zmax:.1f}", ul95_snr_per_burst_db=f"{ul:.1f}")
    rows.append(row)
cols = ["start_utc", "antenna", "heading_deg", "bursts", "echo", "delay_ms", "z", "threshold_z", "snr_per_burst_db", "ul95_snr_per_burst_db",
        "rtw2_ul95_rel_rtw1_db", "timing_slope_us_per_s", "timing_slope_1sigma"]
with open(OUT / "runs.csv", "w", newline="") as f:
    w = csv.DictWriter(f, cols, restval="")
    w.writeheader()
    w.writerows(rows)
print(f"175 deg: largest z {zmax:.1f}, at most {ul:.1f} dB per burst, i.e. at least {weakest - ul:.1f} dB below the weaker 85 deg run")

plt.rcParams.update({"font.family": "sans-serif", "font.sans-serif": ["Arial", "Helvetica", "Liberation Sans", "DejaVu Sans"],
                     "font.size": 8, "axes.titlesize": 9, "axes.labelsize": 9, "xtick.labelsize": 8, "ytick.labelsize": 8,
                     "legend.fontsize": 8, "axes.spines.top": False, "axes.spines.right": False, "axes.linewidth": 0.8,
                     "legend.frameon": False, "savefig.dpi": 300})
fig = plt.figure(figsize=(7.2, 9.0))
top = fig.add_gridspec(4, 2, width_ratios=[3.1, 1], left=0.085, right=0.985, top=0.938, bottom=0.312, hspace=0.42, wspace=0.07)
low = fig.add_gridspec(1, 1, left=0.085, right=0.985, top=0.218, bottom=0.070)


def draw(ax, d, lw):
    ax.plot(d["delay_ms"], d["control_max_z"], color=GREY, lw=lw * 0.8, zorder=1, label="Control: 4 codes not transmitted (maximum)")
    ax.plot(d["delay_ms"], d["zscore"], color=BLUE, lw=lw, zorder=3, label="Transmitted code")
    ax.plot(d["delay_ms"], d["threshold_z"], color=RED, lw=0.9, ls=(0, (4, 2)), zorder=2, label="Detection threshold")


titles = ["Antenna at 85°, 10:19 UTC: echo detected", "Antenna turned to 175°, 10:28 UTC: no echo above threshold",
          "Antenna back at 85°, 10:34 UTC: echo detected again",
          "Antenna at 85°, one direction only, 11:38 UTC: weaker echo"]
for i, stamp in enumerate(["101943Z", "102832Z", "103405Z", UNIDIRECTIONAL]):
    d, rep = data[stamp]
    left, right = fig.add_subplot(top[i, 0]), fig.add_subplot(top[i, 1])
    for ax, lw in ((left, 0.8), (right, 1.2)):
        draw(ax, d, lw)
        ax.set(ylim=(-6, 80), yticks=[0, 25, 50, 75])
        ax.tick_params(labelbottom=i == 3)
    left.set_xlim(50, 324)
    right.set(xlim=(134.5, 143.5), xticks=[135, 137, 139, 141, 143])
    right.tick_params(labelleft=False)
    left.set_title(titles[i], loc="left")
    left.text(-0.095, 1.06, "abcd"[i], transform=left.transAxes, fontsize=10, fontweight="bold")
    r = day1.rtw1(rep)
    if r:
        left.annotate(f"RTW1, z = {r['z']:.0f}", (r["delay_ms"], r["z"]), xytext=(7, -5), textcoords="offset points", color=BLUE)
        note = f"{r['delay_ms']:.2f} ms"
    else:
        ins = left.inset_axes([54, 24, 267, 52], transform=left.transData)      # same delay axis, magnified z
        draw(ins, d, 0.6)
        ins.set(xlim=(54, 321), ylim=(-4.5, 8.5), yticks=[0, 5])
        ins.tick_params(labelbottom=False, length=2, direction="in", left=False, labelleft=False, right=True, labelright=True, pad=2)
        for s in ins.spines.values():
            s.set(visible=True, linewidth=0.5, color="#888888")
        ins.text(0.985, 0.97, "same data, z axis magnified", transform=ins.transAxes, ha="right", va="top", color=NOTE)
        left.set_ylabel("Detection score z")
        note = f"at least {weakest - ul:.0f} dB\nbelow a and c (95 %)"
    if stamp == UNIDIRECTIONAL:
        both = data["113348Z"][0]
        right.plot(both["delay_ms"], both["zscore"], color="black", lw=0.9, ls=(0, (1, 1.2)), zorder=2)
        right.annotate("both\ndirections,\n11:33", (139.0, 58), xytext=(134.7, 76), va="top", color="black")
        right.annotate("one\ndirection", (139.3, 20), xytext=(140.3, 36), va="top", color=BLUE)
        note = ""
    right.text(0.99, 0.95, note, transform=right.transAxes, ha="right", va="top", color=BLUE)
left.set_xlabel("Delay after start of burst (ms)*")
right.set_xlabel("Delay, enlarged (ms)*")
h, l = left.get_legend_handles_labels()
fig.legend([h[1], h[0], h[2]], [l[1], l[0], l[2]], loc="upper center", ncol=3, bbox_to_anchor=(0.53, 1.0), columnspacing=1.8, handlelength=2.0)

d, rep = data["114626Z"]
(lo, hi), r = rep["rtw2"]["window_ms"], day1.rtw1(rep)
ax = fig.add_subplot(low[0])
ax.axvspan(lo, hi, color="#E8EEF6", lw=0, zorder=0)
draw(ax, d, 1.0)
ax.set(xlim=(258, 298), ylim=(-4, 8), yticks=range(-4, 9, 2), xlabel="Delay after start of burst (ms)*", ylabel="Detection score z")
ax.set_title("20-minute run, antenna at 85°, 11:46 UTC: second lap not detected", loc="left")
ax.text((lo + hi) / 2, 7.6, "second lap (RTW2)\nexpected here", ha="center", va="top", color=NOTE)
ax.text(hi + 0.4, 7.6, f"RTW2 at least {-rep['rtw2']['ul_rel_rtw1_db']:.1f} dB below\nRTW1 (95 %), itself at z = {r['z']:.0f}", va="top", color=BLUE)
ax.text(-0.071, 1.06, "e", transform=ax.transAxes, fontsize=10, fontweight="bold")
fig.text(0.085, 0.004, "* With a 107 ms transmit latency fitted on the echo of 22 December: the absolute delay is not an independent measurement.",
         fontsize=8, color=NOTE, va="bottom")
fig.savefig(OUT / "rtw_echo_21MHz_20261231.png")
