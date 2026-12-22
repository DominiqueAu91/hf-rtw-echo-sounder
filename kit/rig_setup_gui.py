#!/usr/bin/env python3
"""'Audio / rig setup' window of gui.py, for an IC-7610 operated remotely.

  * mode USB-D1 (hamlib PKTUSB) : read / set
  * DATA1 MOD and DATA OFF MOD = USB (CI-V 1A 05 0092 / 0091) : read / set
  * USB MOD Level (1A 05 0089) : read / set, in %
  * RF power (hamlib RFPOWER) : read / set
  * test signal (the PRN itself, continuous, or a 1500 Hz sine) with PTT, at a chosen audio
    amplitude, max 30 s, confirmation before keying, STOP always releases PTT
  * live Po / ALC / SWR, with the ALC maximum seen during the test
"""
import os, threading, time, traceback
import tkinter as tk
from tkinter import ttk, messagebox
import numpy as np
import prn_common as pc
import rig_control as rc

PAD = dict(padx=4, pady=2)


class RigSetup:
    def __init__(self, app):
        self.app = app
        self.win = tk.Toplevel(app.root)
        self.win.title("Audio / rig setup (IC-7610)")
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.stop = threading.Event()
        self.busy = False
        self.closed = False
        self.cfg = {}
        self.live_flag = threading.Event()
        self.live = tk.BooleanVar(value=False)
        v = self.v = {}

        def var(k, val, kind=tk.StringVar):
            v[k] = kind(value=val); return v[k]

        c = ttk.LabelFrame(self.win, text="Connection"); c.pack(fill="x", padx=6, pady=4)
        ttk.Label(c, text="rigctld command").grid(row=0, column=0, sticky="w", **PAD)
        ttk.Entry(c, textvariable=app.v["rigcmd"], width=40).grid(row=0, column=1, columnspan=3, sticky="we", **PAD)
        ttk.Button(c, text="Start rigctld", command=self.start_rigctld).grid(row=1, column=1, sticky="we", **PAD)
        ttk.Button(c, text="Stop rigctld", command=self.stop_rigctld).grid(row=1, column=2, sticky="we", **PAD)
        ttk.Label(c, textvariable=var("rigstat", "rigctld: ?"), width=26).grid(row=1, column=3, sticky="w", **PAD)
        ttk.Label(c, text="CI-V address (hex)").grid(row=2, column=0, sticky="w", **PAD)
        ttk.Entry(c, textvariable=var("addr", "98"), width=6).grid(row=2, column=1, sticky="w", **PAD)
        ttk.Label(c, text="Start rigctld from here (not from PowerShell): the menu settings below\n"
                          "need the COM port, so the GUI pauses its own rigctld for a second.",
                  foreground="gray").grid(row=3, column=0, columnspan=4, sticky="w", **PAD)
        self.win.after(500, self.refresh_status)

        s = ttk.LabelFrame(self.win, text="Rig settings"); s.pack(fill="x", padx=6, pady=4)
        r = 0
        ttk.Label(s, text="Mode").grid(row=r, column=0, sticky="w", **PAD)
        ttk.Label(s, textvariable=var("mode", "?"), width=18).grid(row=r, column=1, sticky="w", **PAD)
        ttk.Button(s, text="Read", command=lambda: self.job(self.read_mode)).grid(row=r, column=2, **PAD)
        ttk.Button(s, text="Set USB-D1 (PKTUSB)", command=lambda: self.job(self.set_mode)).grid(row=r, column=3, **PAD)
        r += 1
        ttk.Label(s, text="DATA MOD source").grid(row=r, column=0, sticky="w", **PAD)
        ttk.Label(s, textvariable=var("datamod", "?"), width=18).grid(row=r, column=1, sticky="w", **PAD)
        ttk.Button(s, text="Read", command=lambda: self.job(self.read_datamod)).grid(row=r, column=2, **PAD)
        ttk.Button(s, text="Set DATA1 + DATA OFF = USB", command=lambda: self.job(self.set_datamod)).grid(row=r, column=3, **PAD)
        r += 1
        ttk.Label(s, text="USB MOD Level (%)").grid(row=r, column=0, sticky="w", **PAD)
        ttk.Spinbox(s, from_=0, to=100, increment=5, textvariable=var("modlev", "50"), width=6).grid(row=r, column=1, sticky="w", **PAD)
        ttk.Button(s, text="Read", command=lambda: self.job(self.read_modlev)).grid(row=r, column=2, **PAD)
        ttk.Button(s, text="Set", command=lambda: self.job(self.set_modlev)).grid(row=r, column=3, sticky="we", **PAD)
        r += 1
        ttk.Label(s, text="RF power (%)").grid(row=r, column=0, sticky="w", **PAD)
        ttk.Spinbox(s, from_=0, to=100, increment=5, textvariable=var("rfpow", "10"), width=6).grid(row=r, column=1, sticky="w", **PAD)
        ttk.Button(s, text="Read", command=lambda: self.job(self.read_rfpow)).grid(row=r, column=2, **PAD)
        ttk.Button(s, text="Set", command=lambda: self.job(self.set_rfpow)).grid(row=r, column=3, sticky="we", **PAD)

        t = ttk.LabelFrame(self.win, text="Test transmission (dummy load or clear frequency!)")
        t.pack(fill="x", padx=6, pady=4)
        ttk.Label(t, text="Signal").grid(row=0, column=0, sticky="w", **PAD)
        ttk.Combobox(t, textvariable=var("sig", "PRN (as the bursts)"), values=["PRN (as the bursts)", "Sine 1500 Hz"],
                     state="readonly", width=20).grid(row=0, column=1, sticky="w", **PAD)
        ttk.Label(t, text="Audio amplitude (0-1)").grid(row=1, column=0, sticky="w", **PAD)
        ttk.Scale(t, from_=0.02, to=0.95, variable=var("amp", 0.5, tk.DoubleVar), length=180).grid(row=1, column=1, sticky="w", **PAD)
        ttk.Label(t, textvariable=var("amp_txt", "0.50")).grid(row=1, column=2, sticky="w", **PAD)
        v["amp"].trace_add("write", lambda *a: v["amp_txt"].set(f"{v['amp'].get():.2f}"))
        ttk.Label(t, text="Duration (s, max 30)").grid(row=2, column=0, sticky="w", **PAD)
        ttk.Entry(t, textvariable=var("dur", "8"), width=6).grid(row=2, column=1, sticky="w", **PAD)
        self.btn_key = ttk.Button(t, text="Key + play test", command=self.test_tx)
        self.btn_key.grid(row=3, column=0, sticky="we", **PAD)
        ttk.Button(t, text="STOP (PTT off)", command=self.stop.set).grid(row=3, column=1, columnspan=2, sticky="we", **PAD)
        ttk.Button(t, text="Use this amplitude for Generate",
                   command=lambda: app.v["amplitude"].set(f"{v['amp'].get():.2f}")).grid(row=4, column=0, columnspan=3, sticky="we", **PAD)

        m = ttk.LabelFrame(self.win, text="Meters"); m.pack(fill="x", padx=6, pady=4)
        big = ("TkDefaultFont", 14, "bold")
        for i, (k, lab) in enumerate([("po", "Po"), ("alc", "ALC"), ("swr", "SWR"), ("alcmax", "ALC max (test)")]):
            ttk.Label(m, text=lab).grid(row=0, column=i, **PAD)
            ttk.Label(m, textvariable=var(k, "–"), font=big, width=9).grid(row=1, column=i, **PAD)
        ttk.Checkbutton(m, text="Live meters (rigctld)", variable=self.live, command=self.toggle_live).grid(
            row=2, column=0, columnspan=2, sticky="w", **PAD)
        ttk.Label(m, text="Goal: ALC 0 (no compression) with the wanted Po. Adjust amplitude, then MOD level.",
                  foreground="gray").grid(row=3, column=0, columnspan=4, sticky="w", **PAD)

    # ---------------------------------------------------------------- plumbing
    def log(self, msg):
        self.app.log("[rig] " + msg)

    def ui(self, fn):
        self.app.q.put(("call", fn))

    def snapshot(self):
        """Read every Tk variable in the GUI thread (worker threads must never touch Tk)."""
        c = {k: v.get() for k, v in self.v.items()}
        for k in ("rig", "device", "ptt_on", "tx_sched", "rigcmd"):
            c[k] = self.app.v[k].get()
        self.cfg = c
        return c

    def addr(self):
        return int(self.cfg["addr"], 16)

    def rigctld(self):
        host, port = (self.cfg["rig"].split(":") + ["4532"])[:2]
        return rc.RigCtld(host, int(port))

    def com_params(self):
        tok = self.cfg["rigcmd"].split()
        port = tok[tok.index("-r") + 1] if "-r" in tok else "COM10"
        baud = int(tok[tok.index("-s") + 1]) if "-s" in tok else 19200
        return port, baud

    def with_com(self, fn):
        """Run fn(serial transport) with the COM port free: pause the GUI's rigctld if it runs."""
        owned = self.app.rigctld_running()
        if owned:
            self.app.rigctld_stop(); time.sleep(0.5)
        port, baud = self.com_params()
        try:
            try:
                t = rc.CivSerial(port, baud)
            except ImportError:
                raise RuntimeError("pyserial missing: pip install pyserial")
            except Exception as e:
                raise RuntimeError(f"{port} busy or absent ({e}). If rigctld runs in a PowerShell window, "
                                   "close it and start it from this window instead.")
            try:
                return fn(t)
            finally:
                t.close()
        finally:
            if owned:
                self.app.rigctld_start(self.cfg["rigcmd"], self.cfg["rig"], log=self.log)

    # rigctld owned by the GUI
    def start_rigctld(self):
        c = self.snapshot()
        threading.Thread(target=lambda: self.app.rigctld_start(c["rigcmd"], c["rig"], log=self.log), daemon=True).start()

    def stop_rigctld(self):
        self.app.rigctld_stop(); self.log("rigctld stopped")

    def refresh_status(self):
        if not self.win.winfo_exists():
            return
        self.v["rigstat"].set("rigctld: running (GUI)" if self.app.rigctld_running() else "rigctld: not started here")
        self.win.after(1000, self.refresh_status)

    def job(self, fn):
        if self.busy:
            self.log("busy, wait"); return
        self.snapshot()

        def run():
            self.busy = True
            try:
                fn()
            except Exception as e:
                self.log(f"ERROR: {e}")
                if not isinstance(e, (RuntimeError, OSError)):
                    self.log(traceback.format_exc())
            finally:
                self.busy = False
        threading.Thread(target=run, daemon=True).start()

    # ---------------------------------------------------------------- settings
    def read_mode(self):
        r = self.rigctld()
        try:
            mode, bw = r.get_mode()
        finally:
            r.close()
        self.ui(lambda: self.v["mode"].set(f"{mode} ({bw} Hz)"))
        self.log(f"mode = {mode}, passband {bw} Hz" + ("" if mode == "PKTUSB" else "  <- not USB-D"))

    def set_mode(self):
        r = self.rigctld()
        try:
            r.set("M PKTUSB 0")
        finally:
            r.close()
        self.read_mode()

    def read_datamod(self):
        d1, d0 = self.with_com(lambda t: (rc.menu_read(t, self.addr(), rc.MENU_DATA1_MOD, 1),
                                          rc.menu_read(t, self.addr(), rc.MENU_DATA_OFF_MOD, 1)))
        txt = f"D1={rc.DATA_MOD.get(d1, d1)}, OFF={rc.DATA_MOD.get(d0, d0)}"
        self.ui(lambda: self.v["datamod"].set(txt))
        self.log("DATA MOD: " + txt)

    def set_datamod(self):
        def f(t):
            rc.menu_write(t, self.addr(), rc.MENU_DATA1_MOD, 3, 1)
            rc.menu_write(t, self.addr(), rc.MENU_DATA_OFF_MOD, 3, 1)
            return rc.menu_read(t, self.addr(), rc.MENU_DATA1_MOD, 1), rc.menu_read(t, self.addr(), rc.MENU_DATA_OFF_MOD, 1)
        d1, d0 = self.with_com(f)
        txt = f"D1={rc.DATA_MOD.get(d1, d1)}, OFF={rc.DATA_MOD.get(d0, d0)}"
        self.ui(lambda: self.v["datamod"].set(txt))
        self.log("DATA MOD set: " + txt)

    def read_modlev(self, raw=None):
        if raw is None:
            raw = self.with_com(lambda t: rc.menu_read(t, self.addr(), rc.MENU_USB_MOD_LEVEL, 2))
        pct = round(100 * raw / 255)
        self.ui(lambda: self.v["modlev"].set(str(pct)))
        self.log(f"USB MOD Level = {raw}/255 ({pct} %)")

    def set_modlev(self):
        pct = max(0, min(100, float(self.cfg["modlev"])))
        def f(t):
            rc.menu_write(t, self.addr(), rc.MENU_USB_MOD_LEVEL, round(pct * 2.55), 2)
            return rc.menu_read(t, self.addr(), rc.MENU_USB_MOD_LEVEL, 2)
        self.read_modlev(self.with_com(f))

    def read_rfpow(self):
        r = self.rigctld()
        try:
            x = r.level("RFPOWER")
        finally:
            r.close()
        self.ui(lambda: self.v["rfpow"].set(f"{100 * x:.0f}"))
        self.log(f"RF power setting = {100 * x:.0f} %")

    def set_rfpow(self):
        pct = max(0, min(100, float(self.cfg["rfpow"])))
        r = self.rigctld()
        try:
            r.set(f"L RFPOWER {pct / 100:.3f}")
        finally:
            r.close()
        self.read_rfpow()

    # ---------------------------------------------------------------- meters
    def read_meters(self, r):
        out = {}
        try:
            out["po"] = f"{r.level('RFPOWER_METER_WATTS'):.1f} W"
        except Exception:
            try:
                out["po"] = f"{100 * r.level('RFPOWER_METER'):.0f} %"
            except Exception:
                out["po"] = "n/a"
        for k, name, fmt in [("alc", "ALC", "{:.2f}"), ("swr", "SWR", "{:.2f}")]:
            try:
                out[k] = fmt.format(r.level(name))
            except Exception:
                out[k] = "n/a"
        return out

    def show(self, vals):
        self.ui(lambda: [self.v[k].set(x) for k, x in vals.items()])

    def toggle_live(self):
        if not self.live.get():
            self.live_flag.clear(); return
        self.snapshot()
        self.live_flag.set()
        if not self.app.rigctld_running():
            self.log("live meters need rigctld (start it above); the test transmission reads meters by itself")

        def loop():
            try:
                r = self.rigctld()
            except OSError as e:
                self.log(f"ERROR: rigctld: {e}"); self.live_flag.clear(); self.ui(lambda: self.live.set(False)); return
            try:
                while self.live_flag.is_set() and not self.closed:
                    if not self.busy:
                        self.show(self.read_meters(r))
                    time.sleep(0.4)
            finally:
                r.close()
        self.closed = False
        threading.Thread(target=loop, daemon=True).start()

    # ---------------------------------------------------------------- test transmission
    def test_signal(self, fs, seconds, amp):
        n = int(fs * seconds)
        if self.cfg["sig"].startswith("Sine"):
            x = np.sin(2 * np.pi * 1500.0 * np.arange(n) / fs)
        else:                                            # the real PRN waveform, repeated without gaps
            p = dict(fs=fs, chiprate=1500.0, code_bits=7, beta=0.35, span=8, tone=1500.0)
            js = self.cfg["tx_sched"]
            if os.path.isfile(js):
                q = pc.load_schedule(js)
                p.update({k: q[k] for k in ("chiprate", "code_bits", "beta", "span", "tone") if k in q})
            w, _ = pc.shaped_code(p)
            burst = w * np.cos(2 * np.pi * p["tone"] * np.arange(w.size) / fs)
            x = np.tile(burst, int(np.ceil(n / burst.size)))[:n]
        x = amp * x / np.max(np.abs(x))
        f = int(0.02 * fs)
        x[:f] *= np.linspace(0, 1, f); x[-f:] *= np.linspace(1, 0, f)
        return x.astype(np.float32)

    def test_tx(self):
        if self.busy:
            return
        try:
            dur = min(30.0, max(1.0, float(self.v["dur"].get())))
        except ValueError:
            dur = 8.0
        if not messagebox.askokcancel("Test transmission", f"Key the transmitter for {dur:.0f} s with a test "
                                      "signal?\nDummy load or clear frequency, identify your station.", parent=self.win):
            return
        c = self.snapshot()
        amp = float(c["amp"])
        dev = c["device"].strip() or None
        if dev is not None and dev.isdigit():
            dev = int(dev)
        ptt_on = c["ptt_on"].strip() or "T 1"
        self.stop.clear()

        def run():
            self.busy = True
            alcmax = 0.0
            rig, sd, keyed = None, None, False
            try:
                import sounddevice as sd
                fs = 48000
                x = self.test_signal(fs, dur, amp)
                try:                                   # rigctld if it answers, else direct CI-V
                    rig = ("rigctld", self.rigctld())
                except OSError:
                    port, baud = self.com_params()
                    rig = ("COM", rc.ComRig(port, baud, self.addr()))
                    self.log(f"rigctld not running: PTT and meters directly over CI-V on {port}")

                def ptt(on):
                    if rig[0] == "rigctld":
                        rig[1].set(ptt_on if on else "T 0")
                    else:
                        rig[1].ptt(on)

                def meters():
                    return self.read_meters(rig[1]) if rig[0] == "rigctld" else rig[1].meters()

                ptt(True); keyed = True
                self.log(f"TEST TX ON via {rig[0]} ({c['sig']}, amplitude {amp:.2f}, {dur:.0f} s)")
                time.sleep(0.15)
                sd.play(x, fs, device=dev)
                t0 = time.time()
                while time.time() - t0 < dur and not self.stop.is_set():
                    vals = meters()
                    try:
                        alcmax = max(alcmax, float(vals["alc"]))
                    except ValueError:
                        pass
                    vals["alcmax"] = f"{alcmax:.2f}"
                    self.show(vals)
                    time.sleep(0.3)
            except Exception as e:
                self.log(f"ERROR: {e}")
            finally:
                try:
                    if sd is not None:
                        sd.stop()
                except Exception:
                    pass
                if rig is not None:
                    try:
                        ptt(False)
                    except Exception as e:
                        self.log(f"ERROR releasing PTT: {e}  -> release it by hand!")
                    rig[1].close()
                self.busy = False
                self.log(f"TEST TX OFF, ALC max {alcmax:.2f}"
                         + ("  -> reduce amplitude or USB MOD Level" if alcmax > 0.02 else "  (no compression)"))
        threading.Thread(target=run, daemon=True).start()

    def close(self):
        self.stop.set()
        self.live_flag.clear()
        self.live.set(False)
        self.closed = True
        try:
            self.win.after(400, self.win.destroy)   # rigctld (owned by the main window) keeps running
        except tk.TclError:
            pass
