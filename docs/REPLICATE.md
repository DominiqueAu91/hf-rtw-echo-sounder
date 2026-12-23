# Repeating the experiment

You need an HF transceiver with USB audio and computer control, a receiver that records IQ, and a rotatable
antenna if possible. The kit was used on the air with an Icom IC-7610 under Windows only.

## 1. Before transmitting

- **Licence and band plan.** This is a 2 kHz wide digital signal, sent by a program. Check that your licence, your
  national rules and the band plan allow it on the chosen frequency, and stay at the controls.
- **Identification.** The software sends your callsign in CW at the start, every 10 minutes and at the end, and refuses
  to key the transmitter without a callsign. Check that this interval satisfies your rules.
- **Not a secret code.** The code is a standard sequence, published here with the software.
- **Listen first**, on the whole 2 kHz, and stop if someone needs the frequency.
- **Heat.** The transmitter is keyed about 36 % of the time and sends power 18 % of the time.
  Long or repeated runs still heat the final stage. Start with 5 minutes and moderate power, and watch temperature.
- **Relays.** The rig switches between transmit and receive twice per second: about 7200 cycles per hour. Keep sessions
  short, and do not leave a linear amplifier in line unless it is made for this.

## 2. Install (Windows)

1. Install [Python](https://www.python.org/downloads/) (3.10 or later) and tick *Add to PATH*.
2. Download this repository (green *Code* button, *Download ZIP*) and unzip it.
3. In a PowerShell window opened in that folder:

   ```powershell
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   .venv\Scripts\python tests\test_kit.py
   ```

   Four lines starting with `ok` mean that the software works, simulated echo included.
4. Install [Hamlib](https://github.com/Hamlib/Hamlib/releases). It provides `rigctld`, which keys the rig.

### Drivers and HDSDR for the IC-7610

The IC-7610 needs **two USB cables and two different drivers**:

| Rear port | Carries | Driver |
|---|---|---|
| [USB 1] | transmit audio and rig control (COM ports) | [Icom USB Driver](https://www.icomjapan.com/support/firmware_driver/1974/), version 1.30 |
| [USB 2] (USB 3.0, blue) | the received IQ signal | [USB I/Q Package for HDSDR](https://www.icomjapan.com/support/firmware_driver/1956/), version 1.00 |

Versions are those on Icom's site in December 2026. Take the driver pages that name the IC-7610: Icom's newer USB drivers are for other
models.

**Leave both USB cables unplugged until step 5.** The drivers must be installed first.

1. Check the radio's firmware. The [USB 2] port needs version 1.20 or later;
   [Icom's firmware page](https://www.icomjapan.com/support/firmware_driver/?keyword=7610&open=tab2&type=5#download_result) has the updates.
2. Install the **Icom USB Driver**, following its [installation guide](https://www.icomjapan.com/support/manual/1768/).
3. Install **[HDSDR](https://www.hdsdr.de/)**. Do not start it yet.
4. Install the **USB I/Q Package for HDSDR**: unzip it and run `setup64.exe` (`setup32.exe` on 32-bit Windows), and accept the
   Windows driver prompt. It installs the IQ driver and `ExtIO_IC7610.dll`, the file that lets HDSDR talk to the radio. This
   file must be in HDSDR's own folder, so if you installed HDSDR elsewhere than the default, give that folder to the installer.
   Icom's [guide](https://www.icomjapan.com/support/manual/1787/) shows each screen.
5. Turn the radio **off**, connect both cables directly to the PC (no hub; a USB 3.0 port and a short USB 3.0 cable for [USB 2]), then
   turn it on.
6. Open the Windows Device Manager and check:
   - under *Universal Serial Bus controllers*: **IC-7610 I/Q OUT Port**. If it is missing, reinstall the I/Q package;
   - under *Ports (COM & LPT)*: the radio's COM ports. Note their numbers, one of them is used in section 3;
   - under *Sound* / *Audio*: a **USB Audio CODEC** output. That is where the bursts are sent.

Icom lists Windows 7, 8.1 and 10 for the I/Q package. **It also works under Windows 11**, which was used for this experiment. With another receiver, use the ExtIO file named on
[HDSDR's hardware page](https://www.hdsdr.de/hardware.html).

### HDSDR settings

1. Start HDSDR and select the IC-7610 as input. The *ExtIO* button opens *IC-7610 I/Q Settings*.
2. Choose the MAIN receiver and set the **sampling rate to 30 kHz**, as in this experiment. The default, 1.92 MHz, is far more than needed: a 5-minute
   recording would take about 2.3 GB instead of 36 MB, and the analyzer would probably run out of memory.
3. Set the **LO** frequency to the rig's dial frequency (21 180.000 kHz here) and keep it there for the whole recording. The analyzer
   needs this value (`--lo_hz`).
4. In the recording options, select **RF** and WAV. The *RF* recording contains the IQ signal; an *AF* recording is only audio and
   cannot be used.

## 3. Set the rig (IC-7610)

- Data mode USB-D1, modulation input for DATA = USB.
- Speech processor and transmit equaliser off, noise blanker and noise reduction off.
- Adjust the audio level so that the ALC barely moves: ALC distorts the code.
- Close any other program using the rig's serial port (logging software, remote control).

```powershell
rigctld -m 3078 -r COM10 -s 19200        # 3078 = IC-7610; use your own COM port and the CI-V speed set in the radio
```

`python kit\gui.py` opens a window for the same steps; button **0** reads and sets these items.

## 4. Test on a dummy load

```powershell
.venv\Scripts\python kit\make_bursts.py --preset rtw --total_s 300 --callsign YOURCALL --out rtw.wav
.venv\Scripts\python -c "import sounddevice as sd; print(sd.query_devices())"   # find the rig's USB output
```

Start recording in HDSDR **first** (*Record RF*, WAV), then transmit:

```powershell
.venv\Scripts\python kit\ptt_player.py rtw.json --device 9       # 9 = the index found above
.venv\Scripts\python kit\analyze.py recording_RF.wav --schedule rtw.json --dial_hz 21180000 --lo_hz 21180000
```

The line `time reference:` tells how your receiver behaves:

- `tx`: your own bursts are visible in the recording. Delays need no calibration. (This mode was tested in simulation only.)
- `edges`: the receiver is silent while you transmit, as on the IC-7610. Timing then comes from these silences, and
  your **transmit latency** must be known.

## 5. The number you must find for your own station

The latency is the time between the start of the receiver's silence and the start of the code on the air. It depends on
the radio, the PC, the sound driver and the software. **The 107 ms of this experiment is valid for that station only**, and
was itself deduced from the echo.

Ways to obtain it, best first:

1. Record your transmission with a second receiver whose own delay is known, and compare it with the IC-7610 recording.
2. Detect both the first and the second lap: the second minus the first is one lap, whatever the latency. The analyzer
   then prints the latency to enter.
3. Assume that the first strong echo is one lap, as here. This gives a consistent display but no independent delay.

Without a latency the analyzer assumes 80 ms and marks the plots "uncalibrated". Look for the echo within ±40 ms of 138 ms.

## 6. On the air

1. Choose the highest band that is still open, in daylight. 21 MHz worked here in early afternoon in December.
2. Point the antenna 90° away from the Sun's azimuth: that is the circle that stays furthest from the point where the Sun
   is overhead, where absorption is highest. Expect the best direction to turn with the Sun.
3. If the antenna can be made bidirectional, do so: the signal comes back from the *opposite* direction.
4. Transmit 5 minutes, analyze.
5. If an echo shows up, turn the antenna by 90°, repeat, then come back. Keep every other setting unchanged. This
   on/off/on test is what turns a peak on a screen into evidence.

## 7. Traps

- The analyzer also searches with four codes that were never transmitted (grey curve). A peak that does not rise above
  them is not an echo.
- Half duplex hides everything shorter than about 55 ms.
- Do not rely on the waterfall alone: something at the burst rhythm was also visible there with the antenna at 200°, where
  the decoder found no echo.
- "Not detected" is a result too. Please note it, with azimuth, time and power.

Results from other stations are welcome as GitHub issues: callsign, locator, date, frequency, antenna, azimuth, power, and the
`_report.json` and `_profile.csv` files.
