# Experiment of 22 December 2026, 21.180 MHz

Station: Dominique Auprince F6EPY, France. IC-7610, 90 W peak (about 35 W average during a burst, calculated from the ideal
waveform, not measured), 3-element SteppIR in bidirectional mode, half duplex. Dial 21.180 MHz USB, signal
between 21 180.5 and 21 182.5 kHz. HDSDR recorded the IQ output of the transceiver.

The transmissions used the player of kits 3.2 to 3.5; the four recordings of the figure were then all re-analyzed
with kit 3.6, the version in `kit/`.

## Files

| File | Content |
|---|---|
| `rtw300.json`, `rtw1200.json` | burst schedules: 598 bursts (5 min) and 2398 bursts (20 min), CW identification slots |
| `data/*_profile.csv` | score, threshold, number of bursts and wrong-code control for every delay |
| `data/*_report.json` | timing fit, detections, drift, second-lap limit, schedule |
| `data/*_detections.csv` | detections only (not saved separately for 13:38; they are in its report) |
| `make_rtw_figure.py` | recomputes the results table and the figure from `data/` |
| `rtw_echo_21MHz_20261222*` | the figure (PNG, PDF) and the table (CSV) it produces |

```bash
cd experiment/2026-12-22
python make_rtw_figure.py data .
```

## Recordings

File names carry the start time in UTC.

| Recording | Antenna | Remark |
|---|---|---|
| 132629Z | near 290°, not noted exactly | first detection, analyzed with kit 3.2 and **no latency entered**. Its delay reads 164.99 ms because the software then assumes 80 ms. Reading this echo as one lap (138 ms) gives the 107 ms used below. Not in the figure. |
| 133810Z | 290° | kit 3.6, latency 107 ms |
| 134920Z | 200° | kit 3.6, latency 107 ms |
| 135725Z | 290° | kit 3.6, latency 107 ms |
| 141714Z | 300° | kit 3.6, latency 107 ms, 20 minutes |

## Columns of `*_profile.csv`

`delay_ms` delay after the start of the burst; `zscore` detection score (standard deviations above noise);
`threshold_z` detection threshold; `bursts` bursts usable at that delay; `best_doppler_hz` best Doppler cell;
`noise_rel_db` noise relative to the average; `control_max_z` highest score of four codes that were not transmitted.
Empty delays (`nan`) are those hidden by the transmission. The 13:26 file, older version, lacks the last two columns.

## Reading the results with care

- The absolute delay depends on the 107 ms latency, fitted on the echo. It is not a measurement of the path.
- A timing drift of about 1 µs/s was measured on the echo and removed. A real path change that fast would shift
  the echo by about 20 Hz, and none was seen. The likely cause is the PC clock (PTT) against the sound-card clock
  (code); this cause is inferred, not demonstrated.
- At 200° the echo is *not detected*, which is not the same as absent: it is at least 12.7 dB weaker than at 13:38.
- Single delays below about 60 ms sometimes cross the threshold but stay below the wrong-code control
  (`above_control: false`). They are not echoes.
