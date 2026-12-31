#!/usr/bin/env python3
"""Half-duplex PRN echo analyzer (backscatter + RTW) for IC-7610 / HDSDR IQ recordings.

What it does, in order:
 1. Load the IQ WAV (HDSDR "Record RF", Winrad: L = I, R = Q), shift the PRN
    sub-carrier to 0 Hz and decimate to 8 samples/chip.
 2. TIME REFERENCE (the key point in half duplex):
      tx    : find the transmitted bursts in the recording itself (the 7610 IQ usually
              shows the TX signal or its leakage). Exact: absorbs PC audio latency,
              CAT/PTT jitter and sound-card clock drift.
      edges : if the RX is fully muted during TX, use the start of each mute "hole" + a
              calibrated --tx_latency_ms. Less accurate; must be calibrated once.
      auto  : tx if it works, else edges (with a warning).
    Both fit t_k = t0 + k*P' over all bursts, which also measures the clock drift.
 3. Blank everything that is not a clean RX sample (TX time, T/R guard, mute, overload).
 4. Matched filter with ONE code period, on a small Doppler grid.
 5. Per burst and per delay, normalise the correlation power by its exact expected noise
    level (accounting for partially blanked echoes), so that noise gives Exp(1).
 6. Incoherent integration over all bursts: under noise alone the sum is Gamma(N,1),
    giving a detection threshold with a stated false-alarm probability over the
    whole delay x Doppler search (no hand-tuned "sigma", no RTW-based offsets).

Example:
  python analyze.py capture_RF.wav --schedule rtw.json --dial_hz 28074000 --lo_hz 28080000
  python analyze.py capture_RF.wav --schedule rtw.json --offset_hz -4500 --tref tx
"""
import argparse, warnings as warnings_mod, datetime, json, os, re, sys
from fractions import Fraction
import numpy as np
from scipy import signal, stats
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prn_common as pc

RTW_BANDS_MS = {"RTW1": (135.0, 142.0), "RTW2": (270.0, 284.0)}


def load_iq(path, swap):
    import soundfile as sf
    x, fs = sf.read(path, always_2d=True, dtype="float32")
    if x.shape[1] < 2:
        sys.exit("Need a 2-channel IQ WAV (HDSDR 'Record RF'), not audio.")
    i, q = (x[:, 1], x[:, 0]) if swap else (x[:, 0], x[:, 1])
    return i.astype(np.float64) + 1j * q.astype(np.float64), fs


def to_baseband(x, fs, offset_hz, fs_out):
    n = np.arange(x.size)
    x = x * np.exp(-2j * np.pi * offset_hz / fs * n)
    r = Fraction(int(fs_out), int(fs)).limit_denominator(1000)
    return signal.resample_poly(x, r.numerator, r.denominator)


def xcorr(y, ref):
    """c[n] = sum_m y[n+m] conj(ref[m]); c[n] peaks when a burst starts at sample n."""
    c = signal.fftconvolve(y, np.conj(ref[::-1]), mode="full")
    return c[ref.size - 1:]


def smooth_db(y, fs, ms):
    n = max(1, int(ms * 1e-3 * fs))
    p = signal.fftconvolve(np.abs(y) ** 2, np.ones(n) / n, mode="same")
    return 10 * np.log10(np.maximum(p, 1e-30))


def fit_schedule(times, period, n_min):
    """Robust linear fit t_k = t0 + k*P to detected burst times (samples)."""
    times = np.sort(np.asarray(times, float))
    if times.size < n_min:
        return None
    # grid phase = circular mean of all picks: a few stray picks cannot shift the slot numbering
    ph = np.angle(np.mean(np.exp(2j * np.pi * times / period))) / (2 * np.pi) * period
    k = np.round((times - ph) / period)
    k -= k.min()
    keep = np.ones(times.size, bool)
    for _ in range(4):
        b, a0 = np.polyfit(k[keep], times[keep], 1)
        res = times - (a0 + b * k)
        mad = 1.4826 * np.median(np.abs(res[keep] - np.median(res[keep]))) + 1e-9
        keep = np.abs(res) < max(5 * mad, 2.0)
    b, a0 = np.polyfit(k[keep], times[keep], 1)
    res = times - (a0 + b * k)
    return dict(t0=a0, P=b, k=k, res=res, keep=keep)


def tref_tx(y, ref, fs, period, n_min):
    c = np.abs(xcorr(y, ref)) ** 2
    # +20 dB above the 90th percentile: robust even when the RX is muted most of the time
    thr = 100 * np.percentile(c, 90)
    dist = int(0.8 * period)
    pk, _ = signal.find_peaks(c, height=thr, distance=dist)
    if pk.size < n_min:
        return None
    # sub-sample refinement (parabolic)
    pk = pk[(pk > 0) & (pk < c.size - 1)]
    a, b, cc = c[pk - 1], c[pk], c[pk + 1]
    frac = 0.5 * (a - cc) / (a - 2 * b + cc + 1e-30)
    f = fit_schedule(pk + frac, period, n_min)
    # accept only a clean, regular train (the audio clock makes it regular to < 0.1 ms)
    if f is None or f["keep"].sum() < max(n_min, 0.5 * pk.size) or \
            np.sqrt(np.mean(f["res"][f["keep"]] ** 2)) > 0.002 * fs:
        return None
    return f


def code_acf2(ref):
    a = np.abs(np.correlate(ref, ref, mode="full")) ** 2
    return a / a.max()                      # aperiodic |autocorrelation|^2, centre = zero lag


def pick_direct(f, pk, Pn, maxd, acf2):
    """Among significant peaks `pk` of a folded profile `f` (noise = 1), drop the ones explained by
    the range sidelobes of a stronger peak, then take the peak that has the most others within
    `maxd` after it (echoes come after the direct signal)."""
    order = pk[np.argsort(f[pk])[::-1]]
    keep = []
    h = acf2.size // 2
    for s in order:
        pred = max([(f[q] - 1) * acf2[h + ((s - q + Pn // 2) % Pn - Pn // 2)]
                    if abs((s - q + Pn // 2) % Pn - Pn // 2) <= h else 0.0 for q in keep] or [0.0])
        if f[s] - 1 > 3 * pred:
            keep.append(s)
    keep = np.array(keep)
    if keep.size == 1:
        return int(keep[0]), 1
    after = np.array([np.sum(((keep - s) % Pn > 0) & ((keep - s) % Pn <= maxd)) for s in keep])
    cand = keep[after == after.max()]
    return int(cand[np.argmax(f[cand])]), keep.size


def tref_fold(y, ref, fs, period, maxd, block=20):
    """Weak direct signal (remote SDR, e.g. KiwiSDR, no mute): fold |corr|^2 over `block` bursts,
    find the direct-signal phase in every block, fit the train. In a block, when several peaks are
    significant, the direct one is the peak followed by the others within `maxd` (echoes come later)."""
    c = np.abs(xcorr(y, ref)) ** 2
    Pn = int(round(period))
    nblk = c.size // (block * Pn)
    if nblk < 3:
        return None
    thr = stats.gamma.isf(1e-3 / Pn, block) / stats.gamma.median(block)
    acf2 = code_acf2(ref)
    times = []
    for b in range(nblk):
        f = c[b * block * Pn:(b + 1) * block * Pn].reshape(block, Pn).sum(0)
        f = f / (np.median(f) + 1e-30)
        pk, _ = signal.find_peaks(f, height=thr, distance=int(0.5e-3 * fs * 8))
        if pk.size == 0:
            continue
        s = pick_direct(f, pk, Pn, maxd, acf2)[0]
        a_, b_, c_ = f[(s - 1) % Pn], f[s], f[(s + 1) % Pn]
        frac = 0.5 * (a_ - c_) / (a_ - 2 * b_ + c_ + 1e-30)
        times.append(b * block * Pn + s + frac)
    f = fit_schedule(times, period, 3)
    if f is None or f["keep"].sum() < max(3, 0.5 * len(times)) or \
            np.sqrt(np.mean(f["res"][f["keep"]] ** 2)) > 0.001 * fs:
        return None
    return f


def tx_state(y, fs, thr_db=10.0):
    """Samples affected by our own transmission.
    RX muted while keyed (IC-7610 IQ) -> the LOW power class, whatever its duty cycle
    (the sea preset mutes the RX > 50 % of the time, so a median reference would pick the wrong class);
    strong overloads (> RX level + 20 dB) are added. Used by the edges time reference."""
    d = smooth_db(y, fs, 5.0)
    lo, hi = np.percentile(d, [2, 98])
    if hi - lo < thr_db:
        return np.zeros(d.size, bool)
    mid = 0.5 * (lo + hi)
    rx = np.median(d[d >= mid])
    return (d < mid) | (d > rx + 20.0)


def tref_edges(y, fs, period, on_samples, latency_s, n_min, max_samples=None):
    st = tx_state(y, fs)
    e = np.flatnonzero(np.diff(st.astype(np.int8)))
    ups = [i + 1 for i in e if not st[i] and st[i + 1]]
    downs = [i + 1 for i in e if st[i] and not st[i + 1]]
    starts = []
    for u in ups:
        d = next((d for d in downs if d > u), None)
        if d is not None and d - u > 0.5 * on_samples and (max_samples is None or d - u < max_samples):
            starts.append(u)
    f = fit_schedule(starts, period, n_min)
    if f:
        f["t0"] += latency_s * fs
    return f


def slot_offset(kk, act):
    """Slot index of fitted burst k=0: the offset that puts no detected burst on a CW-ID slot
    and leaves the fewest active slots undetected. None if the train does not fit the schedule."""
    kk = np.unique(kk)
    span = int(kk.max() - kk.min())
    if act.all():
        return 0 if span < act.size else None
    best, best_o = None, None
    det = np.zeros(span + 1, bool); det[kk - kk.min()] = True
    for o in range(-int(kk.min()), act.size - int(kk.max())):
        a = act[kk.min() + o: kk.max() + o + 1]
        cost = 10 * np.sum(det & ~a) + np.sum(a & ~det)
        if best is None or cost < best:
            best, best_o = cost, o
    return best_o


def dilate(mask, n):
    if n <= 0:
        return mask
    return signal.fftconvolve(mask.astype(float), np.ones(2 * n + 1), mode="same") > 0.5


def utc_from_name(path):
    """Recording start from an HDSDR file name (HDSDR_20261231_114626Z_...); None if absent.
    The trailing Z is required: without it HDSDR was set to name its files in local time."""
    m = re.search(r"(\d{8})_(\d{6})Z", os.path.basename(path))
    try:
        return datetime.datetime.strptime(m[1] + m[2], "%Y%m%d%H%M%S") if m else None
    except ValueError:
        return None


def echo_strength(Zr, scale, W, valid, tk_s, taus_ms, m0, block_s, Efull, ref_len, fs, chiprate):
    """Strength of one echo versus time, per burst and per block of `block_s` seconds.

    Zr[burst, delay]: correlation power / its expected noise level (1 = noise alone) in the Doppler row
    of the echo, so mean(Zr) - 1 is the SNR per burst after decoding. The echo is read on a smooth delay
    track (parabola through the clear blocks), never at each block's own maximum: that would bias weak
    blocks upward. Error bars: noise statistics only (1 sigma), for an echo constant within the block.
    """
    blk = ((tk_s - tk_s[0]) // block_s).astype(int)
    nblk = blk[-1] + 1
    hw = max(2, int(round(1.5e-3 * fs)))
    w0, w1 = max(0, m0 - hw), min(taus_ms.size, m0 + hw + 1)
    tb, db, wb = [], [], []
    for i in range(nblk):
        q = blk == i
        if q.sum() < 5:
            continue
        prof = np.nanmean(Zr[q, w0:w1], 0) - 1
        if not np.isfinite(prof).any():
            continue
        j = int(np.nanargmax(prof))
        if prof[j] * np.sqrt(q.sum()) > 10 and 0 < j < prof.size - 1:
            a_, b_, c_ = prof[j - 1:j + 2]
            fr = 0.5 * (a_ - c_) / (a_ - 2 * b_ + c_ - 1e-30)
            tb.append(tk_s[q].mean()); db.append(w0 + j + fr); wb.append(prof[j])
    if len(tb) >= 5:
        u = lambda t: (t - tk_s[0]) / max(tk_s[-1] - tk_s[0], 1e-9)
        track = np.polyval(np.polyfit(u(np.array(tb)), db, 2, w=np.sqrt(wb)), u(tk_s))
    else:
        track = np.full(tk_s.size, float(m0))
    track = np.clip(track, w0, w1 - 1)
    j0 = np.minimum(np.floor(track).astype(int), taus_ms.size - 2)
    fr, kb = track - j0, np.arange(tk_s.size)
    at = lambda A: (1 - fr) * A[kb, j0] + fr * A[kb, j0 + 1]
    use = valid[kb, j0] & valid[kb, j0 + 1]
    snr = np.where(use, at(Zr) - 1, np.nan)                    # linear, noise alone averages 0
    sc, w = at(scale), at(W)
    out = {k: np.full(nblk, np.nan) for k in ("t_s", "snr", "sigma", "echo_dbfs", "noise_dbfs", "delay_ms")}
    cnt = np.zeros(nblk, int)
    for i in range(nblk):
        q = (blk == i) & use
        cnt[i] = q.sum()
        if cnt[i] < 5:                                         # e.g. a CW-ID gap
            continue
        s = snr[q].mean()
        out["t_s"][i] = tk_s[q].mean(); out["snr"][i] = s
        out["sigma"][i] = np.sqrt((1 + 2 * max(s, 0)) / cnt[i])
        out["delay_ms"][i] = np.interp(track[q].mean(), np.arange(taus_ms.size), taus_ms)
        # received levels at the IQ input, before decoding; noise in a bandwidth = chip rate
        out["noise_dbfs"][i] = 10 * np.log10(sc[q].mean() * chiprate / fs)
        a2 = snr[q].sum() / np.sum(w[q] / sc[q])
        out["echo_dbfs"][i] = 10 * np.log10(a2 * Efull / ref_len) if a2 > 0 else np.nan
    out["ok"] = out["snr"] > 2 * out["sigma"]                  # False where NaN
    out["echo_dbfs"][~out["ok"]] = np.nan
    return dict(out, bursts=cnt, burst_t_s=tk_s, burst_snr=snr, block_s=block_s)


class AnalysisError(Exception):
    def __init__(self, msg, partial=None):
        super().__init__(msg)
        self.partial = partial          # what could be computed (signal, spectrum) for diagnosis


DEFAULTS = dict(offset_hz=None, dial_hz=None, lo_hz=None, swap_iq=False, tref="auto", tx_latency_ms=None,
                guard_ms=25.0, state_margin_ms=5.0, min_delay_ms=2.0, max_delay_ms=None,
                doppler_max_hz=4.0, doppler_step_hz=None, pfa=1e-3, block_s=20.0,
                cit_s=0.0, rf_hz=None, noise_codes=12, control_codes=4,
                coh_s=4.0, drift_fix="auto", timing_slope=0.0, timing_tm_s=0.0)


def analyze(wav, schedule, log=print, **kw):
    with np.errstate(invalid="ignore", divide="ignore"), warnings_mod.catch_warnings():
        warnings_mod.simplefilter("ignore", RuntimeWarning)       # empty delay cells (all blanked)
        return _analyze(wav, schedule, log, **kw)


def _analyze(wav, schedule, log=print, **kw):
    """Run the whole analysis; returns a dict of results (arrays + detections).

    Used by the command line below and by gui.py.
    """
    a = argparse.Namespace(**dict(DEFAULTS, **kw))
    p = pc.load_schedule(schedule) if isinstance(schedule, str) else schedule
    if a.offset_hz is None:
        if a.dial_hz is None or a.lo_hz is None:
            raise AnalysisError("Give the sub-carrier offset, or the dial and HDSDR LO frequencies.")
        a.offset_hz = a.dial_hz + p["tone"] - a.lo_hz

    x, fs_in = load_iq(wav, a.swap_iq)
    log(f"IQ file: {fs_in} S/s, {x.size / fs_in:.1f} s, PRN expected at {a.offset_hz:+.0f} Hz in the IQ baseband")
    if x.size / fs_in < 3 * p["period_ms"] * 1e-3 * 10:
        log("WARNING: recording shorter than 30 bursts (still being written by HDSDR?)")
    fs = int(8 * p["chiprate"])
    y = to_baseband(x, fs_in, a.offset_hz, fs)
    # quick-look of the raw recording for the GUI: decimated power + spectrum
    blk = max(1, int(fs_in // 1000))                            # 1 ms power blocks
    nb_ = x.size // blk
    env_db = 10 * np.log10(np.maximum((np.abs(x[:nb_ * blk]) ** 2).reshape(nb_, blk).mean(1), 1e-20))
    env_t = (np.arange(nb_) + 0.5) * blk / fs_in
    f_sp, P_sp = signal.welch(x[: int(min(x.size, 60 * fs_in))], fs=fs_in, nperseg=8192, return_onesided=False)
    order = np.argsort(f_sp)
    spectrum = (f_sp[order], 10 * np.log10(P_sp[order] + 1e-30))
    del x
    ref, _ = pc.shaped_code(dict(p, fs=fs))
    ref = ref.astype(complex)
    period = p["period_ms"] * 1e-3 * fs
    L = ref.size
    n_min = 10
    warnings = []

    # ---- 2. time reference
    fit, mode = None, None
    if a.tref in ("auto", "tx"):
        fit, mode = tref_tx(y, ref, fs, period, n_min), "tx"
    if fit is None and a.tref in ("auto", "edges"):
        lat = a.tx_latency_ms if a.tx_latency_ms is not None else p["ptt_lead_ms"]
        # a keyed period much longer than one burst is a CW identification, not a burst edge
        maxlen = L + (p["ptt_lead_ms"] + p["ptt_tail_ms"] + 100.0) * 1e-3 * fs
        fit, mode = tref_edges(y, fs, period, L, lat * 1e-3, n_min, maxlen), "edges"
        if fit is not None and a.tx_latency_ms is None:
            warnings.append("edges mode with UNCALIBRATED latency (assumed = PTT lead): "
                            "absolute delays may be off by several ms.")
            log("WARNING: " + warnings[-1])
    if fit is None and a.tref in ("auto", "fold"):
        maxd_s = (a.max_delay_ms or (p["period_ms"] - 1e3 * L / fs - p["ptt_lead_ms"] - 10)) * 1e-3 * fs
        fit, mode = tref_fold(y, ref, fs, period, maxd_s), "fold"
        if fit is not None:
            # re-check on the WHOLE record (drift-corrected fold): if an earlier peak exists within maxd
            # before the lock, the lock was an echo -> move to the earliest (direct) peak
            c = np.abs(xcorr(y, ref)) ** 2
            Pn = int(round(fit["P"]))
            kr = np.arange(int(np.floor(-fit["t0"] / fit["P"])), int((y.size - fit["t0"]) / fit["P"]) + 1)
            ti_ = np.round(fit["t0"] + fit["P"] * kr).astype(int)
            ti_ = ti_[(ti_ >= 0) & (ti_ + Pn < c.size)]
            F = np.zeros(Pn)
            for s0 in ti_:
                F += c[s0:s0 + Pn]
            F /= np.median(F) + 1e-30
            thr_f = stats.gamma.isf(1e-3 / Pn, ti_.size) / stats.gamma.median(ti_.size)
            pk, _ = signal.find_peaks(np.r_[F[-1], F, F[0]], height=thr_f)
            pk = (pk - 1) % Pn
            j, npk = pick_direct(F, pk, Pn, maxd_s, code_acf2(ref)) if pk.size else (0, 0)
            jj = j if j < Pn / 2 else j - Pn
            if abs(jj) > 2:
                fit["t0"] += jj
                log(f"fold: reference moved by {1e3 * jj / fs:+.2f} ms to the earliest independent peak")
            if npk <= 1:
                warnings.append("fold: only ONE significant peak in the whole record; it may be an echo "
                                "rather than the direct signal (then all delays are relative to it).")
                log("WARNING: " + warnings[-1])
            del c
            warnings.append("time reference from the FOLDED direct signal (weak, e.g. remote SDR): delays are "
                            "relative to the direct-signal arrival; check that it is not an echo.")
            log("WARNING: " + warnings[-1])
    if fit is None:
        raise AnalysisError("No burst timing found. Look at the Signal and Spectrum tabs: are the bursts "
                            "visible (pulses or holes every period)? Is the PRN inside the green band?",
                            partial=dict(file=os.path.basename(wav), schedule=p, envelope=(env_t, env_db),
                                         spectrum=spectrum, offset_hz=a.offset_hz))
    if a.timing_slope:
        # instrumental drift of the PTT edges against the audio code, measured on a strong echo:
        # code times = edge-fitted times + slope * (t - tm)
        tm_ = a.timing_tm_s * fs
        fit["t0"] = fit["t0"] + a.timing_slope * (fit["t0"] - tm_)
        fit["P"] = fit["P"] * (1 + a.timing_slope)
        log(f"timing drift correction applied: {a.timing_slope * 1e6:+.3f} us/s ({a.timing_slope * 1e6:+.2f} ppm)")
    drift_ppm = 1e6 * (fit["P"] / period - 1)
    kk = fit["k"][fit["keep"]].astype(int)
    # place the fitted train on the schedule's slot grid, so that the CW-ID slots are known
    act = pc.active_mask(p)
    if mode in ("tx", "fold") and not act.all():
        # direct signal seen: place the CW-ID gaps from the direct-signal power of every slot
        # (robust even when only part of the bursts are individually detected)
        cpow = np.abs(xcorr(y, ref)) ** 2
        kr = np.arange(int(np.ceil(-fit["t0"] / fit["P"])), int((y.size - L - fit["t0"]) / fit["P"]))
        ti_ = np.round(fit["t0"] + fit["P"] * kr).astype(int)
        okr = (ti_ >= 2) & (ti_ < cpow.size - 2)
        sk = np.zeros(kr.size)
        sk[okr] = np.max(np.stack([cpow[ti_[okr] + j] for j in range(-2, 3)]), 0)
        sk = np.minimum(sk / (np.median(sk[okr]) + 1e-30), 30.0)   # clipped: robust to fading peaks
        off, best = None, -np.inf
        for o in range(-int(kr[0]) - 50, act.size - int(kr[-1]) + 50):    # recording may exceed the session
            sl = kr[okr] + o
            ins = (sl >= 0) & (sl < act.size)
            w_ = np.full(sl.size, -1.0)                                     # outside the session = no burst
            w_[ins] = np.where(act[sl[ins]], 1.0, -1.0)
            sc = np.sum((sk[okr] - np.mean(sk[okr])) * w_)
            if sc > best:
                off, best = o, sc
        if mode == "fold":                                      # use every slot of the session in the record
            kk = kr[okr][(kr[okr] + off >= 0) & (kr[okr] + off < act.size)]
        del cpow
    else:
        off = slot_offset(kk, act)
    k_all = np.arange(int(kk.min()), int(kk.max()) + 1)
    tk_all = fit["t0"] + fit["P"] * k_all
    inrec = (tk_all > -L) & (tk_all < y.size)
    sl_all = k_all + off
    is_act = np.array([act[s] if 0 <= s < act.size else False for s in sl_all]) if off is not None \
        else np.ones(k_all.size, bool)
    tk = tk_all[inrec & is_act]                                # bursts actually sent and recorded
    slot_t = tk_all[inrec]; slot_act = is_act[inrec]           # uniform slow-time grid (for Doppler)
    n_id = int((~is_act).sum())
    if p.get("skip") and off is None:
        warnings.append("could not place the recording on the schedule grid; CW-ID slots not identified")
        log("WARNING: " + warnings[-1])
    res_ms = 1e3 * fit["res"][fit["keep"]] / fs
    log(f"time reference: {mode}, {fit['keep'].sum()} bursts fitted, residual RMS "
        f"{np.sqrt(np.mean(res_ms**2)):.3f} ms, clock drift {drift_ppm:+.1f} ppm")

    # ---- 3. blanking mask (True = usable RX sample)
    lead = int(p["ptt_lead_ms"] * 1e-3 * fs) + int(0.010 * fs)
    after = L + int((p["ptt_tail_ms"] + a.guard_ms) * 1e-3 * fs)
    bad = np.zeros(y.size, bool)
    for t in np.round(tk).astype(int):
        bad[max(0, t - lead):max(0, min(y.size, t + after))] = True
    if off is not None and p.get("skip"):                      # CW-ID slots: blank whole slots
        kx = np.arange(int(kk.min()) - 200, int(kk.max()) + 201)
        sx = kx + off
        okx = (sx >= 0) & (sx < act.size)
        for kq in kx[okx][~act[sx[okx]]]:
            t = int(round(fit["t0"] + fit["P"] * kq))
            bad[max(0, t - lead):max(0, min(y.size, t + int(round(fit["P"])) + after))] = True
        log(f"CW identification: {n_id} slots skipped inside the recording")
    # measured mute / TX leak / overload: anything 10 dB away from the RX level, the RX level being
    # read in the middle of the listening windows (works whatever the duty cycle and the rig)
    d = smooth_db(y, fs, 5.0)
    mid = int(0.5 * (after + fit["P"] - lead))
    probe = np.round(tk).astype(int) + mid
    probe = probe[(probe >= 0) & (probe < y.size)]
    rx_db = np.median(d[probe]) if probe.size else np.median(d)
    bad |= dilate(np.abs(d - rx_db) > 10.0, int(a.state_margin_ms * 1e-3 * fs))
    del d
    good = ~bad
    yb = np.where(good, y, 0)

    # ---- 4/5. matched filter on a Doppler grid, normalised per burst and delay
    code_s = L / fs
    step = a.doppler_step_hz or 0.25 / code_s
    nd = int(np.floor(a.doppler_max_hz / step + 1e-9))
    dopp = step * np.arange(-nd, nd + 1)                       # symmetric grid, always contains 0 Hz
    maxd = a.max_delay_ms or (p["period_ms"] - 1e3 * L / fs - p["ptt_lead_ms"] - 10)
    taus = np.arange(int(a.min_delay_ms * 1e-3 * fs), int(maxd * 1e-3 * fs))
    E = xcorr(good.astype(float), np.abs(ref) ** 2).real
    Efull = np.sum(np.abs(ref) ** 2)
    ti = np.round(tk).astype(int)
    idx = ti[:, None] + taus[None, :]
    inside = (idx >= 0) & (idx < y.size)
    idxc = np.clip(idx, 0, y.size - 1)
    W = np.where(inside, E[idxc], 0.0)
    valid = W >= 0.2 * Efull
    n = np.arange(y.size)
    N = valid.sum(0)
    # noise level VERSUS DELAY, from wrong codes: they see the noise exactly like the true code
    # (same shaping and energy) but an echo only at its raw per-sample SNR, so an echo spread over
    # 10-20 ms is not absorbed. This follows e.g. the noise bump after the RX un-mutes.
    sps = int(round(fs / p["chiprate"]))
    wc = pc.wrong_codes(p["code_len"], a.noise_codes + a.control_codes)
    wrefs = [pc.shaped_code(dict(p, fs=fs), chips=ch)[0].astype(complex) for ch in wc]
    # Noise model: power(burst k, delay tau) = nb[k] * mu[tau], estimated from 12 wrong codes that see the
    # noise exactly like the true code but an echo only at its raw per-sample SNR (so a spread or a strong
    # echo is not absorbed). mu follows the noise bump after the RX un-mutes, nb follows QRM / noise that
    # changes during the session.
    Q = np.zeros(valid.shape)
    for wr in wrefs[:a.noise_codes]:
        Q += np.where(valid, np.abs(xcorr(yb, wr)[idxc]) ** 2 / np.maximum(W, 1e-30), 0.0)
    Q /= a.noise_codes
    k_sm = np.ones(2 * sps + 1)                                 # smooth mu over +-1 chip (statistics only)

    def fit_noise(Qc):
        nb_ = np.ones(valid.shape[0])
        for _ in range(3):
            num = np.convolve(np.sum(np.where(valid, Qc / nb_[:, None], 0), 0), k_sm, mode="same")
            den = np.convolve(N.astype(float), k_sm, mode="same")
            mu_ = np.where((N > 0) & (den > 0), num / np.maximum(den, 1e-30), np.nan)
            cnt = valid.sum(1)
            nb_ = np.where(cnt > 0, np.nansum(np.where(valid, Qc / mu_[None, :], np.nan), 1) / np.maximum(cnt, 1),
                           np.nan)
            nb_ = np.where(np.isfinite(nb_) & (nb_ > 0), nb_, np.nanmedian(nb_))
            nb_ /= np.nanmedian(nb_)
        return nb_, mu_

    def stats_(Z_, nb_):
        wgt_ = np.clip(1.0 / nb_, 0.0, 3.0)        # echo power constant, noise not -> weight 1/noise
        S1_ = np.sum(np.where(valid, wgt_[:, None], 0.0), 0)
        S2_ = np.sum(np.where(valid, wgt_[:, None] ** 2, 0.0), 0)
        Zsum_ = np.nansum(Z_ * wgt_[None, :, None], axis=1)        # weighted incoherent sum
        bd = np.argmax(Zsum_, axis=0)
        Zb_ = Zsum_[bd, np.arange(taus.size)]
        S2n_ = np.maximum(S2_, 1e-9)
        infl_ = np.sqrt(1.0 + s_mu2 * np.maximum(S1_, 1e-9) ** 2 / S2n_)   # + noise-estimate uncertainty
        z_ = np.where(S1_ > 0, (Zb_ - S1_) / (np.sqrt(S2n_) * infl_), np.nan)
        return wgt_, S1_, S2_, Zsum_, bd, Zb_, infl_, z_

    s_mu2 = 1.0 / (a.noise_codes * np.maximum(N, 1) * 2.0)     # relative variance of the mu estimate
    nb, mu = fit_noise(Q)
    Rs = []
    for fd in dopp:
        c = xcorr(yb * np.exp(-2j * np.pi * fd / fs * n), ref)
        Rs.append(np.where(valid, np.abs(c[idxc]) ** 2 / np.maximum(W, 1e-30), np.nan))
        if fd == 0:
            c0 = c[idxc]
    Rs = np.stack(Rs)                                          # [doppler, burst, delay], power / W

    def scale_of(nb_, mu_):
        # level calibration true code / wrong codes: median over delays (echoes occupy few delays)
        g_ = np.nanmedian(np.nanmean(Rs[dopp.size // 2] / nb_[:, None], 0) / mu_)
        return g_ * nb_[:, None] * mu_[None, :]

    scale = scale_of(nb, mu)
    Z = Rs / scale[None]
    wgt, S1, S2, Zsum, best_d, Zbest, infl, zscore = stats_(Z, nb)
    # A strong echo leaks into the wrong codes (at its raw per-sample SNR, spread over +-1 code length)
    # and, with fading, would inflate the noise estimate of exactly the bursts where it is strong.
    # Remove that predictable leakage (per burst, from the measured echo power) and refit.
    pk1, _ = signal.find_peaks(np.nan_to_num(zscore), height=20.0, distance=sps)
    if pk1.size:
        Lr = ref.size
        lam = np.mean([np.abs(np.correlate(ref, wr, mode="full")) ** 2 for wr in wrefs[:a.noise_codes]], 0) / Efull ** 2
        Qc = Q.copy()
        for j0 in pk1:
            e = np.where(valid[:, j0], np.maximum(Rs[best_d[j0], :, j0] - scale[:, j0], 0) * W[:, j0], 0.0)
            lag = taus - taus[j0]
            okl = np.abs(lag) < Lr
            Qc[:, okl] -= e[:, None] * lam[lag[okl] + Lr - 1][None, :] / np.maximum(W[:, okl], 1e-30)
        Qc = np.maximum(Qc, 0.05 * Q)
        nb, mu = fit_noise(Qc)
        scale = scale_of(nb, mu)
        Z = Rs / scale[None]
        wgt, S1, S2, Zsum, best_d, Zbest, infl, zscore = stats_(Z, nb)
        log(f"noise model: leakage of {pk1.size} strong echo cell(s) removed before fitting")
    del Rs
    n_delay_indep = max(1.0, (maxd - a.min_delay_ms) * 1e-3 * p["chiprate"])
    Ps_ = fit["P"] / fs
    Mc = int(round(a.coh_s / Ps_)) if a.coh_s else 0
    coh_on = Mc >= 2 and slot_t.size >= 4 * Mc
    pfa_inc = a.pfa / 2 if coh_on else a.pfa                   # two searches share the stated Pfa
    pfa_bin = pfa_inc / (n_delay_indep * dopp.size)
    ok = S1 > 0
    S1n, S2n = np.maximum(S1, 1e-9), np.maximum(S2, 1e-9)
    shape_, theta = S1n ** 2 / S2n, S2n / S1n                   # Gamma with the same mean and variance
    thr = np.where(ok, S1n + (stats.gamma.isf(pfa_bin, shape_) * theta - S1n) * infl, np.inf)
    zthr = np.where(ok, (thr - S1) / (np.sqrt(S2n) * infl), np.nan)
    # built-in control: the same search (Doppler included) with codes that were NOT transmitted
    zctl = []
    for wr in wrefs[a.noise_codes:]:
        best = None
        for fd in dopp:
            cc = xcorr(yb * np.exp(-2j * np.pi * fd / fs * n), wr)
            s_ = np.nansum(np.where(valid, np.abs(cc[idxc]) ** 2 / np.maximum(W, 1e-30) / scale * wgt[:, None],
                                    np.nan), 0)
            best = s_ if best is None else np.maximum(best, s_)
        zctl.append(np.where(ok, (best - S1) / (np.sqrt(S2n) * infl), np.nan))
    zctl = np.array(zctl)
    zctl_max = float(np.nanmax(zctl)) if zctl.size else np.nan
    nb_db = 10 * np.log10(nb)
    log(f"noise vs delay: max/min {10*np.log10(np.nanmax(mu)/np.nanmin(mu)):.1f} dB; noise vs time: bursts "
        f"{np.nanpercentile(nb_db, 5):+.1f} to {np.nanpercentile(nb_db, 95):+.1f} dB (5-95 %), max {np.nanmax(nb_db):+.1f} dB, "
        f"effective bursts {np.nanmax(S1)**2/np.nanmax(S2):.0f}/{int(np.nanmax(N))}; "
        f"wrong-code control ({len(zctl)} codes): max z {zctl_max:.1f}, threshold z {np.nanmin(zthr):.1f}")
    tau_ms = 1e3 * taus / fs

    # ---- 6. detections
    det = []
    above = Zbest > thr
    lab = np.cumsum(np.diff(np.r_[0, above.astype(int)]) == 1) * above
    for r in range(1, lab.max() + 1 if lab.size else 1):
        j = np.flatnonzero(lab == r)
        m = j[np.argmax(Zbest[j])]
        dt = 0.0
        if 0 < m < taus.size - 1:
            a_, b_, c_ = Zbest[m - 1], Zbest[m], Zbest[m + 1]
            dt = 0.5 * (a_ - c_) / (a_ - 2 * b_ + c_ + 1e-30)
        tms = 1e3 * (taus[m] + dt) / fs
        snr = Zbest[m] / S1[m] - 1
        uncal = mode == "edges" and a.tx_latency_ms is None
        widen = UNCAL_MS if uncal else 0.0
        label = next((k + ("?" if uncal else "") for k, (lo, hi) in RTW_BANDS_MS.items()
                      if lo - widen <= tms <= hi + widen), "backscatter/other")
        w_ = np.abs(tau_ms - tms) <= 0.5e3 * j.size / fs + 5.0
        ctl_loc = float(np.nanmax(zctl[:, w_])) if zctl.size else np.nan
        det.append(dict(delay_ms=round(tms, 3), extent_ms=round(1e3 * j.size / fs, 2),
                        control_z_local=round(ctl_loc, 1),
                        # LOCAL comparison: far away, a strong echo leaks into the control codes too
                        above_control=bool(zscore[m] > ctl_loc if zctl.size else True),
                        doppler_hz=round(float(dopp[best_d[m]]), 2), bursts=int(N[m]),
                        z=round(float(zscore[m]), 1),
                        snr_per_burst_db=round(10 * np.log10(snr), 1) if snr > 0 else None,
                        path_km=round(pc.C_KM_S * tms * 1e-3),
                        ground_range_km_if_backscatter=round(pc.C_KM_S * tms * 1e-3 / 2), label=label))
    for d in det:
        log(f"  {d['label']:<18} {d['delay_ms']:8.2f} ms  z={d['z']:6.1f}  "
            f"SNR/burst {d['snr_per_burst_db']} dB  Doppler {d['doppler_hz']:+.2f} Hz  "
            f"control {d['control_z_local']:.1f} -> {'ABOVE control' if d['above_control'] else 'NOT above control'}")
    if not det:
        log(f"  no echo above threshold (Pfa {a.pfa:g} over the whole search)")
    if mode == "edges" and a.tx_latency_ms is None:
        c1 = max((d for d in det if d["label"] == "RTW1?" and d.get("above_control", True)),
                 key=lambda d: d["z"], default=None)
        if c1:
            lat0 = p["ptt_lead_ms"]
            log(f"  IF the {c1['delay_ms']:.1f} ms peak is RTW1 (group delay ~138.5 +-2.5 ms), the TX latency would be "
                f"~{lat0 + c1['delay_ms'] - 138.5:.0f} ms (not applied). Confirm: RTW2 at ~{c1['delay_ms'] + 138.5:.0f} ms "
                f"displayed, or a loop test.")
    # Latency-free check: RTW2 travels the same circle twice, so tau2 - tau1 = one RTW
    # whatever the (unknown) TX latency, and the latency error is 2*tau1' - tau2'.
    r1 = max((d for d in det if d["label"].rstrip("?") == "RTW1"), key=lambda d: d["z"], default=None)
    r2 = max((d for d in det if d["label"].rstrip("?") == "RTW2"), key=lambda d: d["z"], default=None)
    selfcal = None
    if r1 and r2:
        selfcal = dict(rtw_ms=round(r2["delay_ms"] - r1["delay_ms"], 3),
                       timing_error_ms=round(2 * r1["delay_ms"] - r2["delay_ms"], 3))
        log(f"  self-calibration: RTW = tau2 - tau1 = {selfcal['rtw_ms']:.2f} ms; timing error "
            f"{selfcal['timing_error_ms']:+.2f} ms (displayed delays too long if > 0)"
            + (f" -> enter TX latency {(a.tx_latency_ms if a.tx_latency_ms is not None else p['ptt_lead_ms']) + selfcal['timing_error_ms']:.1f} ms"
               if mode == "edges" else ""))

    # ---- 6b. slow drift of a strong echo (edges mode: PTT on the PC clock vs code on the codec clock)
    drift = None
    strong = max((d for d in det if d["z"] >= 30 and d.get("above_control", True)), key=lambda d: d["z"], default=None)
    if strong is not None:
        m0 = int(np.argmin(np.abs(tau_ms - strong["delay_ms"])))
        Zr = Z[best_d[m0]]
        hw = int(3e-3 * fs)
        w0, w1 = max(0, m0 - hw), min(taus.size, m0 + hw + 1)
        T_s = (tk[-1] - tk[0]) / fs
        nbk = int(np.clip(T_s // 20, 0, 20))                 # blocks of >= 20 s, at most 20
        if nbk >= 5:
            edges_ = np.linspace(0, tk.size, nbk + 1).astype(int)
            tb, db, wb = [], [], []
            for i in range(nbk):
                sl_ = slice(edges_[i], edges_[i + 1])
                prof = np.nanmean(Zr[sl_, w0:w1], 0)
                j = int(np.nanargmax(prof)); nbb = edges_[i + 1] - edges_[i]
                if prof[j] - 1 < 5 / np.sqrt(max(nbb, 1)) or not (0 < j < prof.size - 1):
                    continue
                a_, b_, c_ = prof[j - 1], prof[j], prof[j + 1]
                fr = 0.5 * (a_ - c_) / (a_ - 2 * b_ + c_ + 1e-30)
                tb.append(np.mean(tk[sl_]) / fs); db.append(1e3 * (taus[w0 + j] + fr) / fs); wb.append(prof[j] - 1)
            if len(tb) >= 5:
                tb, db, wb = map(np.asarray, (tb, db, wb))
                tm = float(np.average(tb, weights=wb))
                (sl, b0), cov = np.polyfit(tb - tm, db, 1, w=np.sqrt(wb), cov="unscaled")
                res = db - (b0 + sl * (tb - tm))
                sig = np.sqrt(np.sum(wb * res ** 2) / max(1, len(tb) - 2) * cov[0, 0])
                slope = sl * 1e-3                                       # s/s
                total = sl * (tb[-1] - tb[0])
                rf = a.rf_hz or ((a.dial_hz + p["tone"]) if a.dial_hz else None)
                drift = dict(delay_ms=strong["delay_ms"], slope_us_per_s=round(sl * 1e3, 4),
                             sigma_us_per_s=round(sig * 1e3, 4), total_ms=round(total, 3),
                             residual_ms=round(float(np.sqrt(np.mean(res ** 2))), 3), blocks=int(len(tb)),
                             implied_doppler_hz=round(abs(slope) * rf, 1) if rf else None,
                             echo_doppler_hz=strong["doppler_hz"], doppler_step_hz=round(float(step), 2),
                             corrected=bool(a.timing_slope), t_s=tb.tolist(), d_ms=db.tolist())
                log(f"echo drift at {strong['delay_ms']:.1f} ms: {sl*1e3:+.3f} +- {sig*1e3:.3f} us/s, "
                    f"{total:+.2f} ms over {tb[-1]-tb[0]:.0f} s (residual {drift['residual_ms']:.2f} ms, {len(tb)} blocks)")
                if rf:
                    log(f"  a real path change at that rate would give ~{abs(slope)*rf:.1f} Hz of Doppler; the echo is "
                        f"matched at {strong['doppler_hz']:+.2f} Hz (grid step {step:.2f} Hz)"
                        + (" -> INSTRUMENTAL timing drift" if abs(slope) * rf > 2 * step else ""))
                signif = abs(total) > 0.15 and abs(sl) > 4 * sig
                instrumental_ok = (not rf) or abs(slope) * rf > 2 * step
                if (signif and mode == "edges" and not a.timing_slope and a.drift_fix in ("auto", True)
                        and instrumental_ok):
                    log("  -> treated as a TIMING drift (PTT edges vs audio code clock); re-analysing with "
                        "corrected burst times (shifts RTW1 and RTW2 alike)")
                    kw2 = dict(kw, timing_slope=a.timing_slope + slope, timing_tm_s=tm, drift_fix=False)
                    r2_ = _analyze(wav, schedule, log=log, **kw2)
                    r2_["drift_before"] = drift
                    return r2_
                if signif and mode != "edges":
                    log("  (not corrected: the time reference is the direct signal, so this is a real delay change)")

    # ---- 6b'. strength of the main echo versus time (after any timing-drift correction)
    strength = None
    main_ = r1 or max((d for d in det if d.get("above_control", True)), key=lambda d: d["z"], default=None)
    if main_ is not None and tk.size >= 5:
        m0 = int(np.argmin(np.abs(tau_ms - main_["delay_ms"])))
        strength = echo_strength(Z[best_d[m0]], scale, W, valid, tk / fs, tau_ms, m0, a.block_s,
                                 Efull, L, fs, p["chiprate"])
        utc0 = utc_from_name(wav)
        okb = strength["ok"]
        strength.update(label=main_["label"], echo_ms=main_["delay_ms"], utc0=utc0, summary=None)
        if okb.any():
            v = 10 * np.log10(strength["snr"][okb]); e_ = strength["echo_dbfs"][okb]; n_ = strength["noise_dbfs"][okb]
            strength["summary"] = dict(
                label=main_["label"], delay_ms=main_["delay_ms"], block_s=a.block_s,
                recording_start_utc=utc0.isoformat() + "Z" if utc0 else None,
                blocks=int(np.isfinite(strength["snr"]).sum()), blocks_with_echo=int(okb.sum()),
                snr_db_min=round(float(v.min()), 1), snr_db_median=round(float(np.median(v)), 1),
                snr_db_max=round(float(v.max()), 1), echo_level_range_db=round(float(np.ptp(e_)), 1),
                noise_level_range_db=round(float(np.ptp(n_)), 1))
            s_ = strength["summary"]
            log(f"strength of {s_['label']} per {a.block_s:g} s block: SNR/burst {s_['snr_db_min']:+.1f} / "
                f"{s_['snr_db_median']:+.1f} / {s_['snr_db_max']:+.1f} dB (min/median/max), echo seen in "
                f"{s_['blocks_with_echo']}/{s_['blocks']} blocks; echo level varies by {s_['echo_level_range_db']:.1f} dB, "
                f"noise by {s_['noise_level_range_db']:.1f} dB" + ("" if utc0 else " (no UTC start in the file name)"))

    # ---- 6c. coherent search: FFT over Mc slots (a few s) per delay, then incoherent over blocks
    coh = None
    if coh_on:
        zb_ = c0 * np.exp(2j * np.pi * a.offset_hz * tk / fs)[:, None]
        zb_ = np.where(valid, zb_ / np.sqrt(np.maximum(W, 1e-30) * scale), 0)   # CN(0,1) under noise
        zg = np.zeros((slot_t.size, taus.size), complex); zg[slot_act] = zb_
        vg_ = np.zeros((slot_t.size, taus.size)); vg_[slot_act] = valid
        nbc = slot_t.size // Mc
        nfft = 2 * Mc                                           # 2x zero padding: <1 dB scalloping
        G = np.zeros((nfft, taus.size)); Bc = np.zeros(taus.size)
        for i in range(nbc):
            blk = zg[i * Mc:(i + 1) * Mc]; nv = vg_[i * Mc:(i + 1) * Mc].sum(0)
            okb = nv >= 0.5 * Mc
            F = np.abs(np.fft.fft(blk, n=nfft, axis=0)) ** 2 / np.maximum(nv, 1)
            G += np.where(okb[None, :], F, 0); Bc += okb
        Gb = G.max(0); kbest = G.argmax(0)
        Bn = np.maximum(Bc, 1)
        pfa_c = a.pfa / 2 / (n_delay_indep * nfft)             # Bonferroni over delays and FFT bins
        thr_c = stats.gamma.isf(pfa_c, Bn)
        zcoh = np.where(Bc > 0, (Gb - Bc) / np.sqrt(Bn), np.nan)
        zcoh_thr = np.where(Bc > 0, (thr_c - Bc) / np.sqrt(Bn), np.nan)
        fgrid = np.fft.fftfreq(nfft, d=Ps_)
        cdet = []
        ab = Gb > thr_c
        labc = np.cumsum(np.diff(np.r_[0, ab.astype(int)]) == 1) * ab
        for r_ in range(1, labc.max() + 1 if labc.size else 1):
            j = np.flatnonzero(labc == r_); m = j[np.argmax(Gb[j])]
            cdet.append(dict(delay_ms=round(float(tau_ms[m]), 3), z=round(float(zcoh[m]), 1),
                             doppler_hz=round(float(fgrid[kbest[m]]), 3)))
        # range sidelobes of a much stronger coherent echo (aperiodic code autocorrelation) are not echoes
        acf2c = code_acf2(ref); hc = acf2c.size // 2
        for d_ in cdet:
            for e_ in cdet:
                lag = int(round((d_["delay_ms"] - e_["delay_ms"]) * 1e-3 * fs))
                if e_["z"] > d_["z"] and 0 < abs(lag) <= hc:
                    pred = e_["z"] * max(acf2c[hc + lag - 2:hc + lag + 3].max(), 1e-4)
                    if d_["z"] <= 3 * pred + 3:
                        d_["sidelobe_of_ms"] = e_["delay_ms"]
        coh = dict(M=Mc, cit_s=round(Mc * Ps_, 2), blocks=int(nbc), z=zcoh, zthr=zcoh_thr, detections=cdet,
                   res_hz=round(1 / (Mc * Ps_), 3))
        log(f"coherent search: {Mc} bursts ({Mc*Ps_:.1f} s) x {nbc} blocks, Doppler +-{0.5/Ps_:.2f} Hz; "
            f"{len(cdet)} detection(s)" + "".join(f"\n    coherent {d_['delay_ms']:8.2f} ms  z={d_['z']:6.1f}  "
                                                    f"Doppler {d_['doppler_hz']:+.3f} Hz"
                                                    + (f"  (range sidelobe of {d_['sidelobe_of_ms']:.1f} ms)"
                                                       if d_.get("sidelobe_of_ms") else "") for d_ in cdet))

    # ---- 6d. RTW2 window (latency-free: tau2 - tau1 = one RTW, 134-143 ms) and upper limit
    rtw2 = None
    if r1 is not None and r1["z"] >= 20:
        lo2, hi2 = r1["delay_ms"] + 134.0, r1["delay_ms"] + 143.0
        wv = (tau_ms >= lo2) & (tau_ms <= hi2) & (S1 > 0)
        if wv.any():
            snr1 = 10 ** (r1["snr_per_burst_db"] / 10) if r1["snr_per_burst_db"] is not None else None
            ul = np.nanmax((Zbest[wv] - S1[wv] + 1.645 * np.sqrt(S2[wv]) * infl[wv]) / S1[wv])
            ul = max(ul, float(np.nanmin(1.645 * np.sqrt(S2[wv]) / S1[wv])))
            zmax = float(np.nanmax(zscore[wv]))
            czmax = float(np.nanmax(coh["z"][wv])) if coh else None
            rtw2 = dict(window_ms=(round(lo2, 1), round(hi2, 1)), z_max=round(zmax, 1),
                        z_threshold=round(float(np.nanmin(zthr[wv])), 1),
                        coherent_z_max=round(czmax, 1) if czmax is not None else None,
                        ul_snr_per_burst_db=round(10 * np.log10(ul), 1),
                        ul_rel_rtw1_db=round(10 * np.log10(ul / snr1), 1) if snr1 else None,
                        detected=r2 is not None,
                        coherent_detected=[d_["delay_ms"] for d_ in (coh["detections"] if coh else [])
                                           if lo2 <= d_["delay_ms"] <= hi2 and not d_.get("sidelobe_of_ms")])
            r2c = rtw2["coherent_detected"]
            log(f"RTW2 window {lo2:.1f}-{hi2:.1f} ms (= RTW1 + 134..143 ms, latency-free): "
                + (f"RTW2 DETECTED at {r2['delay_ms']:.2f} ms" if r2 else
                   f"RTW2 DETECTED by the coherent search at {r2c[0]:.2f} ms (incoherent max z {zmax:.1f})" if r2c else
                   f"no RTW2; max z {zmax:.1f} (threshold {rtw2['z_threshold']:.1f})"
                   + (f", coherent max z {czmax:.1f}" if czmax is not None else "")
                   + f"; 95 % upper limit {rtw2['ul_snr_per_burst_db']:+.1f} dB/burst"
                   + (f" = {rtw2['ul_rel_rtw1_db']:+.1f} dB relative to RTW1" if snr1 else "")))

    # delay-time map (best Doppler row), in blocks
    nb = max(1, int(round(a.block_s / (p["period_ms"] * 1e-3))))
    Zb = Z[np.argmax(Zsum.max(1))]
    nblk = Zb.shape[0] // nb
    Hz, t_blk = None, None
    if nblk >= 1:
        H = np.array([np.nansum(Zb[i * nb:(i + 1) * nb], 0) for i in range(nblk)])
        Nn = np.array([valid[i * nb:(i + 1) * nb].sum(0) for i in range(nblk)])
        Hz = np.where(Nn > 0, (H - Nn) / np.sqrt(np.maximum(Nn, 1)), np.nan)
        t_blk = tk[:nblk * nb:nb] / fs

    # ---- 7. coherent slow-time processing (range-Doppler), e.g. sea-surface Bragg lines
    rd = None
    if a.cit_s and a.cit_s > 0:
        Ps = fit["P"] / fs
        M = int(round(a.cit_s / Ps))
        if slot_t.size >= M >= 16:
            # remove the sub-carrier phase that restarts at every burst (exact float burst times)
            zb = c0 * np.exp(2j * np.pi * a.offset_hz * tk / fs)[:, None]
            zb = np.where(valid, zb / np.sqrt(np.maximum(W, 1e-30) * scale), 0)   # CN(0,1) under noise
            # back onto the uniform slot grid: CW-ID slots are zeros (gap) in slow time
            zc = np.zeros((slot_t.size, zb.shape[1]), complex)
            zc[slot_act] = zb
            vg = np.zeros((slot_t.size, zb.shape[1]), float)
            vg[slot_act] = valid
            win = np.hanning(M)[:, None]
            nblk_c = slot_t.size // M
            acc = 0
            for i in range(nblk_c):
                F = np.fft.fftshift(np.fft.fft(zc[i * M:(i + 1) * M] * win, axis=0), axes=0)
                acc = acc + np.abs(F) ** 2 / np.maximum(np.sum(win ** 2 * vg[i * M:(i + 1) * M], 0), 1e-9)
            S = acc / nblk_c                                       # mean 1 under noise
            fdop = np.fft.fftshift(np.fft.fftfreq(M, d=Ps))
            dec = max(1, int(round(fs / p["chiprate"] / 2)))       # 2 delay cells per chip
            S = S[:, ::dec]; td = tau_ms[::dec]
            rf = a.rf_hz or ((a.dial_hz + p["tone"]) if a.dial_hz else None)
            fb = np.sqrt(9.80665 * rf / (np.pi * 299792458.0)) if rf else None
            # delay window: strongest Doppler-integrated excess power
            excess = np.nansum(S - 1, axis=0)
            # delay window = the contiguous cells around the peak holding >= half its excess power:
            # one or two cells for a point echo (RTW), several ms for spread sea clutter. (A fixed 4 ms
            # window diluted a point echo by ~7 dB.)
            j = int(np.nanargmax(excess))
            lo_, hi_ = j, j
            while lo_ > 0 and excess[lo_ - 1] >= 0.5 * excess[j]:
                lo_ -= 1
            while hi_ < excess.size - 1 and excess[hi_ + 1] >= 0.5 * excess[j]:
                hi_ += 1
            sl = slice(lo_, hi_ + 1)
            spec = S[:, sl].mean(1)
            rd = dict(S=S, delay_ms=td, doppler_hz=fdop, cit_s=M * Ps, blocks=nblk_c, bragg_hz=fb, rf_hz=rf,
                      window_ms=(float(td[sl][0]), float(td[sl][-1])), spectrum=spec,
                      res_hz=1.0 / (M * Ps), prf=1.0 / Ps)
            log(f"range-Doppler: CIT {M * Ps:.1f} s ({M} bursts) x {nblk_c} blocks, resolution "
                f"{1/(M*Ps):.3f} Hz, unambiguous +-{0.5/Ps:.2f} Hz"
                + (f", Bragg +-{fb:.3f} Hz at {rf/1e6:.3f} MHz" if fb else ""))
            pk = np.argsort(spec)[::-1][:2]
            log(f"  strongest Doppler lines in {td[sl][0]:.1f}-{td[sl][-1]:.1f} ms: "
                + ", ".join(f"{fdop[i]:+.3f} Hz ({10*np.log10(spec[i]):.1f} dB/noise)" for i in sorted(pk)))
        else:
            log(f"range-Doppler skipped: need at least one CIT of {a.cit_s:g} s (>= 16 bursts)")

    # burst-synchronous average of |y| (what one burst period "looks like")
    per = int(round(fit["P"]))
    seg = np.array([np.abs(y[t - lead:t - lead + per]) ** 2 for t in ti if t - lead >= 0 and t - lead + per <= y.size])
    burst_avg = (1e3 * (np.arange(per) - lead) / fs, 10 * np.log10(seg.mean(0) + 1e-30)) if len(seg) else None

    return dict(file=os.path.basename(wav), schedule=p, fs=fs, tref=mode, fit=fit, drift_ppm=drift_ppm,
                res_ms=res_ms, tk=tk, tau_ms=tau_ms, zscore=zscore, zthr=zthr, N=N, best_doppler=dopp[best_d],
                doppler_grid=dopp, detections=det, heat=Hz, heat_t=t_blk, block_s=a.block_s,
                envelope=(env_t, env_db), spectrum=spectrum, offset_hz=a.offset_hz, pfa=a.pfa,
                burst_avg=burst_avg, warnings=warnings, zctl=zctl, zctl_max=zctl_max, noise_db=10 * np.log10(mu / np.nanmedian(mu)), burst_noise_db=nb_db,
                uncalibrated=(mode == "edges" and a.tx_latency_ms is None), period_s=fit["P"] / fs, selfcal=selfcal, rd=rd,
                drift=drift, strength=strength, coherent=coh, rtw2=rtw2, timing_slope=a.timing_slope)


# ---------------------------------------------------------------- plotting (shared with the GUI)
def _range_axis(ax, which="x"):
    f = (lambda t: pc.C_KM_S * t * 1e-3 / 2, lambda r: 2e3 * r / pc.C_KM_S)
    sec = ax.secondary_xaxis("top", functions=f) if which == "x" else ax.secondary_yaxis("right", functions=f)
    (sec.set_xlabel if which == "x" else sec.set_ylabel)("Backscatter ground range ≈ c·τ/2 (km)")


UNCAL_MS = 40.0   # edges mode without latency: displayed delays uncertain by about +-this (sign unknown)


def uncal_note(ax, r):
    if r.get("uncalibrated"):
        ax.text(0.5, 0.02, f"EDGES TIMING, TX LATENCY NOT ENTERED: displayed delays may be wrong by up to "
                f"±{UNCAL_MS:.0f} ms (too long OR too short).\nRTW bands widened ±{UNCAL_MS:.0f} ms (hatched); "
                "km axis indicative only. Calibrate: loop test or RTW1 + RTW2.",
                transform=ax.transAxes, ha="center", va="bottom", fontsize=8, color="white",
                bbox=dict(facecolor="tab:red", alpha=0.6, edgecolor="none"))


def plot_profile(ax, r):
    t = r["tau_ms"]
    zc = r.get("zctl")
    if zc is not None and len(zc):
        for i, z in enumerate(zc):
            ax.plot(t, z, lw=0.5, color="0.65", alpha=0.5,
                    label=f"control: {len(zc)} codes NOT transmitted" if i == 0 else None)
    ax.plot(t, r["zscore"], lw=0.8, color="tab:blue", label=f"integrated, {int(np.nanmax(r['N']))} bursts")
    co = r.get("coherent")
    if co is not None:
        ax.plot(t, co["z"], lw=0.7, color="tab:orange", alpha=0.8,
                label=f"coherent {co['cit_s']:.0f} s x {co['blocks']} (Doppler searched)")
        ax.plot(t, co["zthr"], ":", lw=1, color="tab:orange")
    ax.plot(t, r["zthr"], "--", lw=1, color="tab:red",
            label=f"threshold (Pfa {r['pfa']:g} total" + (", shared by both searches)" if co is not None else ")"))
    w2 = r.get("rtw2")
    if w2:
        ax.axvspan(*w2["window_ms"], color="tab:purple", alpha=0.12)
        ax.text(w2["window_ms"][0], 0.88, "RTW1+RTW" + ("" if (w2["detected"] or w2.get("coherent_detected")) else
                f"\nUL {w2['ul_rel_rtw1_db']:+.0f} dB" if w2["ul_rel_rtw1_db"] is not None else ""),
                fontsize=7, color="tab:purple", transform=ax.get_xaxis_transform(), va="top")
    if r.get("timing_slope"):
        ax.text(0.01, 0.92, f"timing drift corrected: {r['timing_slope'] * 1e6:+.3f} us/s (measured on the strong echo)",
                transform=ax.transAxes, fontsize=7, va="top", color="tab:green")
    for k, (lo, hi) in RTW_BANDS_MS.items():
        if lo < t[-1]:
            ax.axvspan(lo, hi, color="tab:green", alpha=0.15)
            if r.get("uncalibrated"):
                for x0, x1 in ((lo - UNCAL_MS, lo), (hi, hi + UNCAL_MS)):
                    ax.axvspan(x0, x1, facecolor="none", edgecolor="tab:green", hatch="//", alpha=0.5, lw=0)
            ax.text(lo, 0.95, k, fontsize=8, transform=ax.get_xaxis_transform(), va="top")
    dets = sorted(r["detections"], key=lambda d: -d["z"])
    shown = []
    for d in dets:                                  # label the strongest, well separated peaks only
        ok = d.get("above_control", True)
        if ok and len(shown) < 8 and all(abs(d["delay_ms"] - s) > 6 for s in shown):
            shown.append(d["delay_ms"])
            ax.annotate(f"{d['delay_ms']:.1f} ms", (d["delay_ms"], d["z"]), textcoords="offset points",
                        xytext=(4, 4), fontsize=8)
        else:
            ax.plot(d["delay_ms"], d["z"], "v", ms=3, color="0.4" if ok else "0.7")
    # a very strong echo (e.g. RTW1) would squash everything else: clip the y axis and say so
    z = np.asarray(r["zscore"], float)
    if np.isfinite(z).any():
        i0 = int(np.nanargmax(z))
        rest = np.where(np.abs(t - t[i0]) > 5, z, np.nan)
        z2 = max(np.nanmax(rest) if np.isfinite(rest).any() else 0, np.nanmax(r["zthr"]))
        if z[i0] > 4 * max(z2, 5):
            top = max(20.0, 2.5 * z2)
            ax.set_ylim(top=top)
            ax.annotate(f"{t[i0]:.1f} ms: z = {z[i0]:.0f} (clipped)", (t[i0], top), textcoords="offset points",
                        xytext=(4, -12), fontsize=8, color="tab:blue")
    if len(dets) > len(shown):
        ax.text(0.01, 0.98, f"{len(dets)} detections, {len(shown)} labelled (strongest above control); "
                "all in the log / CSV", transform=ax.transAxes, fontsize=7, va="top")
    ax.set_xlabel("Delay after burst start (ms)" + (f"  [UNCALIBRATED: ±{UNCAL_MS:.0f} ms]"
                                                    if r.get("uncalibrated") else ""))
    ax.set_ylabel("z-score (noise normalised per delay)")
    uncal_note(ax, r)
    ax.legend(loc="upper right", fontsize=8); ax.set_xlim(t[0], t[-1])
    _range_axis(ax)


def plot_heat(ax, r, fig=None):
    if r["heat"] is None:
        ax.text(0.5, 0.5, "recording too short for blocks", ha="center", transform=ax.transAxes); return
    t0, t1 = r["heat_t"][0], r["heat_t"][-1] + r["block_s"]
    im = ax.imshow(r["heat"].T, aspect="auto", origin="lower", vmin=0, vmax=6, cmap="viridis",
                   extent=[t0, t1, r["tau_ms"][0], r["tau_ms"][-1]])
    if fig is not None:
        fig.colorbar(im, ax=ax, label=f"z-score per {r['block_s']:g} s block")
    ax.set_xlabel("Recording time (s)"); ax.set_ylabel("Delay (ms)" + (f" [uncal. ±{UNCAL_MS:.0f}]" if r.get("uncalibrated") else ""))
    uncal_note(ax, r)


def plot_strength(fig, r):
    """Echo strength versus time: SNR per burst (top), echo and noise levels apart (bottom)."""
    s = r.get("strength")
    if s is None:
        fig.subplots().text(0.5, 0.5, "no echo detected: no strength to plot", ha="center"); return
    a1, a2 = fig.subplots(2, 1, sharex=True, gridspec_kw=dict(height_ratios=[1.6, 1]))
    u0 = s["utc0"]
    tx = (lambda t: [u0 + datetime.timedelta(seconds=float(v)) for v in t]) if u0 else (lambda t: t)
    db = lambda v: 10 * np.log10(np.where(v > 0, v, np.nan))
    b = np.asarray(s["burst_snr"])
    vis = np.isfinite(b) & (b > 0.1)
    a1.plot(tx(s["burst_t_s"][vis]), db(b[vis]), ".", ms=2, color="0.6", alpha=0.6,
            label="single bursts (only those above -10 dB)")
    have, ok = np.isfinite(s["snr"]), s["ok"]
    t = np.where(have, s["t_s"], s["burst_t_s"][0] + (np.arange(ok.size) + 0.5) * s["block_s"])
    y = np.where(ok, db(s["snr"]), np.nan)                     # NaN = gap in the line
    lo, hi = db(s["snr"] - s["sigma"]), db(s["snr"] + s["sigma"])
    a1.plot(tx(t), y, "-", lw=1.2, color="tab:blue")
    a1.errorbar(tx(t[ok]), y[ok], yerr=[(y - lo)[ok], (hi - y)[ok]], fmt="o", ms=4, lw=1, color="tab:blue",
                label=f"mean of {s['block_s']:g} s blocks (bars: noise only, 1 sigma)")
    no = have & ~ok
    if no.any():
        a1.plot(tx(t[no]), db(np.maximum(s["snr"], 0) + 1.645 * s["sigma"])[no], "v", mfc="none", color="tab:red",
                label="not seen in this block: 95 % upper limit")
    a1.set_ylabel("SNR per burst after decoding (dB)")
    a1.set_title(f"{r['file']}  |  {s['label']} at {s['echo_ms']:.1f} ms", fontsize=10)
    a1.legend(fontsize=8, loc="lower right"); a1.grid(alpha=0.3)
    a2.plot(tx(t), s["echo_dbfs"], "o-", ms=3, lw=1.2, color="tab:blue", label="echo")
    a2.plot(tx(t), s["noise_dbfs"], "s-", ms=3, lw=1.2, color="tab:orange",
            label=f"noise in {r['schedule']['chiprate']:g} Hz")
    a2.set_ylabel("level at the IQ input\n(dB re full scale)")
    a2.legend(fontsize=8); a2.grid(alpha=0.3)
    if u0:
        import matplotlib.dates as md
        loc = md.AutoDateLocator()
        a2.xaxis.set_major_locator(loc)
        a2.xaxis.set_major_formatter(md.DateFormatter("%H:%M:%S" if s["burst_t_s"][-1] < 400 else "%H:%M"))
        if s["burst_t_s"][-1] < 3600:
            a2.xaxis.set_minor_locator(md.MinuteLocator())
        a2.set_xlabel(f"UTC, {u0:%d %b %Y}")
    else:
        a2.set_xlabel("Recording time (s)  [no UTC start time in the file name]")


def plot_rd(fig, r):
    rd = r.get("rd")
    if rd is None:
        ax = fig.subplots(); ax.text(0.5, 0.5, "Range-Doppler: set a CIT (s) > 0 (sea preset)", ha="center",
                                     transform=ax.transAxes); return
    a1, a2 = fig.subplots(1, 2, gridspec_kw=dict(width_ratios=[1.6, 1]))
    D = 10 * np.log10(np.maximum(rd["S"], 1e-3))
    im = a1.imshow(D.T, aspect="auto", origin="lower", cmap="viridis", vmin=0, vmax=max(10, np.nanpercentile(D, 99.9)),
                   extent=[rd["doppler_hz"][0], rd["doppler_hz"][-1], rd["delay_ms"][0], rd["delay_ms"][-1]])
    fig.colorbar(im, ax=a1, label="dB above noise", pad=0.18)
    a1.axhspan(*rd["window_ms"], color="w", alpha=0.15)
    a1.set_xlabel("Doppler (Hz)"); a1.set_ylabel("Delay (ms)" + (f" [uncal. ±{UNCAL_MS:.0f}]" if r.get("uncalibrated") else ""))
    uncal_note(a1, r)
    a1.set_title(f"Range-Doppler, CIT {rd['cit_s']:.1f} s x {rd['blocks']}", fontsize=9)
    sec = a1.secondary_yaxis("right", functions=(lambda t: pc.C_KM_S * t * 1e-3 / 2, lambda x: 2e3 * x / pc.C_KM_S))
    sec.set_ylabel("ground range ≈ c·τ/2 (km)")
    a2.plot(rd["doppler_hz"], 10 * np.log10(np.maximum(rd["spectrum"], 1e-3)), lw=0.9)
    if rd["bragg_hz"]:
        for sgn in (-1, 1):
            a2.axvline(sgn * rd["bragg_hz"], color="tab:red", ls="--", lw=0.8)
        a2.text(0.02, 0.97, f"red: ±Bragg {rd['bragg_hz']:.3f} Hz\n(pair spacing is what matters:\nionosphere shifts both)",
                transform=a2.transAxes, fontsize=7, va="top")
    a2.set_xlabel("Doppler (Hz)"); a2.set_ylabel("dB above noise")
    a2.set_title(f"Spectrum, delays {rd['window_ms'][0]:.1f}-{rd['window_ms'][1]:.1f} ms", fontsize=9)


def plot_timing(ax, r, fig=None):
    d0, d1 = r.get("drift_before"), r.get("drift")
    if fig is not None and (d0 or d1):
        fig.delaxes(ax)
        ax, a2 = fig.subplots(1, 2)
    f = r["fit"]
    ax.plot(f["k"][f["keep"]], r["res_ms"], ".", ms=3)
    ax.set_xlabel("burst index"); ax.set_ylabel("timing residual (ms)")
    ax.set_title(f"burst timing fit ({r['tref']}), drift {r['drift_ppm']:+.1f} ppm", fontsize=9)
    if fig is not None and (d0 or d1):
        for d, lab, mk in ((d0, "before correction", "o"), (d1, "after" if d0 else "measured", "s")):
            if d:
                a2.plot(d["t_s"], d["d_ms"], mk, ms=4, mfc="none",
                        label=f"{lab}: {d['slope_us_per_s']:+.3f} us/s, {d['total_ms']:+.2f} ms")
        a2.set_xlabel("recording time (s)"); a2.set_ylabel("echo delay (ms)")
        a2.set_title(f"strong echo delay per block ({(d0 or d1)['delay_ms']:.1f} ms)", fontsize=9)
        a2.legend(fontsize=8)


def write_outputs(r, out, dark=False):
    with np.errstate(all="ignore"), warnings_mod.catch_warnings():
        warnings_mod.simplefilter("ignore", RuntimeWarning)
        return _write_outputs(r, out, dark)


def _strip(d):
    return None if d is None else {k: v for k, v in d.items() if k not in ("t_s", "d_ms")}


def _write_outputs(r, out, dark=False):
    import csv
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    det = r["detections"]
    with open(out + "_detections.csv", "w", newline="") as f:
        cols = ["label", "delay_ms", "extent_ms", "doppler_hz", "z", "snr_per_burst_db", "bursts",
                "path_km", "ground_range_km_if_backscatter", "control_z_local", "above_control"]
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader()
        for d in det:
            w.writerow({k: d[k] for k in cols})
    np.savetxt(out + "_profile.csv", np.c_[r["tau_ms"], r["zscore"], r["zthr"], r["N"], r["best_doppler"],
                                           r["noise_db"], np.nanmax(r["zctl"], 0) if len(r["zctl"]) else r["zthr"] * np.nan],
               delimiter=",", header="delay_ms,zscore,threshold_z,bursts,best_doppler_hz,noise_rel_db,control_max_z",
               comments="", fmt="%.4f")
    s = r.get("strength")
    if s is not None:
        db = lambda v: f"{10 * np.log10(v):.2f}" if v > 0 else ""
        num = lambda v, n: f"{v:.{n}f}" if np.isfinite(v) else ""
        with open(out + "_strength.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time_s", "utc", "bursts", "echo_seen", "snr_per_burst_db", "snr_minus_1sigma_db",
                        "snr_plus_1sigma_db", "upper_limit_95_db", "echo_dbfs", "noise_dbfs", "delay_ms"])
            for i in np.flatnonzero(np.isfinite(s["snr"])):
                v, e, seen = s["snr"][i], s["sigma"][i], bool(s["ok"][i])
                utc = (s["utc0"] + datetime.timedelta(seconds=float(s["t_s"][i]))).strftime("%Y-%m-%dT%H:%M:%SZ") \
                    if s["utc0"] else ""
                w.writerow([f"{s['t_s'][i]:.1f}", utc, s["bursts"][i], seen]
                           + ([db(v), db(v - e), db(v + e), ""] if seen else ["", "", "", db(max(v, 0) + 1.645 * e)])
                           + [num(s["echo_dbfs"][i], 2), num(s["noise_dbfs"][i], 2), num(s["delay_ms"][i], 3)])
    rep = dict(file=r["file"], tref=r["tref"], bursts_fitted=int(r["fit"]["keep"].sum()),
               timing_residual_rms_ms=float(np.sqrt(np.mean(r["res_ms"] ** 2))), clock_drift_ppm=r["drift_ppm"],
               offset_hz=r["offset_hz"], doppler_grid_hz=r["doppler_grid"].tolist(), pfa=r["pfa"],
               detections=det, warnings=r["warnings"], control_max_z=r["zctl_max"],
               timing_uncalibrated=r["uncalibrated"],
               timing_drift_corrected_us_per_s=round(1e6 * r.get("timing_slope", 0.0), 4),
               drift_before_correction=_strip(r.get("drift_before")), drift=_strip(r.get("drift")),
               rtw2=r.get("rtw2"), strength=s["summary"] if s else None,
               coherent=None if not r.get("coherent") else {k: v for k, v in r["coherent"].items() if k not in ("z", "zthr")}, self_calibration=r.get("selfcal"),
               schedule=r["schedule"])
    with open(out + "_report.json", "w") as f:
        json.dump(rep, f, indent=2)
    import matplotlib.style
    from matplotlib.figure import Figure        # no pyplot: safe inside the Tk GUI too
    with matplotlib.style.context("dark_background" if dark else "default"):
        fig = Figure(figsize=(11, 8))
        ax = fig.subplots(2, 1, gridspec_kw=dict(height_ratios=[1, 1.2]))
        plot_profile(ax[0], r)
        ax[0].set_title(f"{r['file']}  |  time ref: {r['tref']}, drift {r['drift_ppm']:+.1f} ppm", fontsize=10)
        plot_heat(ax[1], r, fig)
        fig.tight_layout(); fig.savefig(out + "_echoes.png", dpi=150)
        fig = Figure(figsize=(11, 3.5)); plot_timing(fig.subplots(), r, fig)
        fig.tight_layout(); fig.savefig(out + "_timing.png", dpi=120)
        if s is not None:
            fig = Figure(figsize=(11, 6.5)); plot_strength(fig, r)
            fig.tight_layout(); fig.savefig(out + "_strength.png", dpi=150)
        if r.get("rd") is not None:
            fig = Figure(figsize=(12, 5)); plot_rd(fig, r)
            fig.tight_layout(); fig.savefig(out + "_rangedoppler.png", dpi=130)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wav")
    ap.add_argument("--schedule", required=True, help=".json written by make_bursts.py")
    ap.add_argument("--offset_hz", type=float, help="PRN sub-carrier in the IQ baseband (= dial + tone - LO, USB)")
    ap.add_argument("--dial_hz", type=float); ap.add_argument("--lo_hz", type=float)
    ap.add_argument("--swap_iq", action="store_true")
    ap.add_argument("--tref", choices=["auto", "tx", "edges", "fold"], default="auto",
                    help="fold = weak direct signal without mute (remote SDR such as a KiwiSDR)")
    ap.add_argument("--tx_latency_ms", type=float, help="edges mode: code start minus mute-hole start (calibrate once!)")
    ap.add_argument("--guard_ms", type=float, default=25.0, help="RX recovery after PTT release")
    ap.add_argument("--state_margin_ms", type=float, default=5.0, help="extra blanking around measured mute/overload")
    ap.add_argument("--min_delay_ms", type=float, default=2.0)
    ap.add_argument("--max_delay_ms", type=float, help="default: period - burst - lead")
    ap.add_argument("--doppler_max_hz", type=float, default=4.0)
    ap.add_argument("--doppler_step_hz", type=float, help="default 0.25/code duration")
    ap.add_argument("--pfa", type=float, default=1e-3, help="false-alarm prob. over the whole search")
    ap.add_argument("--block_s", type=float, default=20.0, help="integration per column of the delay-time map")
    ap.add_argument("--cit_s", type=float, default=0.0,
                    help="coherent integration time for range-Doppler (e.g. 51.2 with the sea preset); 0 = off")
    ap.add_argument("--rf_hz", type=float, help="RF carrier for the Bragg marks (default dial + tone)")
    ap.add_argument("--coh_s", type=float, default=4.0,
                    help="coherent search: FFT over this many seconds per delay (0 = off)")
    ap.add_argument("--no_drift_fix", action="store_true",
                    help="do not correct the PTT/audio timing drift measured on a strong echo")
    ap.add_argument("--out", help="output prefix (default: wav name)")
    ap.add_argument("--dark", action="store_true")
    a = vars(ap.parse_args())
    wav, sched, out, dark = a.pop("wav"), a.pop("schedule"), a.pop("out"), a.pop("dark")
    a["drift_fix"] = False if a.pop("no_drift_fix") else "auto"
    try:
        r = analyze(wav, sched, **a)
    except AnalysisError as e:
        sys.exit(str(e))
    out = out or os.path.splitext(wav)[0]
    write_outputs(r, out, dark)
    print(f"outputs: {out}_echoes.png, _timing.png, _detections.csv, _profile.csv, _report.json"
          + (", _strength.png, _strength.csv" if r.get("strength") else ""))


if __name__ == "__main__":
    main()
