# Experiment of 31 December 2026, 21.180 MHz

Same station and settings as on [22 December](../2026-12-22/): Dominique Auprince F6EPY, France, IC-7610, 90 W peak, 3-element SteppIR,
half duplex, transmit latency 107 ms (fitted on the echo of 22 December). Runs of 120 s, then one of 1200 s.
The last run was made with the dial on 21 180.12 kHz. Kit 3.6; echo strength with kit 3.7.

## Files

| File | Content |
|---|---|
| `runs.csv` | the six runs |
| `data/HDSDR_20261231_114626Z_21180kHz_RF_strength.csv` | echo strength of the 20-minute run, one line per 20 s, written by the analyzer |
| `data/burst_histogram_read_from_plot.csv` | number of single bursts per dB, **read from the pixels of the analyzer's plot** |
| `make_strength_figure.py` | draws the figure and prints the trend and the comparison with the Rayleigh law |
| `echo_strength_20261231.png` | the figure |

```bash
cd experiment/2026-12-31
python make_strength_figure.py
```

## Reading the data with care

- `runs.csv` was typed from the program's screen; the `_profile.csv` and `_report.json` files are not here. Start times are approximate,
  except the last. `heading_status` = `planned`: the heading that was intended, not one that was noted. The SNR of the detected runs is the difference
  between the two second-lap limits displayed (per burst and relative to the first lap), except for the unidirectional run, where it was displayed.
- At 170° the echo is *not detected*: at least about 10 dB weaker than at 80°, estimated from the score in the expected window.
- `delay_ms` in the strength file is a fitted smooth curve, not one measurement per block. The absolute delay is not independent (see 22 December),
  and its difference of about 1 ms between the two days is not interpreted.
- The histogram counts bursts stronger than −5 dB only. Overlapping dots were separated by their darkness, so counts are approximate.
  The theoretical curves use the 20 s averages and the noise; no parameter is fitted.
- Weak lines crossing the threshold between 59 and 97 ms in the long run are leakage of the very strong echo, not other echoes.
