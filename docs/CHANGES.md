# Change log

"Simulation" figures below come from `simulate_capture.py`. Version 3.6 is the first one published here.

## v3.3 (22 Dec 2026): noise per delay, wrong-code control

* First on-air RTW run showed a noise pedestal just after the RX un-mutes (z 3-6 even with a wrong
  code). The noise is now normalised **per delay**, from 12 random "wrong" codes of the same length and
  shaping: they see the noise exactly like the true code but an echo only at its raw per-sample SNR, so
  a 10-20 ms spread echo is not absorbed. Level calibrated against the true code (median over delays);
  the threshold includes the uncertainty of the noise estimate.
* Simulation, rtw preset, 598 bursts, no echo, noise +3 dB after un-mute decaying in 30 ms:
  v3.2 gave 25-31 false detections per run, v3.3 gives 0 (4 seeds each, also 0 on flat noise and
  +1.5 dB bump). Spread echo (15 ms): z 10.8 (v3.2: 12.1) on flat noise, still detected on the bump.
* Built-in control: 4 more codes that were NOT transmitted go through the same search (Doppler included)
  and are drawn in grey on the Echoes tab. Each detection reports the control level within +-5 ms and
  whether it is ABOVE the control (CSV/JSON: control_z_local, above_control).
* Edges mode without TX latency: red banner on the plots, x-labels marked "uncalibrated", RTW bands
  extended by 40 ms toward short delays (hatched).
* GUI: Output WAV gets ".wav" automatically; Generate shows ✓/✗ next to the button and an error box;
  the log moved under the plots (always visible).

## v3.4 (22 Dec 2026): two-sided uncalibrated timing, remote SDR (KiwiSDR) support

* On air, an RTW1 candidate appeared at 165 ms displayed (edges, latency not entered): delays can be
  too LONG as well as too short. Banner and hatched RTW bands are now +-40 ms, labels "RTW1?"/"RTW2?".
  For the strongest RTW1 candidate the log prints the latency it would imply (not applied), and the
  RTW1/RTW2 self-calibration now prints the TX latency to enter (sign error of the old message fixed).
  Simulation with a +27 ms latency error: RTW1 163.0 / RTW2 301.4 displayed -> latency 104.6 ms ->
  re-analysed RTW1 138.39 ms, RTW2 276.78 ms (truth 138.4 / 276.8).
* Remote SDR without mute (e.g. KiwiSDR IQ, 12 kHz stereo WAV, PRN at +1500 Hz): new time reference
  `fold` (auto after tx and edges): |corr|^2 folded over 20 bursts, direct-signal phase per block
  (peak followed by the others within the listening window, range sidelobes rejected), then
  re-checked on the whole record. CW-ID slots placed from the direct-signal power per slot.
  Simulation, RTW1 at 138.4 ms: direct +20/0 dB -> tx mode; -10/-15/-20 dB -> fold; echo 138.3-138.4 ms
  z 31-44 in all cases, also with an echo 2 dB stronger than the direct signal. Direct -30 dB: only one
  peak, warning "may be an echo" (then delays are relative to that peak).
* simulate_capture.py: --mute 0 --direct_db X for a remote receiver.

## v3.5 (22 Dec 2026): noise varying in time (QRM), weighted integration

* On-air capture: RTW1 at 138.0 ms (latency 107 ms), but noise up between 140 and 240 s gave dozens of
  false detections with 3.2. The noise model is now separable, power(burst, delay) = nb(burst) x mu(delay),
  both fitted on the wrong codes; bursts are weighted 1/nb (clipped at 3) and the threshold uses a Gamma
  law with the same mean and variance as the weighted sum.
* A strong echo leaks into the wrong codes (raw per-sample SNR, spread over +-1 code length) and, with
  fading, would inflate the noise of exactly the bursts where it is strong. Its predicted leakage (per
  burst, from the measured echo power) is removed before the noise fit.
* Simulation, rtw, 598 bursts, +8 dB noise during 100 s, RTW1 -14 dB and RTW2 -27 dB (3 kHz):
  RTW2 detected in 4/4 seeds (z 7-14), sidelobes of RTW1 flagged "NOT above control".
  No echo, +10 dB noise during 100 s: v3.2 8-12 false detections per run, v3.5 none (4 seeds).
  Sea preset: echo z 607 (v3.2: 683), Bragg lines +-0.468 Hz at 23 dB.
* "Above control" is now LOCAL (+-5 ms): a strong echo also leaks into the control codes far away.
* Echoes plot: at most 8 labels (strongest, above control, 6 ms apart), other detections as small
  markers; y axis clipped when one echo dominates (value written on the plot).

## v3.6 (22 Dec 2026): timing drift, coherent RTW2 search, PTT on the audio clock

* 1200 s on-air capture: RTW1 drifted 138.2 -> 137.0 ms (about -1.2 us/s). A real path change at that
  rate would need ~25 Hz of Doppler, the echo is matched within +-1.4 Hz: instrumental. Cause (inferred):
  the PTT was timed on the PC clock while the code runs on the codec clock, and edges mode takes the
  burst times from the PTT edges.
* Analyzer, edges mode only: if a strong echo (z >= 30, above control) shows a significant linear delay
  drift (> 0.15 ms total and > 4 sigma) AND that drift would imply a Doppler larger than 2 grid steps,
  the burst times are corrected (P x (1 + slope)) and the analysis is re-run (twice the time). This
  shifts RTW1 and RTW2 alike. Never applied without a strong echo; reported (not corrected) in
  tx/fold modes, where the reference is the direct signal. Timing tab: echo delay per block, before
  and after. CLI: --no_drift_fix.
* Coherent search (--coh_s, default 4 s = 8 bursts with rtw): FFT per delay (2x zero padding),
  incoherent over blocks, Gamma threshold with Bonferroni over delays and FFT bins; Pfa shared with
  the incoherent search (each pfa/2). Range sidelobes of a stronger coherent echo are flagged.
* RTW2 window = RTW1 + 134..143 ms (latency-free). If no RTW2: 95 % upper limit in dB/burst and
  relative to RTW1.
* Range-Doppler: the spectrum used a fixed 4 ms delay window, which diluted a point echo by ~7 dB;
  it now uses the cells holding >= half the peak excess (point echo: 1-2 cells; sea: several ms).
* ptt_player.py: PTT targets from a robust fit of (sample index, DAC time) over the last ~3 min of
  callbacks, so the PTT follows the codec clock; logs the codec vs PC clock offset in ppm.
* Simulation 1200 s, PTT drift 1.19 ppm, fading coherence 3 s: drift measured -1.181 +- 0.010 us/s,
  RTW1 z 70 -> 165 after correction; RTW2 15 dB below RTW1 detected; 18 dB below: not detected,
  upper limit -14.1 dB rel. RTW1. Null session with drift and QRM: no correction, 0 detections in both
  searches. Coherent vs incoherent RTW2 z (300 s): 8.8/8.1 (coherence 1 s), 12.4/7.5 (3 s), 15.9/6.8 (10 s).

## v3.2 (21 Dec 2026)

* Automatic CW identification; edges timing when the receiver is muted more than half of the time.

## v3.0 (21 Dec 2026)

* First version with a true m-sequence code, delays referred to the transmitted burst and a stated false-alarm probability.

## v3.7 (31 Dec 2026): echo strength versus time

* New *Strength* tab, `_strength.png` and `_strength.csv`: SNR per burst of the main echo in dB for each block
  (`--block_s`, default 20 s) against UTC, single bursts in grey, and the echo and noise levels separately (dB re full
  scale of the IQ file, comparable between recordings only if the receiver gain was not changed). Works on existing recordings.
* The echo is read on a smooth delay track, not at each block's own maximum, which would bias weak blocks upward. Blocks
  below 2 sigma are shown as 95 % upper limits. Error bars cover noise only, not fading within the block.
* Simulator: `--fade period_s,depth_db` adds a known slow fading.
* Simulation, 600 s, 12 dB peak-to-peak fading, 1.9 us/s timing drift, +6 dB noise for 100 s: echo level range measured
  12.3 dB, median block error 0.2 dB, largest 1.9 dB (in a fade). Constant echo at 2.7 dB/burst: 1.8 dB
  peak-to-peak scatter between blocks, from noise alone. No echo: no strength output.
* First on-air use: 20-minute recording of 31 December 2026 (start 11:46 UTC).
* `delay_ms` in `_strength.csv` is the fitted smooth track, not an independent measurement per block.
