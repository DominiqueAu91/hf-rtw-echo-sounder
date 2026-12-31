#!/usr/bin/env python3
"""HF Backscatter & RTW echo lab: one window for the whole session.

  1. Generate  : make the burst WAV + schedule, and look at one burst (waveform, spectrum,
                 code autocorrelation).
  2. Transmit  : play it on the IC-7610 with synchronous PTT (Stop always releases PTT).
  3. Analyze   : open the HDSDR IQ recording, run the analysis, and look at the signal,
                 its spectrum, one averaged burst period, the echo profile, the delay/time map
                 and the timing fit. "Save results" writes the PNG/CSV/JSON files.

Only standard Tkinter + matplotlib: no extra GUI package to install.
    python gui.py
"""
import os, sys, queue, threading, traceback, io, contextlib, time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import numpy as np
import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prn_common as pc
import analyze as an
import make_bursts as mb

PAD = dict(padx=4, pady=2)


class PlotTab:
    def __init__(self, nb, title):
        self.frame = ttk.Frame(nb)
        nb.add(self.frame, text=title)
        self.fig = Figure(figsize=(8, 5), dpi=100, layout="constrained")
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.frame)
        NavigationToolbar2Tk(self.canvas, self.frame).update()
        self.canvas.get_tk_widget().pack(fill="both", expand=True)

    def draw(self, fn):
        self.fig.clear()
        fn(self.fig)
        self.canvas.draw_idle()


class App:
    def __init__(self, root):
        self.root = root
        root.title("HF Backscatter & RTW echo lab — kit v3.7")
        h = min(900, root.winfo_screenheight() - 80)
        root.geometry(f"1350x{h}")
        self.q = queue.Queue()
        self.result = None
        self.schedule = None
        self.tx_stop = None

        left = ttk.Frame(root); left.pack(side="left", fill="y", padx=6, pady=6)
        right = ttk.Frame(root); right.pack(side="right", fill="both", expand=True)
        self.v = {}
        self._var("rigcmd", "rigctld -m 3078 -r COM10 -s 19200")
        self.rigproc = None
        ttk.Button(left, text="0. Audio / rig setup: mode, MOD level, test, Po / ALC / SWR …",
                   command=self.open_rig_setup).pack(fill="x", pady=(0, 4))
        self._gen_box(left)
        self._tx_box(left)
        self._an_box(left)
        # log under the plots, always visible even on a ~900 px high screen
        lf = ttk.Frame(right); lf.pack(side="bottom", fill="x")
        self.logbox = tk.Text(lf, height=7, font=("Consolas", 9))
        sb = ttk.Scrollbar(lf, command=self.logbox.yview); self.logbox.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y"); self.logbox.pack(side="left", fill="x", expand=True)

        nb = ttk.Notebook(right); nb.pack(fill="both", expand=True)
        self.tabs = {k: PlotTab(nb, k) for k in
                     ["Burst", "Signal", "Spectrum", "Burst period", "Echoes", "Delay–time", "Strength", "Range–Doppler", "Timing"]}
        self.nb = nb
        self._load_settings()
        # mixed old/new files are the usual cause of "nothing happens"
        missing = [n for n, ok in [("make_bursts.py (preset sea)", "sea" in getattr(mb, "PRESETS", {})),
                                   ("analyze.py (echo strength)", hasattr(an, "plot_strength"))] if not ok]
        if missing:
            self.log("WARNING: old file(s) next to gui.py: " + ", ".join(missing) + ". Copy ALL .py files of the kit.")
        self.log(f"kit folder: {os.path.dirname(os.path.abspath(__file__))}")
        root.report_callback_exception = lambda *exc: self.log("".join(traceback.format_exception(*exc)))
        self._poll_id = root.after(100, self._poll)
        root.protocol("WM_DELETE_WINDOW", self._close)

    # ------------------------------------------------------------------ widgets
    def _var(self, key, val, kind=tk.StringVar):
        self.v[key] = kind(value=val)
        return self.v[key]

    def _row(self, parent, r, label, key, val, width=12):
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", **PAD)
        e = ttk.Entry(parent, textvariable=self._var(key, val), width=width)
        e.grid(row=r, column=1, sticky="we", **PAD)
        return e

    def _file_row(self, parent, r, label, key, types, save=False):
        ttk.Label(parent, text=label).grid(row=r, column=0, sticky="w", **PAD)
        ttk.Entry(parent, textvariable=self._var(key, ""), width=30).grid(row=r, column=1, sticky="we", **PAD)

        def browse():
            ext = types[0][1].lstrip("*") if types else ""
            f = (filedialog.asksaveasfilename(filetypes=types, defaultextension=ext) if save
                 else filedialog.askopenfilename(filetypes=types))
            if f:
                self.v[key].set(f)
        ttk.Button(parent, text="…", width=3, command=browse).grid(row=r, column=2, **PAD)

    def _gen_box(self, parent):
        b = ttk.LabelFrame(parent, text="1. Generate bursts"); b.pack(fill="x")
        ttk.Label(b, text="Preset").grid(row=0, column=0, sticky="w", **PAD)
        ttk.Combobox(b, textvariable=self._var("preset", "rtw"), values=["rtw", "bs", "sea"], width=8,
                     state="readonly").grid(row=0, column=1, sticky="w", **PAD)
        self._row(b, 1, "Duration (s)", "total_s", "300")
        self._row(b, 2, "Sub-carrier (Hz)", "tone", "1500")
        self._row(b, 3, "PTT lead (ms)", "ptt_lead", "80")
        self._row(b, 4, "Audio amplitude (0-1)", "amplitude", "0.5")
        self._row(b, 5, "Callsign (CW ID)", "callsign", "")
        self._row(b, 6, "CW ID every (min)", "id_min", "10")
        self._file_row(b, 7, "Output WAV", "gen_out", [("WAV", "*.wav")], save=True)
        ttk.Button(b, text="Generate", command=self.do_generate).grid(row=8, column=0, sticky="we", **PAD)
        self.gen_status = tk.Label(b, text="", anchor="w", justify="left", wraplength=230, font=("Segoe UI", 8, "bold"))
        self.gen_status.grid(row=8, column=1, columnspan=2, sticky="we", **PAD)   # same row: no extra height

    def _tx_box(self, parent):
        b = ttk.LabelFrame(parent, text="2. Transmit (IC-7610 via rigctld)"); b.pack(fill="x", pady=4)
        self._file_row(b, 0, "Schedule (.json)", "tx_sched", [("schedule", "*.json")])
        self._row(b, 1, "Audio device", "device", "USB Audio CODEC", 22)
        self._row(b, 2, "rigctld host:port", "rig", "127.0.0.1:4532", 22)
        self._row(b, 3, "PTT command", "ptt_on", "T 1")
        ttk.Checkbutton(b, text="Dry run (no rig)", variable=self._var("dry", True, tk.BooleanVar)).grid(
            row=4, column=0, sticky="w", **PAD)
        self.btn_tx = ttk.Button(b, text="Start TX", command=self.do_tx)
        self.btn_tx.grid(row=5, column=0, sticky="we", **PAD)
        ttk.Button(b, text="STOP (PTT off)", command=self.do_tx_stop).grid(row=5, column=1, columnspan=2, sticky="we", **PAD)

    def _an_box(self, parent):
        b = ttk.LabelFrame(parent, text="3. Analyze an HDSDR IQ recording"); b.pack(fill="x")
        self._file_row(b, 0, "IQ WAV (RF)", "iq", [("WAV", "*.wav")])
        self._file_row(b, 1, "Schedule (.json)", "an_sched", [("schedule", "*.json")])
        self._row(b, 2, "Dial (kHz)", "dial", "")
        self._row(b, 3, "HDSDR LO (kHz)", "lo", "")
        self._row(b, 4, "or offset (Hz)", "offset", "")
        ttk.Label(b, text="Time reference").grid(row=5, column=0, sticky="w", **PAD)
        ttk.Combobox(b, textvariable=self._var("tref", "auto"), values=["auto", "tx", "edges", "fold"], width=8,
                     state="readonly").grid(row=5, column=1, sticky="w", **PAD)
        self._row(b, 6, "TX latency (ms, edges)", "lat", "")
        self._row(b, 7, "Guard (ms)", "guard", "25")
        self._row(b, 8, "Pfa (whole search)", "pfa", "1e-3")
        self._row(b, 9, "Map block (s)", "block", "20")
        self._row(b, 10, "Doppler CIT (s, 0=off)", "cit", "0")
        ttk.Checkbutton(b, text="Swap I/Q", variable=self._var("swap", False, tk.BooleanVar)).grid(
            row=11, column=0, sticky="w", **PAD)
        self.btn_an = ttk.Button(b, text="Analyze", command=self.do_analyze)
        self.btn_an.grid(row=12, column=0, sticky="we", **PAD)
        ttk.Button(b, text="Save results", command=self.do_save).grid(row=12, column=1, columnspan=2, sticky="we", **PAD)

    # ------------------------------------------------------------------ settings (remembered between runs)
    SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gui_settings.json")

    def _load_settings(self):
        import json
        try:
            with open(self.SETTINGS) as f:
                for k, val in json.load(f).items():
                    if k in self.v:
                        self.v[k].set(val)
        except (OSError, ValueError):
            pass
        if self.v["dry"].get() is False:
            self.v["dry"].set(True)                   # always start in dry-run mode

    def _save_settings(self):
        import json
        try:
            with open(self.SETTINGS, "w") as f:
                json.dump({k: v.get() for k, v in self.v.items()}, f, indent=1)
        except OSError:
            pass

    # ------------------------------------------------------------------ plumbing
    def log(self, msg):
        self.q.put(("log", msg))

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                try:
                    if kind == "log":
                        self.logbox.insert("end", str(payload) + "\n"); self.logbox.see("end")
                    elif kind == "call":
                        payload()
                except Exception:                      # a plot error must never freeze the GUI
                    self.logbox.insert("end", traceback.format_exc() + "\n"); self.logbox.see("end")
        except queue.Empty:
            pass
        finally:
            self._poll_id = self.root.after(100, self._poll)

    def _thread(self, fn, done=None, fail=None):
        def run():
            try:
                out = fn()
                if done:
                    self.q.put(("call", lambda: done(out)))
                return
            except an.AnalysisError as e:
                self.log(f"ERROR: {e}")
                if getattr(e, "partial", None):
                    self.q.put(("call", lambda pr=e.partial: self.show_partial(pr)))
            except SystemExit as e:
                self.log(f"ERROR: script stopped ({e}); see the PowerShell window for the message")
            except Exception:
                self.log(traceback.format_exc())
            if fail:
                self.q.put(("call", fail))
        threading.Thread(target=run, daemon=True).start()

    def _float(self, key, default=None):
        s = self.v[key].get().strip()
        return float(s) if s else default

    # ------------------------------------------------------------------ 1. generate
    def do_generate(self):
        out = self.v["gen_out"].get().strip() or os.path.abspath(self.v["preset"].get() + ".wav")
        if not out.lower().endswith(".wav"):
            out += ".wav"                                  # soundfile needs the extension
            self.v["gen_out"].set(out)
        self.gen_status.configure(text="generating…", fg="black")
        argv = ["--preset", self.v["preset"].get(), "--total_s", self.v["total_s"].get(),
                "--tone", self.v["tone"].get(), "--ptt_lead_ms", self.v["ptt_lead"].get() or "80",
                "--amplitude", self.v["amplitude"].get() or "0.5", "--out", out,
                "--callsign", self.v["callsign"].get().strip().upper(),
                "--id_interval_s", str(60 * float(self.v["id_min"].get() or 10))]
        if not self.v["callsign"].get().strip():
            self.log("WARNING: no callsign: the file will only be usable in dry run")
        self.log("generate " + " ".join(argv))

        def job():
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    js = mb.main(argv)
            except BaseException as e:                     # incl. SystemExit from argument checks
                self.log(buf.getvalue().strip())
                msg = f"{type(e).__name__}: {e}"
                self.log("GENERATE FAILED: " + msg)
                self.q.put(("call", lambda: (self.gen_status.configure(text="✗ FAILED (see message)", fg="red"),
                                             messagebox.showerror("Generate failed", msg))))
                return None
            self.log(buf.getvalue().strip())
            return js

        def done(js):
            if js is None:
                return
            wav = os.path.splitext(js)[0] + ".wav"
            ok = os.path.isfile(wav)
            p_ = pc.load_schedule(js)
            self.gen_status.configure(
                text=(f"✓ {os.path.basename(wav)}: {p_.get('n_active', p_['n_bursts'])} bursts"
                      + (f", ID {p_['callsign']}" if p_.get("callsign") else ", NO callsign: dry run only"))
                if ok else f"✗ file not found after writing: {wav}", fg="dark green" if ok else "red")
            self.schedule = js
            self.v["tx_sched"].set(js); self.v["an_sched"].set(js)
            self._save_settings()
            self.show_burst(pc.load_schedule(js))
        self._thread(job, done)

    def show_burst(self, p):
        wave, lead = pc.shaped_code(p)
        fs = p["fs"]
        t = np.arange(wave.size) / fs
        audio = wave * np.cos(2 * np.pi * p["tone"] * t)
        chips = pc.mseq(p["code_bits"], p.get("taps"))
        S = np.fft.fft(chips)
        ac = np.fft.ifft(S * np.conj(S)).real

        def f(fig):
            a1, a2, a3 = fig.subplots(3, 1)
            a1.plot(1e3 * t, audio, lw=0.5)
            a1.set_xlabel("ms"); a1.set_ylabel("audio")
            a1.set_title(f"One burst: {p['code_len']} chips @ {p['chiprate']:.0f} chip/s on {p['tone']:.0f} Hz, "
                         f"{p['on_ms']:.1f} ms, every {p['period_ms']:.0f} ms", fontsize=9)
            F = np.fft.rfftfreq(8 * audio.size, 1 / fs)
            A = 20 * np.log10(np.abs(np.fft.rfft(audio, 8 * audio.size)) + 1e-12)
            a2.plot(F, A - A.max(), lw=0.7)
            lo, hi = pc.occupied_band(p)
            a2.axvspan(lo, hi, color="tab:green", alpha=0.15)
            a2.axvspan(0, 300, color="tab:red", alpha=0.1); a2.axvspan(2900, 4000, color="tab:red", alpha=0.1)
            a2.set_xlim(0, 4000); a2.set_ylim(-70, 3); a2.set_xlabel("Hz"); a2.set_ylabel("dB")
            a2.set_title("Audio spectrum (green: occupied band, red: outside SSB filter)", fontsize=9)
            k = np.arange(chips.size)
            a3.plot(k - chips.size // 2, np.roll(ac, chips.size // 2) / chips.size, lw=0.8)
            a3.set_xlabel("lag (chips)"); a3.set_ylabel("periodic autocorr.")
            a3.set_title(f"Code autocorrelation: peak 1, sidelobes -1/{chips.size} (true m-sequence)", fontsize=9)
        self.tabs["Burst"].draw(f)
        self.nb.select(self.tabs["Burst"].frame)

    # ------------------------------------------------------------------ 2. transmit
    def do_tx(self):
        js = self.v["tx_sched"].get()
        if not os.path.isfile(js):
            messagebox.showerror("TX", "Choose the schedule (.json) made in step 1."); return
        if self.tx_stop is not None:
            return
        dry = self.v["dry"].get()
        if not dry and not pc.load_schedule(js).get("callsign"):
            messagebox.showerror("TX", "This schedule has no callsign (no CW identification).\n"
                                 "Enter your callsign in step 1 and Generate again."); return
        if not dry and not messagebox.askokcancel(
                "Transmit", "Key the transmitter now?\nCheck: antenna/dummy load, power, frequency clear, "
                "HDSDR already recording."):
            return
        import ptt_player
        host, port = (self.v["rig"].get().split(":") + ["4532"])[:2]
        dev = self.v["device"].get().strip() or None
        if dev is not None and dev.isdigit():
            dev = int(dev)                         # "9" = device index, not a name
        self.tx_stop = threading.Event()
        self.btn_tx.state(["disabled"])

        def job():
            return ptt_player.play(js, dev, host, int(port), self.v["ptt_on"].get(), "T 0", dry,
                                   stop=self.tx_stop, log=self.log)

        def done(_):
            self.tx_stop = None; self.btn_tx.state(["!disabled"])
        self._thread(job, done, fail=lambda: done(None))
        self.root.after(500, self._tx_watch)

    def _tx_watch(self):
        if self.tx_stop is None:
            self.btn_tx.state(["!disabled"])
        else:
            self.root.after(500, self._tx_watch)

    def do_tx_stop(self):
        if self.tx_stop is not None:
            self.tx_stop.set()

    # ------------------------------------------------------------------ 3. analyze
    def do_analyze(self):
        wav, js = self.v["iq"].get(), self.v["an_sched"].get()
        if not (os.path.isfile(wav) and os.path.isfile(js)):
            messagebox.showerror("Analyze", "Choose the IQ recording and the schedule."); return
        kw = dict(tref=self.v["tref"].get(), swap_iq=self.v["swap"].get(),
                  guard_ms=self._float("guard", 25.0), pfa=self._float("pfa", 1e-3),
                  block_s=self._float("block", 20.0), tx_latency_ms=self._float("lat"),
                  cit_s=self._float("cit", 0.0))
        off, dial, lo = self._float("offset"), self._float("dial"), self._float("lo")
        if off is not None:
            kw["offset_hz"] = off
        elif dial is not None and lo is not None:
            kw.update(dial_hz=1e3 * dial, lo_hz=1e3 * lo)
        else:
            messagebox.showerror("Analyze", "Give the dial and LO frequencies, or the offset."); return
        self.btn_an.state(["disabled"])
        self.log(f"analyzing {os.path.basename(wav)} …")

        def job():
            return an.analyze(wav, js, log=self.log, **kw)

        def done(r):
            self.btn_an.state(["!disabled"])
            self.result, self.result_wav = r, wav
            self.show_result(r)
        self._thread(job, done, fail=lambda: self.btn_an.state(["!disabled"]))

    def show_result(self, r):
        p = r["schedule"]
        env_t, env_db = r["envelope"]
        tk_s = r["tk"] / r["fs"]

        def sig(fig):
            a1, a2 = fig.subplots(2, 1)
            a1.plot(env_t, env_db, lw=0.4)
            a1.set_xlabel("Recording time (s)"); a1.set_ylabel("power (dB, 1 ms)")
            a1.set_title(f"Recording: {r['file']}  ({len(tk_s)} bursts found, ref = {r['tref']})", fontsize=9)
            a1.vlines(tk_s, *a1.get_ylim(), color="tab:orange", lw=0.3, alpha=0.5)
            # zoom on 3 periods around the middle
            i0 = tk_s[len(tk_s) // 2]
            m = (env_t > i0 - 0.1) & (env_t < i0 + 3 * r["period_s"])
            a2.plot(1e3 * (env_t[m] - i0), env_db[m], lw=0.8)
            P_ms = 1e3 * r["period_s"]
            for k in range(3):
                a2.axvline(k * P_ms, color="tab:orange", lw=0.8)
                for nm, (lo, hi) in an.RTW_BANDS_MS.items():
                    if hi < P_ms:                       # where the echo of this burst would sit
                        a2.axvspan(k * P_ms + lo, k * P_ms + hi + p["on_ms"], color="tab:green", alpha=0.12)
            a2.set_xlim(-100, 3 * P_ms)
            a2.set_xlabel("ms after a burst start (orange)"); a2.set_ylabel("power (dB)")
            a2.set_title("Zoom on 3 periods: TX/mute, recovery, RTW windows (green)", fontsize=9)
        self.tabs["Signal"].draw(sig)

        def spec(fig):
            ax = fig.subplots()
            f, P = r["spectrum"]
            ax.plot(f, P, lw=0.6)
            lo, hi = pc.occupied_band(p)
            bw = hi - lo
            ax.axvspan(r["offset_hz"] - bw / 2, r["offset_hz"] + bw / 2, color="tab:green", alpha=0.2,
                       label="expected PRN band")
            ax.set_xlabel("Frequency in the IQ baseband (Hz)"); ax.set_ylabel("dB")
            ax.set_title("IQ spectrum (first 60 s). If the PRN is outside the green band: wrong offset or swap I/Q",
                         fontsize=9)
            ax.legend(fontsize=8)
        self.tabs["Spectrum"].draw(spec)

        def per(fig):
            ax = fig.subplots()
            if r["burst_avg"] is None:
                return
            t, d = r["burst_avg"]
            ax.plot(t, d, lw=0.8)
            ax.axvspan(0, p["on_ms"], color="tab:red", alpha=0.12, label="TX burst")
            for nm, (lo, hi) in an.RTW_BANDS_MS.items():
                if hi < t[-1]:
                    ax.axvspan(lo, hi + p["on_ms"], color="tab:green", alpha=0.12)
                    ax.text(lo, 0.97, nm + " echo", transform=ax.get_xaxis_transform(), fontsize=8, va="top")
            ax.set_xlabel("ms after burst start"); ax.set_ylabel("mean power (dB)")
            ax.set_title("Average of all burst periods (power, before correlation)", fontsize=9)
            ax.legend(fontsize=8)
        self.tabs["Burst period"].draw(per)

        def echo(fig):
            ax = fig.subplots()
            an.plot_profile(ax, r)
            ax.set_title(f"Integrated echo profile, drift {r['drift_ppm']:+.1f} ppm"
                         + ("  [UNCALIBRATED timing]" if r["warnings"] else ""), fontsize=9)
        self.tabs["Echoes"].draw(echo)
        self.tabs["Delay–time"].draw(lambda fig: an.plot_heat(fig.subplots(), r, fig))
        self.tabs["Strength"].draw(lambda fig: an.plot_strength(fig, r))
        self.tabs["Timing"].draw(lambda fig: an.plot_timing(fig.subplots(), r, fig))
        self.tabs["Range–Doppler"].draw(lambda fig: an.plot_rd(fig, r))
        self.nb.select(self.tabs["Range–Doppler" if r.get("rd") else "Echoes"].frame)

    def show_partial(self, r):
        """Diagnostics when no burst timing was found: raw power and spectrum only."""
        p = r["schedule"]
        env_t, env_db = r["envelope"]

        def sig(fig):
            a1, a2 = fig.subplots(2, 1)
            a1.plot(env_t, env_db, lw=0.4)
            a1.set_xlabel("Recording time (s)"); a1.set_ylabel("power (dB, 1 ms)")
            a1.set_title(f"{r['file']}: NO burst timing found. Expect pulses or holes every "
                         f"{p['period_ms']:.0f} ms", fontsize=9)
            m = env_t < env_t[0] + 3.0
            a2.plot(env_t[m], env_db[m], lw=0.8)
            a2.set_xlabel("first 3 s (s)"); a2.set_ylabel("power (dB)")
        self.tabs["Signal"].draw(sig)

        def spec(fig):
            ax = fig.subplots()
            f, P = r["spectrum"]
            ax.plot(f, P, lw=0.6)
            lo, hi = pc.occupied_band(p)
            bw = hi - lo
            for o, c, lab in [(r["offset_hz"], "tab:green", "expected PRN band"),
                              (-r["offset_hz"], "tab:red", "mirror (if I/Q swapped)")]:
                ax.axvspan(o - bw / 2, o + bw / 2, color=c, alpha=0.2, label=lab)
            ax.set_xlabel("Frequency in the IQ baseband (Hz)"); ax.set_ylabel("dB"); ax.legend(fontsize=8)
            ax.set_title("IQ spectrum: where is the PRN?", fontsize=9)
        self.tabs["Spectrum"].draw(spec)
        self.nb.select(self.tabs["Signal"].frame)

    # ------------------------------------------------------------------ rigctld owned by the GUI
    def rigctld_running(self):
        return self.rigproc is not None and self.rigproc.poll() is None

    def rigctld_start(self, cmd, hostport="127.0.0.1:4532", log=None):
        import subprocess, shlex, socket
        log = log or self.log
        if self.rigctld_running():
            log("rigctld already running"); return True
        args = shlex.split(cmd, posix=(os.name != "nt"))
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        logf = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "rigctld.log"), "a")
        try:
            self.rigproc = subprocess.Popen(args, stdout=logf, stderr=subprocess.STDOUT, creationflags=flags)
        except OSError as e:
            log(f"ERROR starting rigctld: {e} (is hamlib's rigctld in the PATH?)"); return False
        host, port = (hostport.split(":") + ["4532"])[:2]
        t0 = time.time()
        while time.time() - t0 < 5:
            if self.rigproc.poll() is not None:
                log("ERROR: rigctld exited at once (COM port busy? another rigctld running?) see rigctld.log")
                return False
            try:
                socket.create_connection((host, int(port)), timeout=0.3).close()
                log(f"rigctld started: {cmd}"); return True
            except OSError:
                time.sleep(0.2)
        log("WARNING: rigctld started but does not answer yet"); return True

    def rigctld_stop(self, release_ptt=False, hostport=None):
        if release_ptt and self.rigctld_running():   # last word to the rig before killing rigctld
            try:
                import socket
                host, port = ((hostport or "127.0.0.1:4532").split(":") + ["4532"])[:2]
                s = socket.create_connection((host, int(port)), timeout=1.0)
                s.sendall(b"T 0\n"); s.recv(64); s.close()
            except OSError:
                pass
        if self.rigctld_running():
            self.rigproc.terminate()
            try:
                self.rigproc.wait(timeout=3)
            except Exception:
                self.rigproc.kill()
        self.rigproc = None

    def open_rig_setup(self):
        import rig_setup_gui
        if getattr(self, "rigwin", None) is not None and self.rigwin.win.winfo_exists():
            self.rigwin.win.lift(); return
        self.rigwin = rig_setup_gui.RigSetup(self)

    def do_save(self):
        if self.result is None:
            messagebox.showinfo("Save", "Run an analysis first."); return
        out = os.path.splitext(self.result_wav)[0]
        an.write_outputs(self.result, out)
        self.log(f"saved {out}_echoes.png, _timing.png, _detections.csv, _profile.csv, _report.json"
                 + (", _strength.png, _strength.csv" if self.result.get("strength") else ""))

    def _close(self):
        """Closing the main window: stop any TX/test (their threads send T 0), then T 0 once more,
        then stop the rigctld this GUI started. Closing only the setup window leaves rigctld up."""
        self._save_settings()
        hp = self.v["rig"].get()
        busy = self.tx_stop is not None
        if busy:
            self.tx_stop.set()
        rw = getattr(self, "rigwin", None)
        if rw is not None:
            busy = busy or rw.busy
            rw.close()
        self.root.after(1500 if busy else 0,
                        lambda: (self.rigctld_stop(release_ptt=True, hostport=hp), self._destroy()))

    def _destroy(self):
        try:
            self.root.after_cancel(self._poll_id)
        except Exception:
            pass
        self.root.destroy()


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("clam")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
