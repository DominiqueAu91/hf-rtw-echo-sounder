#!/usr/bin/env python3
"""Shared PRN / pulse-shaping / schedule code for the HF backscatter & RTW kit v3.

Every script imports the SAME functions, so TX and RX can never disagree on the code.
"""
import json
import numpy as np

# Primitive feedback polynomials x^n + x^t + ... + 1, given as exponent lists.
# Each one is verified at import time to give a maximal-length sequence (2^n - 1).
PRIMITIVE = {5: (5, 3), 6: (6, 5), 7: (7, 6), 8: (8, 6, 5, 4), 9: (9, 5), 10: (10, 7)}

C_KM_S = 299792.458


def mseq(nbits, taps=None, seed=1):
    """Maximal-length sequence (+1/-1), length 2^nbits - 1, Fibonacci LFSR.

    taps are polynomial exponents, e.g. (7, 6) for x^7 + x^6 + 1.
    """
    taps = tuple(taps or PRIMITIVE[nbits])
    if taps[0] != nbits:
        raise ValueError("first tap must equal nbits")
    n = nbits
    state = seed & ((1 << n) - 1)
    if state == 0:
        raise ValueError("seed must be non-zero")
    out = np.empty((1 << n) - 1, dtype=np.int8)
    for i in range(out.size):
        out[i] = state & 1
        fb = 0
        for t in taps:
            fb ^= (state >> (n - t)) & 1
        state = (state >> 1) | (fb << (n - 1))
    return 2.0 * out.astype(float) - 1.0


def check_mseq(nbits, taps=None):
    """True if the sequence has the ideal two-valued periodic autocorrelation (N, -1)."""
    s = mseq(nbits, taps)
    S = np.fft.fft(s)
    ac = np.round(np.fft.ifft(S * np.conj(S)).real).astype(int)
    return ac[0] == s.size and np.all(ac[1:] == -1)


for _n, _t in PRIMITIVE.items():
    assert check_mseq(_n, _t), f"polynomial {_t} is not primitive"


def rrc(beta, sps, span):
    """Root-raised-cosine taps, unit energy, length span*sps+1."""
    N = span * sps
    t = np.arange(-N / 2, N / 2 + 1) / sps
    h = np.zeros_like(t)
    for i, ti in enumerate(t):
        if ti == 0:
            h[i] = 1 - beta + 4 * beta / np.pi
        elif beta and abs(abs(ti) - 1 / (4 * beta)) < 1e-12:
            h[i] = (beta / np.sqrt(2)) * ((1 + 2 / np.pi) * np.sin(np.pi / (4 * beta))
                                          + (1 - 2 / np.pi) * np.cos(np.pi / (4 * beta)))
        else:
            h[i] = (np.sin(np.pi * ti * (1 - beta)) + 4 * beta * ti * np.cos(np.pi * ti * (1 + beta))) \
                   / (np.pi * ti * (1 - (4 * beta * ti) ** 2))
    return h / np.sqrt(np.sum(h ** 2))


def shaped_code(p, chips=None):
    """Baseband RRC-shaped code, one full period, with the filter tails (real, float).

    Sample 0 of the returned array is the start of the filter's leading tail; the
    first chip centre is at index `p['lead']` = span*sps/2.  Returns (wave, lead).
    """
    fs, chiprate = p["fs"], p["chiprate"]
    sps = fs / chiprate
    if abs(sps - round(sps)) > 1e-9:
        raise ValueError("fs / chiprate must be an integer")
    sps = int(round(sps))
    if chips is None:
        chips = mseq(p["code_bits"], p.get("taps"))
    up = np.zeros(chips.size * sps)
    up[::sps] = chips
    h = rrc(p["beta"], sps, p["span"])
    wave = np.convolve(up, h)          # full convolution: keeps both tails
    lead = (h.size - 1) // 2
    return wave, lead


def occupied_band(p):
    bw = (1 + p["beta"]) * p["chiprate"]
    return p["tone"] - bw / 2, p["tone"] + bw / 2


def save_schedule(path, p):
    with open(path, "w") as f:
        json.dump(p, f, indent=2)


def load_schedule(path):
    with open(path) as f:
        return json.load(f)


# ---------------------------------------------------------------- station identification (CW)
MORSE = {"A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.", "H": "....",
         "I": "..", "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.", "O": "---", "P": ".--.",
         "Q": "--.-", "R": ".-.", "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
         "Y": "-.--", "Z": "--..", "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
         "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.", "/": "-..-.", "?": "..--..",
         "=": "-...-", ".": ".-.-.-", ",": "--..--"}


def cw_audio(text, fs, tone=1500.0, wpm=20.0, amplitude=0.5, rise_ms=5.0):
    """Morse audio (PARIS timing), raised-cosine keying (no clicks). Returns float32 array."""
    unit = 1.2 / wpm
    keys = []                                       # list of (on?, units)
    for w, word in enumerate(text.upper().split()):
        if w:
            keys.append((False, 7))
        for c, ch in enumerate(word):
            if ch not in MORSE:
                raise ValueError(f"character {ch!r} not in Morse table")
            if c:
                keys.append((False, 3))
            for e, sym in enumerate(MORSE[ch]):
                if e:
                    keys.append((False, 1))
                keys.append((True, 1 if sym == "." else 3))
    n_unit = unit * fs
    env = np.zeros(int(round(sum(u for _, u in keys) * n_unit)), np.float32)
    pos = 0.0
    r = max(1, int(rise_ms * 1e-3 * fs))
    ramp = 0.5 - 0.5 * np.cos(np.pi * np.arange(r) / r)
    for on, u in keys:
        a, b = int(round(pos)), int(round(pos + u * n_unit))
        if on:
            env[a:b] = 1.0
            env[a:a + r] = ramp[:b - a]
            env[max(a, b - r):b] = ramp[::-1][-(b - max(a, b - r)):]
        pos += u * n_unit
    t = np.arange(env.size) / fs
    return (amplitude * env * np.cos(2 * np.pi * tone * t)).astype(np.float32)


def slot_starts(p):
    """Audio sample of every slot of the periodic grid (bursts and ID slots)."""
    return p["first_burst_sample"] + p["period_samples"] * np.arange(p["n_bursts"])


def active_mask(p):
    """True for slots that carry a PRN burst, False for slots taken by the CW identification."""
    m = np.ones(p["n_bursts"], bool)
    m[np.asarray(p.get("skip", []), int)] = False
    return m


def tx_segments(p):
    """(audio start, audio end, kind) of every keyed segment, in time order."""
    s = slot_starts(p)[active_mask(p)]
    seg = [(int(x), int(x) + p["burst_samples"], "burst") for x in s]
    seg += [(int(a), int(a) + int(n), "id") for a, n in p.get("id_events", [])]
    return sorted(seg)


def wrong_codes(n_chips, count, seed=20261222):
    """Random +-1 codes of the same length: 'wrong codes' that see the noise exactly like the
    true code (same chip rate, same RRC shaping, same energy) but almost none of the echo."""
    rng = np.random.default_rng(seed)
    return [rng.choice([-1.0, 1.0], n_chips) for _ in range(count)]
