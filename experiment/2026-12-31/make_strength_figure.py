"""Draw the echo-strength figure of 31 December 2026 and print the numbers quoted in the article.

usage: python make_strength_figure.py [output folder]
needs: numpy, scipy, matplotlib. Reads data/ next to this script.
"""
import csv
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy import stats

HERE = Path(__file__).resolve().parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
BLUE, RED, NOTE, BAR = "#1F5FA8", "#C2410C", "#555555", "#C9D3DF"
plt.rcParams.update({"font.family": "sans-serif", "font.sans-serif": ["Arial", "Helvetica", "Liberation Sans", "DejaVu Sans"],
                     "font.size": 9, "axes.titlesize": 10, "axes.labelsize": 10, "xtick.labelsize": 9, "ytick.labelsize": 9,
                     "legend.fontsize": 9, "legend.frameon": False, "axes.titlelocation": "left",
                     "axes.spines.top": False, "axes.spines.right": False, "savefig.dpi": 200})


def read(name):
    with open(HERE / "data" / name, newline="") as f:
        rows = list(csv.DictReader(f))
    return lambda c: np.array([float(r[c]) for r in rows])


b = read("HDSDR_20261231_114626Z_21180kHz_RF_strength.csv")
t, n, snr = b("time_s"), b("bursts"), b("snr_per_burst_db")
lo, hi = snr - b("snr_minus_1sigma_db"), b("snr_plus_1sigma_db") - snr
minute = 46 + 26 / 60 + t / 60                                 # minutes after 11:00 UTC
fit = {k: stats.linregress(t / 60, b(k)) for k in ("snr_per_burst_db", "echo_dbfs", "noise_dbfs")}
for k, r in fit.items():
    print(f"{k:17s} {r.slope:+.3f} +- {r.stderr:.3f} dB/min, {r.slope * (t[-1] - t[0]) / 60:+.1f} dB over the run")
S = 10 ** (snr / 10)
print(f"mean of the run {10 * np.log10(np.average(S, weights=n)):.1f} dB, scatter of the block means around the line "
      f"{np.std(snr - fit['snr_per_burst_db'].intercept - fit['snr_per_burst_db'].slope * t / 60, ddof=2):.2f} dB")

# Expected distribution of single bursts. Decoded power in units of the noise is x = 1 + 10**(dB/10).
# Rayleigh echo + noise: exponential of mean 1+S. Constant echo + noise: non-central chi-square. S: block means, nothing fitted.
h = read("burst_histogram_read_from_plot.csv")
edge = np.r_[h("snr_db_min"), h("snr_db_max")[-1]]
x = 1 + 10 ** (edge / 10)
weight = n / n.sum()
rayleigh = n.sum() * np.diff([(weight * (1 - np.exp(-v / (1 + S)))).sum() for v in x])
constant = n.sum() * np.diff([(weight * stats.ncx2.cdf(2 * v, 2, 2 * S)).sum() for v in x])
seen = h("bursts_read_from_plot")
for name, e in (("Rayleigh", rayleigh), ("constant", constant)):
    big = e >= 5                                               # classes with too few expected bursts are left out
    print(f"{name}: chi2 = {((seen - e)[big] ** 2 / e[big]).sum():.0f} for {big.sum()} classes")

fig, (a, c) = plt.subplots(1, 2, figsize=(7.2, 3.3), gridspec_kw=dict(width_ratios=[1.2, 1]))
fig.subplots_adjust(left=0.075, right=0.985, top=0.90, bottom=0.155, wspace=0.24)
a.errorbar(minute, snr, yerr=[lo, hi], fmt="o", ms=3.3, lw=0.8, color=BLUE, label="average over 20 s")
r = fit["snr_per_burst_db"]
a.plot(minute, r.intercept + r.slope * t / 60, "--", color=RED, lw=1.5, label="trend: +2 dB in 20 minutes")
a.set(xticks=[50, 55, 60, 65], xticklabels=["11:50", "11:55", "12:00", "12:05"], ylim=(4, 13), yticks=[4, 6, 8, 10, 12],
      xlabel="Time (UTC), 31 December 2026", ylabel="Echo above noise (dB)", title="(a) On average: steady, slowly rising")
a.legend(loc="upper left", borderaxespad=0.2)
mid = (edge[1:] + edge[:-1]) / 2
c.bar(mid, seen, width=0.92, color=BAR, label="measured bursts")
c.plot(mid, rayleigh, color=BLUE, lw=1.8, label="several paths (Rayleigh)")
c.plot(mid, constant, "--", color=RED, lw=1.5, label="one steady echo")
c.set(xlim=(-5.5, 20.5), ylim=(0, 520), xticks=[-5, 0, 5, 10, 15, 20], yticks=[0, 100, 200, 300, 400],
      xlabel="Echo above noise, single burst (dB)", ylabel="Bursts per dB", title="(b) Burst by burst: strong fading")
c.set_xticklabels(["−5", "0", "5", "10", "15", "20"])
c.legend(loc="upper left", borderaxespad=0.2, labelspacing=0.3)
fig.savefig(OUT / "echo_strength_20261231.png")
