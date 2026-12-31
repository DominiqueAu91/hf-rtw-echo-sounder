# HF round-the-world echo sounder

Send a short coded burst on 15 m with an ordinary amateur station, listen, and look for your own signal
coming back about 0.14 s later after a full trip around the Earth.

![Detection at 290°, none at 200°, detection again at 290°](experiment/2026-12-22/rtw_echo_21MHz_20261222.png)

This repository holds everything behind the experiment made by Dominique Auprince F6EPY (France) on 22 and 31 December 2026 on
21.180 MHz: the software, the processed measurements, the scripts that draw the figures, and the article.

- **Read the story:** [`article/index.qmd`](article/index.qmd), written for radio amateurs, no signal-processing background needed.
- **Repeat it:** [`docs/REPLICATE.md`](docs/REPLICATE.md), step by step: a test that needs no radio, the Icom USB drivers and HDSDR, then the experiment.
- **Check the numbers:** [`experiment/2026-12-22/`](experiment/2026-12-22/), data files and the script that recomputes the table and figure;
  [`experiment/2026-12-31/`](experiment/2026-12-31/), second day, with the strength of the echo over 20 minutes.

## Result in short

**22 December 2026**

| Start (UTC) | Antenna | Bursts used | Echo | Score z (threshold) | SNR per burst, after decoding |
|---|---|---|---|---|---|
| 13:38 | 290° | 564 | detected | 70.7 (5.3) | +5.2 dB |
| 13:49 | 200° | 598 | not detected | 2.5 (5.3) | below −7.5 dB (95 %) |
| 13:57 | 290° | 596 | detected | 97.7 (5.3) | +6.3 dB |
| 14:17 (20 min) | 300° | 2398 | detected | 139.6 (5.1) | +4.8 dB |

The second lap was not detected: at least 15.7 dB weaker than the first (95 % limit, 20-minute run).

**31 December 2026** (values read from the program's screen)

| Time (UTC) | Antenna | Bursts used | Echo | Score z (threshold) | SNR per burst, after decoding |
|---|---|---|---|---|---|
| 10:25 | 80° | 238 | detected | 55 (5.5) | +5.6 dB |
| 10:30 | 170° | 238 | not detected | below 4 (5.5) | below about −5 dB |
| 10:35 | 80° | 238 | detected | 51 (5.5) | +5.4 dB |
| 11:35 | 85° (planned) | 238 | detected | 69 (5.5) | +6.6 dB |
| 11:40 | 85° (planned), unidirectional | 238 | detected | 22 (5.5) | +1.7 dB |
| 11:46 (20 min) | 88° (planned) | 2398 | detected | 355 (5.1) | +8.7 dB |

The second lap was again not detected: at least 20.0 dB weaker than the first.

**The delay of about 138 ms is not an independent measurement.** The transmit latency of the station (107 ms)
was fitted on the echo itself. The evidence is the sharp coded echo and the antenna on/off/on test, not the
absolute delay.

## Contents

| Folder | Content |
|---|---|
| [`kit/`](kit/) | Python software, version 3.7: burst generator, transmitter control, analyzer, simulator, graphical interface |
| [`experiment/2026-12-22/`](experiment/2026-12-22/) | Burst schedules, processed data, results table, figure and its script |
| [`experiment/2026-12-31/`](experiment/2026-12-31/) | Second day: table of runs, echo strength data, figure and its script |
| [`article/`](article/) | Quarto article and the script of its explanatory figures |
| [`docs/`](docs/) | Replication guide, change log |
| [`tests/`](tests/) | End-to-end checks, no radio needed |

The raw IQ recordings are not here: the 20-minute file alone exceeds GitHub's 100 MB limit. The published data
start at the analyzer's output, so the figure and table can be recomputed but the detection itself cannot be
re-run from this repository. The simulator produces recordings of the same format.

## Quick start without a radio

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows;  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python tests/test_kit.py        # about one minute
```

## What was tested on the air, and what was not

| Function | Status |
|---|---|
| `rtw` preset, transmit chain, `edges` timing, echo detection, drift correction | used on the air with an IC-7610 |
| `tx` and `fold` timing modes (transmitted signal visible in the recording, remote receivers) | simulation only |
| `bs` preset (backscatter) | simulation only |
| `sea` preset (sea-surface echoes) | simulation only, **no sea echo observed so far** |
| Transmit timing locked to the sound-card clock (new in 3.6) | used on the air on 31 December; a timing drift of up to about 2 µs/s was still present, cause not established |
| Echo strength versus time (new in 3.7) | checked in simulation, then used on one 20-minute on-air recording (31 December) |
| Any transceiver other than the IC-7610 | not tested |

## Licence

Code (`*.py`): [MIT](LICENSE). Text, figures and data: [CC BY 4.0](LICENSE-CC-BY-4.0.txt), credit "Dominique Auprince F6EPY".
Coastlines in `article/data/`: Natural Earth, public domain.

The software and texts were written with the help of an AI assistant (Claude); the station, the
transmissions and the observations are those of Dominique Auprince F6EPY.
