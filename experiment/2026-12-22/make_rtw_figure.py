"""Round-the-world echo figure and results table from backscatter kit 3.6 outputs.

usage: python make_rtw_figure.py <folder with *_profile.csv and *_report.json> [output folder]
needs: numpy, scipy, matplotlib
"""
import csv
import glob
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy import optimize, stats

RUNS = [("133810Z", "290"), ("134920Z", "200"), ("135725Z", "290"), ("141714Z", "300")]
BLUE, GREY, RED, NOTE = "#1F5FA8", "#A3A3A3", "#C2410C", "#555555"
UL_WINDOW = (136.5, 139.5)      # ms, where the 290 deg runs put the echo (+-1.5 ms)
Z95 = 1.645


def load(folder, stamp):
    prof = glob.glob(os.path.join(folder, f"*_{stamp}_*profile.csv"))[0]
    rep = glob.glob(os.path.join(folder, f"*_{stamp}_*report.json"))[0]
    d = np.genfromtxt(prof, delimiter=",", names=True)
    d = d[np.isfinite(d["zscore"])]
    with open(rep) as f:
        return d, json.load(f)


# --- z -> SNR per burst, same statistics as analyze.py (kit 3.6). The effective number of bursts after
# noise weighting is not written to the CSV but follows from the threshold column, which depends on it.
PFA_BIN = 0.0005 / ((320 - 2) * 1.5 * 3)       # Pfa/2 over delays (1500 chip/s) and 3 Doppler cells


def n_eff(zthr):
    return optimize.brentq(lambda n: (stats.gamma.isf(PFA_BIN, n) - n) / np.sqrt(n) - zthr, 20, 20000)


def snr_db(z, zthr, bursts):
    ne = n_eff(zthr)
    return 10 * np.log10(z * np.sqrt(1 + ne / (24 * bursts)) / np.sqrt(ne))


def upper_limit(d, lo, hi):
    """95 % upper limit (dB per burst) on an echo in [lo, hi] ms, and the largest z there."""
    w = d[(d["delay_ms"] >= lo) & (d["delay_ms"] <= hi)]
    j = int(np.argmax(w["zscore"]))
    return (snr_db(w["zscore"][j] + Z95, w["threshold_z"][j], w["bursts"][j]),
            float(w["zscore"][j]), float(w["delay_ms"][j]))


def rtw1(rep):
    return next((x for x in rep["detections"] if x["label"] == "RTW1"), None)


def make_figure(data):
    plt.rcParams.update({"font.family": "sans-serif", "font.sans-serif": ["Arial", "Helvetica", "Liberation Sans", "DejaVu Sans"],
                         "font.size": 8, "axes.titlesize": 9, "axes.labelsize": 9, "xtick.labelsize": 7,
                         "ytick.labelsize": 7, "legend.fontsize": 8, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.linewidth": 0.8, "legend.frameon": False,
                         "pdf.fonttype": 42, "savefig.dpi": 400})
    fig = plt.figure(figsize=(7.2, 7.4))
    top = fig.add_gridspec(3, 2, width_ratios=[3.1, 1], left=0.085, right=0.985, top=0.925, bottom=0.375,
                           hspace=0.42, wspace=0.07)
    low = fig.add_gridspec(1, 1, left=0.085, right=0.985, top=0.262, bottom=0.085)
    titles = {"133810Z": "Antenna at 290°, 13:38 UTC: echo present",
              "134920Z": "Antenna turned to 200°, 13:49 UTC: no echo above threshold",
              "135725Z": "Antenna back at 290°, 13:57 UTC: echo present again"}

    def draw(ax, d, lw):
        ax.plot(d["delay_ms"], d["control_max_z"], color=GREY, lw=lw * 0.8, zorder=1,
                label="Control: 4 codes not transmitted (maximum)")
        ax.plot(d["delay_ms"], d["zscore"], color=BLUE, lw=lw, zorder=3, label="Transmitted code")
        ax.plot(d["delay_ms"], d["threshold_z"], color=RED, lw=0.9, ls=(0, (4, 2)), zorder=2,
                label="Detection threshold")

    for i, stamp in enumerate(["133810Z", "134920Z", "135725Z"]):
        d, rep = data[stamp]
        axl, axr = fig.add_subplot(top[i, 0]), fig.add_subplot(top[i, 1])
        for ax, lw in ((axl, 0.8), (axr, 1.2)):
            draw(ax, d, lw)
            ax.set_ylim(-6, 108)
            ax.set_yticks([0, 25, 50, 75, 100])
        axl.set_xlim(50, 324)
        axr.set_xlim(133.5, 142.5)
        axr.set_xticks([134, 136, 138, 140, 142])
        axr.tick_params(labelleft=False)
        axl.set_title(titles[stamp], loc="left")
        axl.text(-0.095, 1.06, "abc"[i], transform=axl.transAxes, fontsize=10, fontweight="bold")
        if i < 2:
            axl.tick_params(labelbottom=False)
            axr.tick_params(labelbottom=False)
        r = rtw1(rep)
        if r:
            axl.annotate(f"RTW1, z = {r['z']:.0f}", (r["delay_ms"], r["z"]), xytext=(7, -5),
                         textcoords="offset points", color=BLUE)
            axr.text(0.97, 0.93, f"{r['delay_ms']:.2f} ms", transform=axr.transAxes, ha="right", va="top", color=BLUE)
        else:
            ins = axl.inset_axes([54, 34, 267, 66], transform=axl.transData)      # same delay axis, magnified z
            draw(ins, d, 0.6)
            ins.set_xlim(54, 321)
            ins.set_ylim(-4.5, 8.5)
            ins.set_yticks([0, 5])
            ins.tick_params(labelbottom=False, length=2, direction="in", left=False, labelleft=False,
                            right=True, labelright=True, pad=2)
            for s in ("top", "right"):
                ins.spines[s].set_visible(True)
            for s in ins.spines.values():
                s.set_linewidth(0.5)
                s.set_color("#888888")
            ins.text(0.985, 0.97, "same data, z axis magnified", transform=ins.transAxes, ha="right", va="top", color=NOTE)
            ul, _, _ = upper_limit(d, *UL_WINDOW)
            rel = ul - rtw1(data["133810Z"][1])["snr_per_burst_db"]      # weaker of the two 290 deg runs
            axr.text(0.97, 0.93, f"at least {abs(rel):.1f} dB\nbelow a (95 %)", transform=axr.transAxes,
                     ha="right", va="top", color=BLUE)
        if i == 1:
            axl.set_ylabel("Detection score z")
        if i == 2:
            axl.set_xlabel("Delay after start of burst (ms)*")
            axr.set_xlabel("Delay, enlarged (ms)*")
    h, l = fig.axes[0].get_legend_handles_labels()
    fig.legend([h[1], h[0], h[2]], [l[1], l[0], l[2]], loc="upper center", ncol=3, bbox_to_anchor=(0.53, 1.0),
               columnspacing=1.8, handlelength=2.0)

    # --- d: RTW2 search in the 1200 s run
    d, rep = data["141714Z"]
    w2, r = rep["rtw2"], rtw1(rep)
    ax = fig.add_subplot(low[0])
    lo, hi = w2["window_ms"]
    ax.axvspan(lo, hi, color="#E8EEF6", lw=0, zorder=0)
    draw(ax, d, 1.0)
    ax.set_xlim(256, 296)
    ax.set_ylim(-4, 8)
    ax.set_title(f"20-minute run, antenna at 300°, 14:17 UTC: second round trip not detected",
                 loc="left")
    ax.text((lo + hi) / 2, 7.6, "second round trip (RTW2)\nexpected here", ha="center", va="top", color=NOTE)
    ax.text(hi + 0.4, 7.6, f"RTW2 at least {abs(w2['ul_rel_rtw1_db']):.1f} dB below\nRTW1 (95 %), itself at z = {r['z']:.0f}", va="top", color=BLUE)
    ax.set_xlabel("Delay after start of burst (ms)*")
    ax.set_ylabel("Detection score z")
    fig.text(0.085, 0.004, "* With a 107 ms transmit latency fitted on RTW1 itself: the absolute delay is not an independent measurement.",
             fontsize=8, color=NOTE, va="bottom")
    ax.text(-0.071, 1.06, "d", transform=ax.transAxes, fontsize=10, fontweight="bold")
    return fig


def make_table(data, path):
    cols = ["recording", "start_utc", "azimuth_deg", "bursts_used", "rtw1_detected", "delay_ms_latency_107ms_fitted",
            "z", "threshold_z", "snr_per_burst_db", "ul95_snr_per_burst_db", "timing_drift_removed_us_per_s",
            "drift_1sigma_us_per_s", "residual_delay_scatter_ms", "delay_referred_to_run_start_ms",
            "rtw2_max_z", "rtw2_threshold_z", "rtw2_ul95_rel_rtw1_db", "note"]
    rows = []
    for stamp, az in RUNS:
        d, rep = data[stamp]
        r, dr, b, w2 = rtw1(rep), rep["drift"], rep["drift_before_correction"], rep["rtw2"]
        row = dict.fromkeys(cols, "")
        row.update(recording="20261222_" + stamp, start_utc=f"{stamp[:2]}:{stamp[2:4]}:{stamp[4:6]}", azimuth_deg=az)
        if r:
            s = rep["schedule"]
            mid = 0.5 * np.mean(np.setdiff1d(np.arange(s["n_bursts"]), s["skip"]))      # s, mean burst time
            slope = rep["timing_drift_corrected_us_per_s"]
            j = int(np.argmax(d["zscore"]))
            row.update(bursts_used=r["bursts"], rtw1_detected="yes", delay_ms_latency_107ms_fitted=f"{r['delay_ms']:.2f}",
                       z=r["z"], threshold_z=f"{d['threshold_z'][j]:.1f}", snr_per_burst_db=r["snr_per_burst_db"],
                       timing_drift_removed_us_per_s=f"{slope:.2f}", drift_1sigma_us_per_s=f"{b['sigma_us_per_s']:.2f}",
                       residual_delay_scatter_ms=f"{dr['residual_ms']:.2f}",
                       delay_referred_to_run_start_ms=f"{r['delay_ms'] - slope * 1e-3 * mid:.2f}",
                       rtw2_max_z=w2["z_max"], rtw2_threshold_z=w2["z_threshold"], rtw2_ul95_rel_rtw1_db=w2["ul_rel_rtw1_db"])
        else:
            ul, zmax, _ = upper_limit(d, *UL_WINDOW)
            row.update(bursts_used=int(d["bursts"].max()), rtw1_detected="no", z=f"{zmax:.1f}",
                       note=f"z = largest value in {UL_WINDOW[0]}-{UL_WINDOW[1]} ms, below threshold",
                       threshold_z=f"{d['threshold_z'].min():.1f}", ul95_snr_per_burst_db=f"{ul:.1f}")
        rows.append(row)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerows(rows)
    return rows


def main(folder, out):
    data = {s: load(folder, s) for s, _ in RUNS}
    fig = make_figure(data)
    base = os.path.join(out, "rtw_echo_21MHz_20261222")
    fig.savefig(base + ".png")
    fig.savefig(base + ".pdf")
    rows = make_table(data, base + "_results.csv")
    return fig, base, rows


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ".")
