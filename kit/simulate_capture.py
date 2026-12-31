#!/usr/bin/env python3
"""Make a synthetic HDSDR-style IQ recording of a half-duplex PRN session, to test the
analyzer before going on air (and to show students what each impairment does).

Modelled: unknown recording start, sound-card vs SDR clock drift, PTT/CAT jitter, RX mute
(or TX leakage) during transmit, sub-carrier offset in the IQ baseband, echoes with delay,
delay spread, Doppler and slow Rayleigh fading.

  python simulate_capture.py --schedule rtw.json --out sim_RF.wav \
     --echo 138.4,-22,0.7,0.5 --echo 277.3,-28,1.2,0.8 --echo 45,-16,0.3,4
  (each --echo = delay_ms, SNR_dB in 3 kHz, Doppler_Hz, delay spread_ms)
"""
import argparse, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prn_common as pc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--schedule", required=True); ap.add_argument("--out", default="sim_RF.wav")
    ap.add_argument("--fs", type=int, default=48000); ap.add_argument("--offset_hz", type=float, default=-4500.0)
    ap.add_argument("--echo", action="append", default=[])
    ap.add_argument("--rec_start_s", type=float, default=0.6123, help="recording starts this long before the WAV")
    ap.add_argument("--audio_latency_ms", type=float, default=37.0)
    ap.add_argument("--drift_ppm", type=float, default=23.0)
    ap.add_argument("--ptt_jitter_ms", type=float, default=6.0)
    ap.add_argument("--relay_ms", type=float, default=12.0)
    ap.add_argument("--cat_delay_ms", type=float, default=15.0, help="PTT command -> RX mute delay")
    ap.add_argument("--tx_visible", type=int, default=1, help="1: TX leaks into IQ (+40 dB), 0: RX muted")
    ap.add_argument("--coherence_s", type=float, default=2.0, help="fading coherence time")
    ap.add_argument("--fade", default=None,
                    help="period_s,depth_db: slow known fading, echo level = depth/2*cos(2*pi*t/period) dB, "
                         "t from the first burst (use with a huge --coherence_s to have nothing else)")
    ap.add_argument("--unmute_db", type=float, default=0.0, help="extra noise right after the RX un-mutes (dB)")
    ap.add_argument("--unmute_ms", type=float, default=30.0, help="decay time constant of that extra noise")
    ap.add_argument("--mute", type=int, default=1, help="1: RX muted while keyed (own rig); 0: remote SDR (KiwiSDR)")
    ap.add_argument("--direct_db", type=float, default=None,
                    help="direct signal SNR in 3 kHz (remote SDR); default: own-rig leak at +40 dB")
    ap.add_argument("--qrm", action="append", default=[],
                    help="t_start_s,t_end_s,dB: noise raised by dB during that part of the recording")
    ap.add_argument("--ptt_drift_ppm", type=float, default=0.0,
                    help="PTT (PC clock) vs audio (codec clock) drift; +1.2 makes delays shrink 1.2 us/s")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    p = pc.load_schedule(a.schedule)
    fs = a.fs
    wave, _ = pc.shaped_code(dict(p, fs=fs))
    L = wave.size
    carrier = np.exp(2j * np.pi * a.offset_hz * np.arange(L) / fs)   # sub-carrier restarts each burst
    wave_c = wave * carrier
    to_rec = lambda t_audio: (a.rec_start_s + a.audio_latency_ms * 1e-3 + t_audio) * (1 + a.drift_ppm * 1e-6)
    t_tx = to_rec(pc.slot_starts(p)[pc.active_mask(p)] / p["fs"])          # PRN bursts actually sent
    ids = [(to_rec(s / p["fs"]), n / p["fs"]) for s, n in p.get("id_events", [])]   # CW identifications
    dur = max([t_tx[-1]] + [t0 + d for t0, d in ids]) + 1.0
    Ns = int(dur * fs)
    n = np.arange(Ns)
    sig = (rng.standard_normal(Ns) + 1j * rng.standard_normal(Ns)) / np.sqrt(2)   # unit noise
    noise3k = 3000.0 / fs                                                         # noise power in 3 kHz
    rho = np.exp(-p["period_ms"] * 1e-3 / a.coherence_s)
    fT, fD = [float(v) for v in a.fade.split(",")] if a.fade else (1.0, 0.0)
    fade = 10 ** (fD / 40 * np.cos(2 * np.pi * (t_tx - t_tx[0]) / fT))             # amplitude
    for e in a.echo:
        d_ms, snr_db, fd, spread = [float(v) for v in e.split(",")]
        amp = np.sqrt(10 ** (snr_db / 10) * noise3k) / np.sqrt(np.mean(wave ** 2))
        npath = max(1, int(spread / 0.5))
        g = (rng.standard_normal(npath) + 1j * rng.standard_normal(npath)) / np.sqrt(2 * npath)
        offs = rng.uniform(0, spread, npath) if npath > 1 else np.zeros(1)
        for kk, t0 in enumerate(t_tx):
            g = rho * g + np.sqrt(1 - rho ** 2) * (rng.standard_normal(npath) + 1j * rng.standard_normal(npath)) / np.sqrt(2 * npath)
            for gi, oi in zip(g, offs):
                s = int(round((t0 + (d_ms + oi) * 1e-3) * fs))
                if 0 <= s and s + L < Ns:
                    tt = np.arange(L) / fs
                    sig[s:s + L] += amp * fade[kk] * gi * wave_c * np.exp(2j * np.pi * fd * (t0 + oi * 1e-3 + d_ms * 1e-3 + tt))
    damp = 100.0 if a.direct_db is None else \
        np.sqrt(10 ** (a.direct_db / 10) * noise3k) / np.sqrt(np.mean(wave ** 2))
    # transmitter + RX gating
    gate = np.ones(Ns, bool)
    leak = np.zeros(Ns, complex)
    for t0 in t_tx:
        tp = t0 + a.ptt_drift_ppm * 1e-6 * (t0 - t_tx[0])          # PTT edges slide against the code
        on = tp + (a.cat_delay_ms - p["ptt_lead_ms"]) * 1e-3 + rng.normal(0, a.ptt_jitter_ms * 1e-3 / 3)
        off = tp + L / fs + p["ptt_tail_ms"] * 1e-3 + rng.normal(0, a.ptt_jitter_ms * 1e-3 / 3) + (a.relay_ms + a.cat_delay_ms) * 1e-3
        gate[max(0, int(on * fs)):max(0, min(Ns, int(off * fs)))] = False
        s = int(round(t0 * fs))
        if a.tx_visible and 0 <= s and s + L < Ns:
            leak[s:s + L] = damp * wave_c                                      # TX seen at +40 dB
    for t0, d in ids:                                                         # one long PTT per CW ID
        on = t0 + (a.cat_delay_ms - p["ptt_lead_ms"]) * 1e-3
        off = t0 + d + (p["ptt_tail_ms"] + a.relay_ms + a.cat_delay_ms) * 1e-3
        gate[max(0, int(on * fs)):max(0, min(Ns, int(off * fs)))] = False
        if a.tx_visible:
            cw = pc.cw_audio(p.get("id_text") or "DE TEST", fs, 0.0, 20.0, 1.0).astype(float)  # keying envelope
            s = int(round(t0 * fs)); e = min(Ns, s + cw.size)
            leak[s:e] = damp * np.sqrt(np.mean(wave ** 2)) * 1.6 * cw[:e - s] * \
                np.exp(2j * np.pi * a.offset_hz * np.arange(e - s) / fs)
    for q in a.qrm:
        q0, q1, qdb = [float(v) for v in q.split(",")]
        i0, i1 = int(q0 * fs), min(Ns, int(q1 * fs))
        sig[i0:i1] += np.sqrt(10 ** (qdb / 10) - 1) * (rng.standard_normal(i1 - i0)
                                                     + 1j * rng.standard_normal(i1 - i0)) / np.sqrt(2)
    if a.unmute_db > 0:                     # non-stationary noise: receiver recovering after un-mute
        ends = np.flatnonzero(~gate[:-1] & gate[1:]) + 1
        imp = np.zeros(Ns); imp[ends] = 1.0
        ker = np.exp(-np.arange(int(5 * a.unmute_ms * 1e-3 * fs)) / (a.unmute_ms * 1e-3 * fs))
        from scipy import signal as _sg
        ex = (10 ** (a.unmute_db / 10) - 1) * np.clip(_sg.fftconvolve(imp, ker)[:Ns], 0, None)
        sig += np.sqrt(ex) * (rng.standard_normal(Ns) + 1j * rng.standard_normal(Ns)) / np.sqrt(2)
    sig = np.where(gate, sig, 0.003 * sig + leak) if a.mute else sig + leak                              # RX muted while keyed
    sig /= np.max(np.abs(sig)) * 1.05
    import soundfile as sf
    sf.write(a.out, np.c_[sig.real, sig.imag].astype(np.float32), fs, subtype="PCM_16")
    print(f"{a.out}: {dur:.1f} s, {p['n_bursts']} bursts, truth: first code at {t_tx[0]*1e3:.3f} ms, "
          f"drift {a.drift_ppm} ppm, echoes {a.echo}")


if __name__ == "__main__":
    main()
