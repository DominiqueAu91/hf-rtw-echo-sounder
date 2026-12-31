# Software reference (kit 3.7)

Half-duplex HF echo sounder for an IC-7610 (or another rig driven by Hamlib) and an IQ recorder such as HDSDR.
To repeat the experiment, start with [`docs/REPLICATE.md`](../docs/REPLICATE.md). This page describes the options.
Only the `rtw` preset with `edges` timing has detected echoes on the air; the rest was validated in simulation.

## Files

| file | role |
|---|---|
| `prn_common.py` | m-sequences (self-checked at import), RRC, schedule I/O, shared by every script |
| `make_bursts.py` | burst WAV for the 7610 USB audio + `.json` schedule |
| `ptt_player.py` | plays the WAV, keys PTT via `rigctld`, timed on the sound card DAC clock |
| `analyze.py` | IQ recording → echo detections with a stated false-alarm probability |
| `simulate_capture.py` | synthetic IQ recording to test everything before going on air |
| `gui.py`, `rig_setup_gui.py`, `rig_control.py` | graphical interface, rig and audio setup |

Dependencies: see `requirements.txt` at the root of the repository.

## Session

```bash
# 1. bursts: 127-chip m-sequence @ 1500 chip/s on a 1500 Hz sub-carrier (490-2510 Hz)
python make_bursts.py --preset rtw --total_s 300 --callsign YOURCALL --out rtw.wav   # -> rtw.wav + rtw.json

# 2. rig: USB-D, DATA MOD = USB, PROC/EQ off, ALC barely moving, AGC FAST, NB/NR off
rigctld -m 3078 -r COM10 -s 19200     # COM port and speed = the 7610 "CI-V USB" settings
rigctl -m 2 -r localhost:4532 f       # check: prints the dial frequency

# 3. HDSDR: source = IC-7610 IQ, Record RF (Winrad), START RECORDING FIRST, then:
python ptt_player.py rtw.json --device 9     # index of the USB Audio CODEC *output*, see:
# python -c "import sounddevice as sd; print(sd.query_devices())"

# 4. analysis (offset = dial + tone - HDSDR LO, for USB)
python analyze.py <hdsdr>_RF.wav --schedule rtw.json --dial_hz 28074000 --lo_hz 28080000
```

Outputs: `_echoes.png` (integrated delay profile + delay/time map), `_timing.png`,
`_detections.csv`, `_profile.csv`, `_report.json`, and if an echo is detected `_strength.png` and `_strength.csv`
(echo strength versus time, block length `--block_s`).

## Presets

| preset | code | ON | period | observable delays (sim., 7610-like T/R) |
|---|---|---|---|---|
| `rtw` | 127 chips | 90 ms incl. RRC tails | 500 ms | ~55–360 ms: RTW1 (≈136–141 ms) and RTW2 (≈273–282 ms) entirely in the listening window |
| `bs` | 31 chips | 26 ms | 200 ms | ~42–124 ms: multi-hop backscatter only |

**Hard limit of half duplex:** no echo shorter than the T/R recovery time (PTT tail + relay +
CAT + AGC, ~40–60 ms with a relay rig) can be seen, whatever the code. Single-hop backscatter
(τ ≈ 13–30 ms, 2000–4500 km) needs true QSK or a separate RX. Measure your own recovery
time: it appears directly in `_echoes.png` as the start of the curve.

Relay wear: `rtw` = 7200 T/R cycles per hour, `bs` = 18 000/hour. Keep sessions short.

## Time reference (`--tref`)

* `tx` (default via `auto`): the transmitted bursts are found **in the IQ recording**
  (leakage / TX monitor). Exact, clock drift measured (sim: 0.006 ms RMS residual). Absorbs PC
  audio latency, PTT jitter and sound-card drift. **First test to do:** 10 s into a dummy load,
  run `analyze.py`. If it prints `time reference: tx`, this is your mode.
* `edges`: if the 7610 IQ is fully muted while transmitting, the burst schedule is fitted to
  the start of the mute holes, then `--tx_latency_ms` is added. This constant must be measured
  once on your set-up; uncalibrated, the delay is off by the CAT/mute latency (sim.: −17 ms).
  Even calibrated it carries a ~2 ms bias from edge detection, so `tx` is strongly preferred.

## Detection

Per burst and per delay, the matched-filter power is divided by its exact expected noise
(taking into account the blanked part of a partially hidden echo), so noise follows Exp(1).
Summed over N bursts it follows Gamma(N,1): the threshold gives the stated `--pfa` over the
whole delay × Doppler search. No `--sigma` to tune, no gate, no offset derived from the RTW
itself. Simulation: no false alarm in 3 echo-free runs at Pfa = 10⁻³; RTW1 at −22 dB SNR in
3 kHz detected at z = 37 (true 138.40 ms, measured 138.42 ms), RTW2 at −28 dB detected at z = 7.

Delay → distance: path = c·τ (RTW); backscatter ground range ≈ c·τ/2 (straight-line approx.,
group path slightly longer than ground range). 1 ms = 300 km of path = 150 km of range.

## GUI

```bash
python gui.py
```

One window (Tkinter + matplotlib, nothing extra to install) for the three steps:
**Generate** (shows one burst: waveform, audio spectrum against the SSB filter, code
autocorrelation), **Transmit** (play + synchronous PTT; *Dry run* without rig; **STOP always
releases PTT**, and a confirmation is asked before keying), **Analyze** (IQ file, dial/LO or
offset, time reference). Plot tabs, each with zoom/pan:

* *Signal*: power of the whole recording with the detected bursts, and a zoom on 3 periods
  (TX/mute, T/R recovery, where RTW1/RTW2 echoes would arrive).
* *Spectrum*: IQ spectrum with the expected PRN band (checks the offset and I/Q swap).
* *Burst period*: average of all periods before correlation.
* *Echoes*: integrated delay profile with the false-alarm threshold.
* *Delay–time*: echo strength versus recording time.
* *Strength*: SNR per burst of the main echo (RTW1 if detected, else the strongest) in blocks of *Map block* seconds,
  in dB, against UTC. The lower panel separates the echo level from the noise level, so that a rise in noise is not
  taken for fading. UTC comes from the HDSDR file name (`HDSDR_yyyymmdd_hhmmssZ_...`); renamed files get a time in seconds.
  The *Delay–time* colours saturate at z = 6: read fading here, not there.
* *Timing*: burst timing fit residuals and clock drift.

*Save results* writes the same PNG/CSV/JSON files as `analyze.py`.

## Sea-surface backscatter (Bragg lines): preset `sea`

**Validated in simulation only.** No sea echo has been observed with it yet.

```bash
python make_bursts.py --preset sea --total_s 300 --callsign YOURCALL --out sea.wav       # 31 chips every 250 ms
python analyze.py <hdsdr>_RF.wav --schedule sea.json --dial_hz 21180000 --lo_hz 21180000 \
       --cit_s 51.2 --guard_ms 10                                     # GUI: "Doppler CIT (s)" = 51.2
```

* PRF 4 Hz → unambiguous Doppler ±2 Hz; CIT 51.2 s → 0.02 Hz resolution; spectra of 4–6 CITs
  are averaged. First-order Bragg lines at ±√(g·f/πc) = ±0.470 Hz at 21.18 MHz. The ionosphere
  shifts both lines together: the signature is the **pair spacing 2·f_B = 0.94 Hz**; their
  amplitude ratio gives the wind direction relative to the beam.
* The audio sub-carrier restarts at every burst; the analyzer removes that phase using the
  fitted burst times, so slow-time coherence only depends on the rig keeping its TX/RX
  oscillator phase across T/R switching (to be verified on air: sharp lines = coherent).
* Half-duplex blind zone: delays shorter than ~40–45 ms (ground range < ~6000 km) are hidden
  by TX + T/R recovery. 2-hop sea echoes from the South Atlantic (7000–10 000 km, τ ≈ 48–70 ms)
  are in the visible window. Check the real recovery in the *Burst period* tab, then lower
  `--guard_ms` (10 ms in simulation).
* Simulation (muted RX, edges timing, sea echo at −16/−24 dB in 3 kHz spread over 62–77 ms):
  Bragg pair recovered at +0.62/−0.32 Hz, +10 dB over noise; echo-free run: nothing above +3 dB.
* 31-chip aperiodic code: range sidelobes ≈ −15 dB around a very strong echo.
* Relay wear: 14 400 T/R cycles per hour. Keep sessions to 5–10 minutes.

## Audio / rig setup window (remote IC-7610)

Button **0. Audio / rig setup** in `gui.py` (module `rig_setup_gui.py`, CI-V helpers in `rig_control.py`):

* Mode: read / set USB-D1 (`M PKTUSB`).
* DATA MOD source: read / set DATA1 MOD (`1A 05 0092`) and DATA OFF MOD (`0091`) = USB.
* USB MOD Level (`1A 05 0089`, 0–255 shown in %) and RF power (`L RFPOWER`): read / set.
* Test transmission: the PRN itself (continuous) or a 1500 Hz sine, chosen audio amplitude,
  1–30 s, confirmation before keying, STOP always sends `T 0`. Po / ALC / SWR read every 0.3 s,
  ALC maximum reported. "Use this amplitude for Generate" copies it to panel 1.
* Start rigctld **from this window** (command line field, remembered). Mode, power, PTT and
  meters use standard rigctld commands. The 1A 05 menu items go straight to the COM port
  (`pip install pyserial`): the GUI pauses its own rigctld for about a second, then restarts
  it. A rigctld started from a PowerShell window keeps the port busy: close it first.
  rigctld output is written to `rigctld.log`.
* If rigctld is not running, the test transmission keys and reads the meters directly over
  CI-V on the COM port: PTT `1C 00 01/00`, Po `15 11` (W* = % of 100 W, approximate),
  SWR `15 12`, ALC `15 13` (IC-7610 CI-V Reference Guide scales).
* Tested against a simulated rigctld only; meter names are hamlib's (`RFPOWER_METER_WATTS`,
  `ALC`, `SWR`).

## Automatic CW identification (v3.2)

`make_bursts.py --callsign F5XXX` (GUI: "Callsign (CW ID)") inserts `DE F5XXX F5XXX` in Morse,
20 wpm, on the same audio sub-carrier (1500 Hz), at the start, every `--id_interval_s` (GUI: minutes,
default 10) and at the end. Each ID is keyed as one PTT period.

* The ID takes whole slots of the burst grid, plus one silent slot so its echoes die out before the next
  burst. The grid stays strictly periodic; the schedule lists the ID slots (`skip`, `id_events`).
* The analyzer places the recording on the slot grid (the ID gaps identify the position even if HDSDR
  starts mid-session), drops and blanks the ID slots, and leaves the time fit unaffected: in edges mode a
  keyed period much longer than a burst is ignored. The coherent Doppler processing keeps a uniform
  slow-time grid (ID slots = zeros, noise normalisation corrected).
* No callsign = dry run only: the GUI and `ptt_player.py` refuse to key the rig.
* Also fixed in 3.2: edges timing when the RX is muted more than 50 % of the time (sea preset, 250 ms
  period); blanking now uses the RX level measured in the listening windows (mute, TX leak and overload).

## Screenshots

Interface with a simulated recording (an earlier version, the layout has changed slightly):

![Analysis window, simulated data](../docs/images/gui_simulated_echoes.png)

Rig and audio setup window:

![Rig setup window](../docs/images/gui_rig_setup.png)

Simulated sea echo, range-Doppler map:

![Range-Doppler map, simulated data](../docs/images/simulated_sea_rangedoppler.png)
