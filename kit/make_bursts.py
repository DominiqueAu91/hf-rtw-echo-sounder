#!/usr/bin/env python3
"""Generate the PRN burst WAV for the IC-7610 (USB audio, SSB/USB-D) + a JSON schedule.

Each burst is exactly ONE full period of a true m-sequence (ideal autocorrelation),
restarted at every burst, BPSK on an audio sub-carrier, RRC-shaped.

Presets (half duplex):
  rtw : 127 chips @ 1500 chip/s = 84.7 ms ON, one burst every 500 ms.
        The whole RTW1 echo (~136-141 ms) and RTW2 (~273-282 ms) fall in the OFF time.
  bs  : 31 chips @ 1500 chip/s = 20.7 ms ON, one burst every 200 ms (backscatter beyond
        the T/R guard, i.e. delays > ~40 ms with a relay rig).
  sea : same code, one burst every 250 ms = 4 Hz PRF: unambiguous Doppler +-2 Hz for
        sea-surface Bragg lines (+-0.47 Hz at 21 MHz); use analyze --cit_s 51.2.

Example:
  python make_bursts.py --preset rtw --total_s 300 --out rtw.wav
  -> rtw.wav + rtw.json (the analyzer and the PTT player both read the .json)
"""
import argparse, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prn_common as pc

PRESETS = {
    "rtw": dict(code_bits=7, chiprate=1500.0, period_ms=500.0),
    "bs":  dict(code_bits=5, chiprate=1500.0, period_ms=200.0),
    "sea": dict(code_bits=5, chiprate=1500.0, period_ms=250.0),
}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--preset", choices=PRESETS, default="rtw")
    ap.add_argument("--out", default=None, help="WAV name (default <preset>.wav)")
    ap.add_argument("--fs", type=int, default=48000)
    ap.add_argument("--tone", type=float, default=1500.0, help="audio sub-carrier, Hz")
    ap.add_argument("--chiprate", type=float, default=None)
    ap.add_argument("--code_bits", type=int, default=None, help="m-sequence order 5..10")
    ap.add_argument("--period_ms", type=float, default=None, help="burst repetition period")
    ap.add_argument("--beta", type=float, default=0.35)
    ap.add_argument("--span", type=int, default=8)
    ap.add_argument("--amplitude", type=float, default=0.5, help="peak level, 0..1")
    ap.add_argument("--total_s", type=float, default=300.0)
    ap.add_argument("--start_pad_s", type=float, default=1.0, help="silence before first burst")
    ap.add_argument("--ptt_lead_ms", type=float, default=80.0, help="PTT keyed this long before audio")
    ap.add_argument("--ptt_tail_ms", type=float, default=10.0, help="PTT released this long after audio")
    ap.add_argument("--callsign", default="", help="station callsign, sent in CW (required to transmit)")
    ap.add_argument("--id_interval_s", type=float, default=600.0, help="CW ID every ... s (and at start and end)")
    ap.add_argument("--id_wpm", type=float, default=20.0)
    ap.add_argument("--id_text", default="DE {call} {call}", help="CW ID text, {call} = callsign")
    a = ap.parse_args(argv)

    p = dict(PRESETS[a.preset])
    for k in ("chiprate", "code_bits", "period_ms"):
        if getattr(a, k) is not None:
            p[k] = getattr(a, k)
    p.update(preset=a.preset, fs=a.fs, tone=a.tone, beta=a.beta, span=a.span,
             taps=list(pc.PRIMITIVE[p["code_bits"]]), sideband="USB",
             ptt_lead_ms=a.ptt_lead_ms, ptt_tail_ms=a.ptt_tail_ms)

    lo, hi = pc.occupied_band(p)
    if lo < 300 or hi > 2900:
        sys.exit(f"Occupied band {lo:.0f}-{hi:.0f} Hz does not fit an SSB filter (300-2900 Hz). "
                 f"Change --tone or --chiprate.")

    wave, lead = pc.shaped_code(p)
    n_burst = wave.size
    period = int(round(p["period_ms"] * 1e-3 * a.fs))
    on_ms = 1e3 * n_burst / a.fs
    guard_needed = on_ms + a.ptt_tail_ms
    if guard_needed > p["period_ms"] - 20:
        sys.exit("Burst + PTT tail is longer than the period; increase --period_ms")

    t = np.arange(n_burst) / a.fs
    burst = wave * np.cos(2 * np.pi * a.tone * t)       # same carrier phase in every burst
    burst *= a.amplitude / np.max(np.abs(burst))

    pad = int(round(a.start_pad_s * a.fs))
    call = a.callsign.strip().upper()
    skip, id_events, cw = [], [], None
    if call:
        cw = pc.cw_audio(a.id_text.format(call=call), a.fs, a.tone, a.id_wpm, a.amplitude)
        # the ID takes whole slots of the burst grid (+1 silent slot so its echoes die out before the
        # next burst): the grid stays strictly periodic and the analyzer simply skips those slots
        n_id = int(np.ceil((cw.size + (a.ptt_lead_ms + a.ptt_tail_ms) * 1e-3 * a.fs) / period)) + 1
    n_tot = int((a.total_s * a.fs - pad - n_burst) // period) + 1       # burst slots wanted
    kinds, k, n_done, next_id = [], 0, 0, 0.0
    while n_done < n_tot or (call and kinds[-1] != "id_end"):
        t_slot = k * period / a.fs
        if call and (n_done == 0 and not kinds or t_slot >= next_id and n_done < n_tot):
            kinds += ["id"] * n_id; k += n_id
            next_id = t_slot + max(a.id_interval_s, n_id * period / a.fs + 10.0)   # >= 10 s of bursts between IDs
            continue
        if n_done >= n_tot:                                            # final ID
            kinds += ["id"] * n_id + ["id_end"]; break
        kinds.append("burst"); n_done += 1; k += 1
    if kinds and kinds[-1] == "id_end":
        kinds.pop()
    n_bursts = len(kinds)                                              # slots of the grid
    total = pad + (n_bursts - 1) * period + n_burst + int(0.5 * a.fs)
    audio = np.zeros(total, dtype=np.float32)
    starts = pad + period * np.arange(n_bursts)
    for i, (s, kind) in enumerate(zip(starts, kinds)):
        if kind == "burst":
            audio[s:s + n_burst] = burst
        elif i == 0 or kinds[i - 1] != "id":                           # first slot of an ID block
            audio[s:s + cw.size] = cw
            id_events.append([int(s), int(cw.size)])
            skip += list(range(i, i + n_id))
    skip = sorted(set(skip))

    out = os.path.abspath(a.out or f"{a.preset}.wav")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    import soundfile as sf
    sf.write(out, audio, a.fs, subtype="PCM_16")

    p.update(n_bursts=int(n_bursts), period_samples=int(period), first_burst_sample=int(pad),
             burst_samples=int(n_burst), code_lead_samples=int(lead), on_ms=on_ms,
             code_len=int(2 ** p["code_bits"] - 1), wav=os.path.basename(out),
             band_hz=[lo, hi], callsign=call, skip=skip, id_events=id_events,
             id_text=a.id_text.format(call=call) if call else "", n_active=int(n_bursts - len(skip)))
    js = os.path.splitext(out)[0] + ".json"
    pc.save_schedule(js, p)
    if call:
        print(f"CW ID '{a.id_text.format(call=call)}' at {a.id_wpm:g} wpm, {cw.size / a.fs:.1f} s, "
              f"{len(id_events)} times (start, every {a.id_interval_s:g} s, end)")
    else:
        print("WARNING: no --callsign: this file can only be used in dry run")
    print(f"{out}: {n_bursts - len(skip)} bursts, code {p['code_len']} chips @ {p['chiprate']:.0f} chip/s, "
          f"ON {on_ms:.1f} ms every {p['period_ms']:.0f} ms (duty {100*on_ms/p['period_ms']:.0f} %), "
          f"audio band {lo:.0f}-{hi:.0f} Hz")
    print(f"schedule: {js}")
    return js


if __name__ == "__main__":
    main()
