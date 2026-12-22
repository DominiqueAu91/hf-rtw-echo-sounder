#!/usr/bin/env python3
"""Play the burst WAV and key the IC-7610 through hamlib rigctld, locked to the audio clock.

The PTT schedule comes from the .json written by make_bursts.py (no envelope guessing).
PTT times are derived from the sound card's own DAC timestamps (sounddevice callback),
so CAT jitter only moves the PTT edges, never the code itself.

You do NOT need sample-accurate PTT: the analyzer measures the real burst times
from the IQ recording. The PTT lead/tail only have to bracket the audio safely.

  rigctld -m 3078 -r COM10 -s 19200          (IC-7610: port/speed = its CI-V USB settings)
  python ptt_player.py rtw.json --device 9   (index of the USB Audio CODEC output)

Rig: USB-D (data) mode, DATA MOD = USB, speech processor/EQ off, ALC barely moving.
"""
import argparse, os, socket, sys, threading, time, csv
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prn_common as pc


class Rig:
    def __init__(self, host, port, cmd_on, cmd_off, dry):
        self.dry, self.cmd_on, self.cmd_off = dry, cmd_on, cmd_off
        self.s = None if dry else socket.create_connection((host, port), timeout=3.0)
        if self.s:
            self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def ptt(self, on):
        if self.s:
            self.s.sendall(((self.cmd_on if on else self.cmd_off) + "\n").encode())
            try:
                self.s.recv(64)          # rigctld answers "RPRT 0"
            except socket.timeout:
                pass


def play(schedule, device=None, host="127.0.0.1", port=4532, ptt_on="T 1", ptt_off="T 0",
         dry_run=False, log_csv=None, stop=None, log=print):
    """Play the burst WAV with synchronous PTT. `stop` (threading.Event) aborts cleanly:
    PTT is always released, whatever happens."""
    import sounddevice as sd, soundfile as sf
    if isinstance(device, str) and device.strip().isdigit():
        device = int(device)                       # "9" is an index, not a name
    p = pc.load_schedule(schedule)
    wav = os.path.join(os.path.dirname(os.path.abspath(schedule)), p["wav"])
    audio, fs = sf.read(wav, dtype="float32")
    assert fs == p["fs"], "WAV and schedule disagree on the sample rate"
    if not dry_run and not p.get("callsign"):
        raise RuntimeError("No callsign in this schedule: regenerate it with your callsign "
                           "(the CW identification is mandatory on air). Dry run is still possible.")
    lead = int(p["ptt_lead_ms"] * 1e-3 * fs)
    tail = int(p["ptt_tail_ms"] * 1e-3 * fs)
    events = []                                    # (sample index, on?, kind)
    for a, b, kind in pc.tx_segments(p):           # PRN bursts and CW identifications
        events += [(a - lead, True, kind), (b + tail, False, kind)]
    stop = stop or threading.Event()

    rig = Rig(host, port, ptt_on, ptt_off, dry_run)
    anchor = {}                                    # sample index -> DAC time (stream clock)
    pairs = []                                     # (sample index, DAC time) of every callback
    pos = [0]
    done = threading.Event()

    def cb(outdata, frames, tinfo, status):
        i = pos[0]
        if "t0" not in anchor:
            anchor["t0"] = tinfo.outputBufferDacTime - i / fs
        pairs.append((i, tinfo.outputBufferDacTime))
        chunk = audio[i:i + frames] if not stop.is_set() else audio[:0]
        outdata[:len(chunk), 0] = chunk
        outdata[len(chunk):, 0] = 0
        pos[0] = i + frames
        if i >= audio.size or stop.is_set():
            raise sd.CallbackStop

    clock = {"n": 0, "a": None, "b": 1.0}

    def to_time(idx):
        """Stream time at which sample idx reaches the DAC. The audio runs on the CODEC clock, the
        stream time on the PC clock: fit both (robust least squares over the last ~3 min of callbacks)
        instead of trusting one anchor, so that the PTT stays locked to the audio over long sessions."""
        n = len(pairs)
        if n < 50:
            return anchor["t0"] + idx / fs
        if n - clock["n"] >= 10 or clock["a"] is None:
            arr = np.array(pairs[-2000:])
            i0, t0_ = arr[0]
            x = (arr[:, 0] - i0) / fs
            yv = arr[:, 1] - t0_
            keep = np.ones(x.size, bool)
            for _ in range(3):                     # MME time stamps are jittery: reject outliers
                b, a0 = np.polyfit(x[keep], yv[keep], 1)
                r = yv - (a0 + b * x)
                mad = 1.4826 * np.median(np.abs(r[keep])) + 1e-6
                keep = np.abs(r) < 4 * mad
            clock.update(n=n, a=(i0, t0_ + a0), b=b)
        i0, ta = clock["a"]
        return ta + clock["b"] * (idx - i0) / fs

    rows = []
    st = sd.OutputStream(samplerate=fs, channels=1, dtype="float32", device=device,
                         callback=cb, finished_callback=done.set, latency="high")
    log(f"TX: {p.get('n_active', p['n_bursts'])} bursts, {p['on_ms']:.1f} ms every {p['period_ms']:.0f} ms"
        + (f", CW ID '{p['id_text']}' x{len(p['id_events'])}" if p.get("callsign") else "")
        + (" (dry run, no rig)" if dry_run else ""))
    try:
        with st:
            while "t0" not in anchor:
                time.sleep(0.001)
            nb = 0
            for idx, on, kind in events:
                target = to_time(idx)
                while not stop.is_set():
                    dt = target - st.time
                    if dt <= 0:
                        break
                    time.sleep(min(dt, 0.002) if dt > 0.004 else 0)
                if stop.is_set():
                    log("TX stopped by user")
                    break
                rig.ptt(on)
                rows.append((idx, int(on), round(1e3 * (st.time - target), 2)))
                if on and kind == "id":
                    log(f"  CW ID {p.get('id_text', '')}")
                elif on:
                    nb += 1
                    if nb % 200 == 1:
                        log(f"  burst {nb}/{p.get('n_active', p['n_bursts'])}")
            rig.ptt(False)
            done.wait(timeout=2.0)
    finally:
        rig.ptt(False)                             # never leave the rig keyed

    out = log_csv or os.path.splitext(wav)[0] + "_ptt.csv"
    with open(out, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["sample", "ptt_on", "late_ms"]); w.writerows(rows)
    if rows:
        late = np.array([r[2] for r in rows])
        log(f"{len(rows)} PTT commands, lateness median {np.median(late):.1f} ms, max {late.max():.1f} ms -> {out}")
    if clock["a"] is not None:
        log(f"audio (codec) clock vs PC stream clock: {1e6 * (clock['b'] - 1):+.2f} ppm "
            f"(tracked: PTT follows the audio)")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("schedule", help=".json from make_bursts.py (WAV next to it)")
    ap.add_argument("--device", default=None, help="sounddevice output name/index (USB Audio CODEC)")
    ap.add_argument("--host", default="127.0.0.1"); ap.add_argument("--port", type=int, default=4532)
    ap.add_argument("--ptt_on", default="T 1", help="rigctld command; 'T 3' = PTT on DATA source")
    ap.add_argument("--ptt_off", default="T 0")
    ap.add_argument("--dry_run", action="store_true", help="no rig, just play and log")
    ap.add_argument("--log", default=None, help="CSV of PTT commands (default <wav>_ptt.csv)")
    a = ap.parse_args()
    try:
        play(a.schedule, a.device, a.host, a.port, a.ptt_on, a.ptt_off, a.dry_run, a.log)
    except KeyboardInterrupt:
        print("interrupted, PTT released")


if __name__ == "__main__":
    main()
