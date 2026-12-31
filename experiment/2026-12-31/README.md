# Experiment of 31 December 2026, 21.180 MHz

Same station and settings as on [22 December](../2026-12-22/): Dominique Auprince F6EPY, France, IC-7610, 90 W peak, 3-element SteppIR,
half duplex, transmit latency 107 ms (fitted on the echo of 22 December). Runs of 120 s, then one of 1200 s.
The last run was made with the dial on 21 180.12 kHz. Kit 3.6; echo strength with kit 3.7.

## Files

| File | Content |
|---|---|
| `data/*_profile.csv`, `data/*_report.json` | analyzer output of five runs, same columns as on 22 December |
| `make_rtw_figure.py` | recomputes `runs.csv` and draws the detection figure |
| `runs.csv`, `rtw_echo_21MHz_20261231.png` | the table of the six runs and the figure |
| `data/HDSDR_20261231_114626Z_21180kHz_RF_strength.csv` | echo strength of the 20-minute run, one line per 20 s, written by the analyzer |
| `data/HDSDR_20261231_113850Z_21180kHz_RF_strength.csv` | the same for the unidirectional run |
| `data/burst_histogram_read_from_plot.csv` | number of single bursts per dB, **read from the pixels of the analyzer's plot** |
| `make_strength_figure.py` | draws the figure and prints the trend and the comparison with the Rayleigh law |
| `echo_strength_20261231.png` | the figure |

```bash
cd experiment/2026-12-31
python make_rtw_figure.py
python make_strength_figure.py
```

## Reading the data with care

- All runs were made at 85°, except the control, 90° further, at 175°.
- The unidirectional run (11:38:50 UTC) has a report and a strength file, but no profile file. Its strength in 20 s blocks varies from −0.7 to
  +4.4 dB; their scatter gives about ±1 dB on the mean of the run, hence on its 4.9 dB difference with the run before.
- At 175° the echo is *not detected*: at least 11 dB weaker than in the two runs around it (95 %).
- `timing_slope_us_per_s` is the slope of the echo delay before any correction. The analyzer corrected it in the 11:33 run only.
- `delay_ms` in the strength file is a fitted smooth curve, not one measurement per block. The absolute delay is not independent (see 22 December),
  and its difference of about 1 ms between the two days is not interpreted.
- The histogram counts bursts stronger than −5 dB only. Overlapping dots were separated by their darkness, so counts are approximate.
  The theoretical curves use the 20 s averages and the noise; no parameter is fitted.
- Weak lines crossing the threshold between 59 and 97 ms in the long run are leakage of the very strong echo, not other echoes.
