"""Draw the explanatory figures of the article (map, timing, code) into article/images/.

usage: python article/make_figures.py
needs: numpy, matplotlib. Coastlines: Natural Earth 1:110m land (public domain), in article/data/.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "kit"))
import prn_common as pc  # noqa: E402

OUT = HERE / "images"
BLUE, RED, NOTE, GREY = "#1F5FA8", "#C2410C", "#555555", "#A3A3A3"
LAT, LON = 47.0, 2.0                      # centre of France, not the station
plt.rcParams.update({"font.family": "sans-serif", "font.sans-serif": ["Arial", "Helvetica", "Liberation Sans", "DejaVu Sans"],
                     "font.size": 9, "axes.titlesize": 10, "axes.labelsize": 10, "xtick.labelsize": 9,
                     "ytick.labelsize": 9, "legend.fontsize": 9, "legend.frameon": False, "axes.titlelocation": "left",
                     "axes.spines.top": False, "axes.spines.right": False, "savefig.dpi": 200})


def sun(t, lat, lon):
    """Azimuth and elevation (deg) of the Sun, low-precision almanac formula (~0.01 deg)."""
    n = (t - datetime(2000, 1, 1, 12)).total_seconds() / 86400
    g = np.radians((357.528 + 0.9856003 * n) % 360)
    ecl = np.radians((280.460 + 0.9856474 * n) % 360 + 1.915 * np.sin(g) + 0.020 * np.sin(2 * g))
    eps = np.radians(23.439 - 4e-7 * n)
    ra = np.arctan2(np.cos(eps) * np.sin(ecl), np.cos(ecl))
    dec = np.arcsin(np.sin(eps) * np.sin(ecl))
    gmst = (18.697374558 + 24.06570982441908 * n) % 24
    H, p = np.radians(gmst * 15 + lon) - ra, np.radians(lat)
    el = np.arcsin(np.sin(p) * np.sin(dec) + np.cos(p) * np.cos(dec) * np.cos(H))
    az = np.arctan2(-np.sin(H), np.tan(dec) * np.cos(p) - np.sin(p) * np.cos(H))
    return np.degrees(az) % 360, np.degrees(el)


def great_circle(lat, lon, az, d):
    """Points at angular distances d (deg) from (lat, lon) in the direction az."""
    p, a, d = np.radians(lat), np.radians(az), np.radians(d)
    la = np.arcsin(np.sin(p) * np.cos(d) + np.cos(p) * np.sin(d) * np.cos(a))
    lo = np.radians(lon) + np.arctan2(np.sin(a) * np.sin(d) * np.cos(p), np.cos(d) - np.sin(p) * np.sin(la))
    return np.degrees(la), (np.degrees(lo) + 180) % 360 - 180


def fig_map(t, az_on, az_off, arrows, name, lab_on, lab_off, xy_france):
    """One lap map: az_on (echo detected, solid) and az_off (not detected, dashed), night side at time t."""
    fig, ax = plt.subplots(figsize=(7.2, 4.3))
    fig.subplots_adjust(left=0.02, right=0.98, top=0.90, bottom=0.10)
    for f in json.loads((HERE / "data" / "ne_110m_land.geojson").read_text())["features"]:
        g = f["geometry"]
        for poly in (g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]):
            xy = np.array(poly[0])
            ax.fill(xy[:, 0], xy[:, 1], color="#D9D5CB", lw=0, zorder=1)
    lo, la = np.meshgrid(np.arange(-180, 181, 1.0), np.arange(-90, 91, 1.0))
    el = sun(t, la, lo)[1]
    ax.contourf(lo, la, el, levels=[-90, 0], colors=["#1B2A49"], alpha=0.28, zorder=2)

    def circle(az, **kw):
        y, x = great_circle(LAT, LON, az, np.arange(0, 360.5, 0.5))
        x, y = x.copy(), y.copy()
        cut = np.flatnonzero(np.abs(np.diff(x)) > 180) + 1
        ax.plot(np.insert(x, cut, np.nan), np.insert(y, cut, np.nan), **kw)

    circle(az_on, color=BLUE, lw=2.2, zorder=4)
    circle(az_off, color=RED, lw=1.4, ls=(0, (4, 2)), zorder=3)
    for d in arrows:                             # direction of travel
        (y0, y1), (x0, x1) = great_circle(LAT, LON, az_on, np.array([d, d + 1.0]))
        ax.annotate("", (x1, y1), (x0, y0), zorder=5, arrowprops=dict(arrowstyle="-|>", color=BLUE, lw=0, mutation_scale=16))
    ax.plot(LON, LAT, "o", ms=7, mfc="white", mec="black", zorder=6)
    ax.annotate("France", (LON, LAT), xytext=xy_france, textcoords="offset points", zorder=7,
                bbox=dict(fc="white", ec="none", alpha=0.85, pad=1.5))
    box = dict(fc="white", ec="none", alpha=0.85, pad=1.5)
    ax.text(*lab_on, f"{az_on}°: echo detected", color=BLUE, bbox=box, zorder=7)
    ax.text(*lab_off, f"{az_off}°: not detected", color=RED, bbox=box, zorder=7)
    ax.text(178, 82, "shaded: night", color="#1B2A49", ha="right", va="top", bbox=box, zorder=7)
    ax.set(xlim=(-180, 180), ylim=(-90, 90), xticks=[], yticks=[], aspect="equal",
           title=f"The way round: great circles leaving France at {az_on}° and {az_off}°, {t:%H:%M} UTC")
    for s in ax.spines.values():
        s.set_visible(True); s.set_linewidth(0.5)
    ax.text(0, -0.03, "Computed for the centre of France (47° N, 2° E). Coastlines: Natural Earth.",
            transform=ax.transAxes, va="top", color=NOTE)
    fig.savefig(OUT / name)


def fig_timing():
    fig, ax = plt.subplots(figsize=(7.2, 2.7))
    fig.subplots_adjust(left=0.13, right=0.98, top=0.88, bottom=0.2)
    on, blind = 90.0, (-90.0, 125.0)                         # ms; what analyze.py discards around a burst
    for k in (0, 500):
        ax.barh(1, blind[1] - blind[0], left=k + blind[0], height=0.62, color="#DDDDDD")
        ax.barh(2, on, left=k, height=0.62, color=RED)
        for d, a in ((138, 1.0), (276, 0.35)):
            ax.barh(0, on, left=k + d, height=0.62, color=BLUE, alpha=a)
    ax.text(45, 2, "90 ms", ha="center", va="center", color="white")
    ax.text(17, 1, "not used", ha="center", va="center", color=NOTE)
    ax.text(267, 1, "listening", ha="center", va="center")
    ax.text(183, 0, "1st lap", ha="center", va="center", color="white")
    ax.text(321, 0, "2nd lap\n(searched)", ha="center", va="center", linespacing=0.95)
    ax.annotate("", (138, 0.5), (0, 0.5), arrowprops=dict(arrowstyle="<->", color="black", lw=0.8, shrinkA=0, shrinkB=0))
    ax.text(69, 0.44, "about 138 ms", ha="center", va="top")
    ax.set(yticks=[2, 1, 0], xlim=(-95, 630), ylim=(-0.5, 2.5), xlabel="Time after the start of a burst (ms)",
           title="One cycle: transmit a short burst, then listen")
    ax.set_yticklabels(["Transmit", "Receive", "Echoes"])
    ax.tick_params(axis="y", length=0)
    fig.savefig(OUT / "timing.png")


def fig_code():
    fs = 48000
    p = dict(code_bits=7, chiprate=1500.0, fs=fs, beta=0.35, span=8, taps=[7, 6])
    code, _ = pc.shaped_code(p)
    tone = np.ones(code.size)
    t = (np.arange(2 * code.size - 1) - (code.size - 1)) / fs * 1e3
    fig, ax = plt.subplots(1, 2, figsize=(7.2, 2.7), gridspec_kw=dict(width_ratios=[1, 1.35]))
    fig.subplots_adjust(left=0.07, right=0.98, top=0.88, bottom=0.2, wspace=0.2)
    chips = pc.mseq(7)
    ax[0].step(np.arange(41), np.r_[chips[:40], chips[39]], where="post", color=BLUE, lw=1.3)
    ax[0].set(ylim=(-1.4, 1.4), yticks=[-1, 1], xlim=(-1, 41), xlabel="Chip number (first 40 of 127)", title="The code: +1 or −1 every 0.67 ms")
    for w, c, lw, ls, lab in ((tone, GREY, 1.4, (0, (4, 2)), "plain tone, 90 ms"), (code, BLUE, 1.4, "-", "127-chip code")):
        a = np.abs(np.correlate(w, w, "full")); ax[1].plot(t, a / a.max(), color=c, lw=lw, ls=ls, label=lab)
    ax[1].set(xlim=(-100, 100), ylim=(-0.03, 1.08), yticks=[0, 0.5, 1], xlabel="Timing error (ms)", title="How well a copy matches when shifted in time")
    ax[1].legend(loc="upper left", handlelength=1.8, borderaxespad=0)
    fig.savefig(OUT / "code.png")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    fig_map(datetime(2026, 12, 22, 13, 57), 290, 200, (45, 150, 235, 320), "map.png", (-128, -52), (-46, -80), (-42, 13))
    fig_map(datetime(2026, 12, 31, 10, 30), 85, 175, (40, 130, 215, 305), "map2.png", (60, -40), (-150, 40), (-42, 13))
    fig_timing()
    fig_code()
