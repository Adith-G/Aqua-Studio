"""
dsp.py - Aqua Studio guitar signal chain.

    input trim -> noise gate -> drive pedal -> amp (preamp / tone stack / power amp)
               -> cabinet -> delay -> reverb -> stereo out

Everything is block based and keeps its own filter state, so the same code runs live
(inside the audio callback) and offline (mixdown export).  Parameters are applied
at the start of the next block, so the GUI thread never touches filter state.
"""
from __future__ import annotations

import math

import numpy as np
from scipy import signal

# --------------------------------------------------------------------------- #
#  Biquad design (RBJ audio-EQ cookbook) -> rows of a second-order-section array
# --------------------------------------------------------------------------- #


def _row(b0, b1, b2, a0, a1, a2):
    return [b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0]


def _clampf(f0, fs):
    return min(max(f0, 10.0), 0.45 * fs)


def f_peak(f0, gain_db, q, fs):
    f0 = _clampf(f0, fs)
    A = 10 ** (gain_db / 40.0)
    w = 2 * math.pi * f0 / fs
    al = math.sin(w) / (2 * q)
    c = math.cos(w)
    return _row(1 + al * A, -2 * c, 1 - al * A, 1 + al / A, -2 * c, 1 - al / A)


def f_lowshelf(f0, gain_db, fs):
    f0 = _clampf(f0, fs)
    A = 10 ** (gain_db / 40.0)
    w = 2 * math.pi * f0 / fs
    c, s = math.cos(w), math.sin(w)
    sq = 2 * math.sqrt(A) * (s / 2 * math.sqrt(2))
    return _row(A * ((A + 1) - (A - 1) * c + sq), 2 * A * ((A - 1) - (A + 1) * c),
                A * ((A + 1) - (A - 1) * c - sq), (A + 1) + (A - 1) * c + sq,
                -2 * ((A - 1) + (A + 1) * c), (A + 1) + (A - 1) * c - sq)


def f_highshelf(f0, gain_db, fs):
    f0 = _clampf(f0, fs)
    A = 10 ** (gain_db / 40.0)
    w = 2 * math.pi * f0 / fs
    c, s = math.cos(w), math.sin(w)
    sq = 2 * math.sqrt(A) * (s / 2 * math.sqrt(2))
    return _row(A * ((A + 1) + (A - 1) * c + sq), -2 * A * ((A - 1) + (A + 1) * c),
                A * ((A + 1) + (A - 1) * c - sq), (A + 1) - (A - 1) * c + sq,
                2 * ((A - 1) - (A + 1) * c), (A + 1) - (A - 1) * c - sq)


def f_highpass(f0, q, fs):
    f0 = _clampf(f0, fs)
    w = 2 * math.pi * f0 / fs
    al = math.sin(w) / (2 * q)
    c = math.cos(w)
    return _row((1 + c) / 2, -(1 + c), (1 + c) / 2, 1 + al, -2 * c, 1 - al)


def f_lowpass(f0, q, fs):
    f0 = _clampf(f0, fs)
    w = 2 * math.pi * f0 / fs
    al = math.sin(w) / (2 * q)
    c = math.cos(w)
    return _row((1 - c) / 2, 1 - c, (1 - c) / 2, 1 + al, -2 * c, 1 - al)


class SOSChain:
    """Stateful cascade of biquads.  set() keeps the state when the shape is unchanged."""

    def __init__(self, sos=None):
        self.sos = None
        self.zi = None
        if sos is not None:
            self.set(sos)

    def set(self, sos):
        sos = np.atleast_2d(np.asarray(sos, dtype=np.float64))
        if self.sos is None or sos.shape != self.sos.shape:
            self.zi = np.zeros((sos.shape[0], 2))
        self.sos = sos

    def reset(self):
        if self.zi is not None:
            self.zi[:] = 0.0

    def __call__(self, x):
        if self.sos is None:
            return x
        y, self.zi = signal.sosfilt(self.sos, x, zi=self.zi)
        return y


# --------------------------------------------------------------------------- #
#  Nonlinear helpers
# --------------------------------------------------------------------------- #


def shape(x, bias):
    """Asymmetric soft clipper (tube-ish: even + odd harmonics)."""
    return np.tanh(x + bias) - math.tanh(bias)


class Oversampler2x:
    """Run a nonlinear function at 2x the sample rate to cut aliasing."""

    def __init__(self):
        sos = signal.butter(8, 0.36, output="sos")
        self.up = SOSChain(sos)
        self.down = SOSChain(sos)

    def reset(self):
        self.up.reset()
        self.down.reset()

    def process(self, x, fn):
        n = len(x)
        u = np.zeros(2 * n)
        u[::2] = x * 2.0
        u = self.up(u)
        u = fn(u)
        u = self.down(u)
        return u[::2]


def ramp(prev, new, n):
    if prev == new:
        return new
    return np.linspace(prev, new, n, endpoint=False)


# --------------------------------------------------------------------------- #
#  Stages
# --------------------------------------------------------------------------- #


class NoiseGate:
    def __init__(self, sr):
        self.sr = sr
        self.g = 1.0
        self.env = 0.0
        self.open = True

    def reset(self):
        self.g, self.env, self.open = 1.0, 0.0, True

    def process(self, x, thresh_db):
        n = len(x)
        if n == 0:
            return x
        rms = float(np.sqrt(np.mean(x * x))) + 1e-12
        self.env = max(rms, self.env * math.exp(-n / (0.06 * self.sr)))
        lvl = 20 * math.log10(self.env + 1e-12)
        if self.open and lvl < thresh_db - 4:
            self.open = False
        elif not self.open and lvl > thresh_db:
            self.open = True
        target = 1.0 if self.open else 0.0
        if target > self.g:
            new = target
        else:
            new = target + (self.g - target) * math.exp(-n / (0.07 * self.sr))
        g = np.linspace(self.g, new, n, endpoint=False)
        self.g = new
        return x * g


class DrivePedal:
    """Tube-screamer-ish overdrive: mid hump -> clip -> tone -> level."""

    def __init__(self, sr):
        self.sr = sr
        self.os = Oversampler2x()
        self.pre = SOSChain(f_peak(720, 9, 0.9, sr * 2))
        self.pre_hp = SOSChain(f_highpass(120, 0.7, sr * 2))
        self.tone = SOSChain(f_lowpass(4000, 0.7, sr))
        self.gain = 1.0
        self.prev_gain = 1.0
        self.level = 1.0

    def reset(self):
        for f in (self.os, self.pre, self.pre_hp, self.tone):
            f.reset()

    def configure(self, p):
        self.gain = 1.0 + p["drive_amt"] * 5.0
        self.tone.set(f_lowpass(1500 * 6 ** (p["drive_tone"] / 10.0), 0.7, self.sr))
        self.level = 0.35 + p["drive_level"] / 10.0 * 1.2

    def process(self, x):
        n = len(x)
        g = ramp(self.prev_gain, self.gain, 2 * n)
        self.prev_gain = self.gain

        def fn(u):
            u = self.pre_hp(u)
            u = self.pre(u)
            return shape(u * g, 0.06) * 0.8

        y = self.os.process(x, fn)
        return self.tone(y) * self.level


AMP_MODELS = {
    # stages, gain range (lo..hi), gain of later stages, bias, input hp, interstage lp, mid freq, output level
    "clean": dict(stages=1, g_lo=0.6, g_hi=9.0, later=1.0, bias=0.04, hp=55, lp=9000, mid_f=500, out=0.9),
    "crunch": dict(stages=2, g_lo=1.5, g_hi=28.0, later=3.0, bias=0.12, hp=85, lp=8000, mid_f=700, out=0.55),
    "lead": dict(stages=3, g_lo=3.0, g_hi=70.0, later=4.0, bias=0.16, hp=130, lp=7000, mid_f=850, out=0.42),
}


class Amp:
    def __init__(self, sr):
        self.sr = sr
        self.os = Oversampler2x()
        sr2 = 2 * sr
        self.in_hp = SOSChain(f_highpass(60, 0.7, sr2))
        self.hp = [SOSChain(f_highpass(80, 0.7, sr2)) for _ in range(3)]
        self.lp = [SOSChain(f_lowpass(8000, 0.7, sr2)) for _ in range(2)]
        self.tone = SOSChain(np.tile(f_peak(500, 0, 1, sr), (5, 1)))
        self.model = AMP_MODELS["clean"]
        self.g1 = 1.0
        self.prev_g1 = 1.0
        self.master = 0.5
        self.prev_master = 0.5

    def reset(self):
        self.os.reset()
        self.in_hp.reset()
        for f in self.hp + self.lp:
            f.reset()
        self.tone.reset()

    def configure(self, p):
        m = AMP_MODELS.get(p["amp_model"], AMP_MODELS["clean"])
        self.model = m
        sr, sr2 = self.sr, 2 * self.sr
        self.g1 = m["g_lo"] * (m["g_hi"] / m["g_lo"]) ** (p["gain"] / 10.0)
        self.in_hp.set(f_highpass(m["hp"], 0.7, sr2))
        for i in range(3):
            self.hp[i].set(f_highpass(60 if i == 0 else 90, 0.7, sr2))
        for i in range(2):
            self.lp[i].set(f_lowpass(m["lp"], 0.7, sr2))
        db = lambda v: (v - 5.0) * 2.4  # 0..10 -> -12..+12 dB
        self.tone.set(np.array([
            f_lowshelf(110, db(p["bass"]), sr),
            f_peak(m["mid_f"], db(p["mid"]), 0.7, sr),
            f_highshelf(3000, db(p["treble"]), sr),
            f_highshelf(4500, (p["presence"] - 5.0) * 1.8, sr),
            f_highpass(35, 0.7, sr),  # DC blocker
        ]))
        self.master = (p["master"] / 10.0) ** 2 * 2.0

    def process(self, x):
        n = len(x)
        m = self.model
        g1 = ramp(self.prev_g1, self.g1, 2 * n)
        self.prev_g1 = self.g1
        stages, bias, later = m["stages"], m["bias"], m["later"]

        def pre(u):
            u = self.in_hp(u)
            for i in range(stages):
                u = self.hp[i](u)
                u = shape(u * (g1 if i == 0 else later), bias)
                if i < stages - 1:
                    u = self.lp[i](u)
            return u

        y = self.os.process(x, pre)
        y = self.tone(y)
        y = np.tanh(y * 1.15) * m["out"]  # power amp
        mg = ramp(self.prev_master, self.master, n)
        self.prev_master = self.master
        return y * mg


CAB_TYPES = {
    "4x12 Rock": lambda sr: [f_highpass(85, 0.8, sr), f_peak(120, 4, 1.0, sr), f_peak(380, -3, 1.2, sr),
                              f_peak(2600, 4, 1.3, sr), f_peak(4200, -2, 2.0, sr), f_lowpass(5200, 0.7, sr),
                              f_lowpass(6500, 0.7, sr)],
    "2x12 Blues": lambda sr: [f_highpass(75, 0.7, sr), f_peak(140, 3, 0.9, sr), f_peak(800, 2, 0.8, sr),
                               f_peak(3000, 3, 1.2, sr), f_lowpass(6000, 0.7, sr), f_lowpass(7500, 0.7, sr),
                               f_peak(5000, -1, 1.0, sr)],
    "1x12 Open": lambda sr: [f_highpass(100, 0.7, sr), f_peak(200, 3, 1.0, sr), f_peak(1500, 2, 0.7, sr),
                              f_peak(3500, 2, 1.2, sr), f_lowpass(6800, 0.7, sr), f_peak(5000, -1, 1.0, sr),
                              f_peak(300, 0, 1.0, sr)],
}
CAB_CHOICES = ["Off"] + list(CAB_TYPES) + ["Custom IR"]


class IRConvolver:
    """Overlap-add convolution against an impulse response (max ~85 ms)."""

    def __init__(self, ir):
        ir = np.asarray(ir, dtype=np.float64)[:4096]
        peak = np.abs(ir).max() or 1.0
        self.ir = ir / peak * 0.5
        self.tail = np.zeros(len(self.ir) - 1)

    def process(self, x):
        n = len(x)
        y = signal.fftconvolve(x, self.ir)
        y[: len(self.tail)] += self.tail
        self.tail = y[n:].copy()
        return y[:n]


class Cabinet:
    def __init__(self, sr):
        self.sr = sr
        self.kind = "4x12 Rock"
        self.sos = SOSChain(np.array(CAB_TYPES["4x12 Rock"](sr)))
        self.ir = None

    def reset(self):
        self.sos.reset()
        if self.ir is not None:
            self.ir.tail[:] = 0

    def set_ir(self, ir):
        self.ir = IRConvolver(ir) if ir is not None and len(ir) > 8 else None

    def configure(self, p):
        self.kind = p["cab"]
        if self.kind in CAB_TYPES:
            self.sos.set(np.array(CAB_TYPES[self.kind](self.sr)))

    def process(self, x):
        if self.kind == "Off":
            return x
        if self.kind == "Custom IR":
            return self.ir.process(x) if self.ir is not None else x
        return self.sos(x)


class Delay:
    def __init__(self, sr):
        self.sr = sr
        self.size = int(sr * 2.2)
        self.buf = np.zeros(self.size)
        self.w = 0
        self.lp = SOSChain(f_lowpass(3500, 0.7, sr))

    def reset(self):
        self.buf[:] = 0
        self.lp.reset()

    def process(self, x, time_ms, fb, mix, tone_hz):
        n = len(x)
        self.lp.set(f_lowpass(tone_hz, 0.7, self.sr))
        d = int(time_ms * self.sr / 1000.0)
        d = min(max(d, n + 1), self.size - n - 1)
        idx = (self.w + np.arange(n)) % self.size
        wet = self.lp(self.buf[(idx - d) % self.size])
        self.buf[idx] = x + wet * fb
        self.w = (self.w + n) % self.size
        return x + wet * mix


class _Comb:
    def __init__(self, d):
        self.d, self.buf, self.i = d, np.zeros(d), 0
        self.zi = np.zeros(1)

    def process(self, x, fb, damp):
        idx = (self.i + np.arange(len(x))) % self.d
        out = self.buf[idx]
        filt, self.zi = signal.lfilter([1 - damp], [1, -damp], out, zi=self.zi)
        self.buf[idx] = x + filt * fb
        self.i = (self.i + len(x)) % self.d
        return out


class _Allpass:
    def __init__(self, d):
        self.d, self.buf, self.i = d, np.zeros(d), 0

    def process(self, x):
        idx = (self.i + np.arange(len(x))) % self.d
        bo = self.buf[idx]
        self.buf[idx] = x + bo * 0.5
        self.i = (self.i + len(x)) % self.d
        return bo - x


class Reverb:
    """Small stereo Freeverb-style room/hall (4 combs + 2 allpasses per side)."""
    COMBS = [1116, 1188, 1277, 1356]
    ALLP = [556, 441]
    SPREAD = 23

    def __init__(self, sr):
        k = sr / 44100.0
        self.left = ([_Comb(int(d * k)) for d in self.COMBS], [_Allpass(int(d * k)) for d in self.ALLP])
        self.right = ([_Comb(int((d + self.SPREAD) * k)) for d in self.COMBS],
                      [_Allpass(int((d + self.SPREAD) * k)) for d in self.ALLP])
        self.maxchunk = min(c.d for c in self.left[0] + self.right[0] + self.left[1] + self.right[1])

    def reset(self):
        for side in (self.left, self.right):
            for u in side[0] + side[1]:
                u.buf[:] = 0

    def _side(self, side, x, fb, damp):
        combs, aps = side
        y = sum(c.process(x, fb, damp) for c in combs)
        for a in aps:
            y = a.process(y)
        return y

    def process(self, x, size, damp, mix):
        fb = min(0.72 + 0.026 * size, 0.96)
        d = 0.1 + 0.08 * damp
        n = len(x)
        outl, outr = np.empty(n), np.empty(n)
        for off in range(0, n, self.maxchunk):
            sl = slice(off, min(off + self.maxchunk, n))
            xi = x[sl] * 0.06
            outl[sl] = self._side(self.left, xi, fb, d)
            outr[sl] = self._side(self.right, xi, fb, d)
        return x + outl * mix, x + outr * mix


# --------------------------------------------------------------------------- #
#  Parameters, presets
# --------------------------------------------------------------------------- #

# key: (label, min, max, default, display format)
KNOBS = {
    "in_trim": ("Trim", -12, 24, 0, "{:+.0f} dB"),
    "gate_thresh": ("Thresh", -80, -20, -55, "{:.0f} dB"),
    "drive_amt": ("Drive", 0, 10, 4, "{:.1f}"),
    "drive_tone": ("Tone", 0, 10, 5, "{:.1f}"),
    "drive_level": ("Level", 0, 10, 5, "{:.1f}"),
    "gain": ("Gain", 0, 10, 5, "{:.1f}"),
    "bass": ("Bass", 0, 10, 5, "{:.1f}"),
    "mid": ("Mid", 0, 10, 5, "{:.1f}"),
    "treble": ("Treble", 0, 10, 5, "{:.1f}"),
    "presence": ("Presence", 0, 10, 5, "{:.1f}"),
    "master": ("Master", 0, 10, 5, "{:.1f}"),
    "delay_time": ("Time", 60, 1000, 380, "{:.0f} ms"),
    "delay_fb": ("Feedback", 0, 90, 35, "{:.0f}%"),
    "delay_mix": ("Mix", 0, 100, 25, "{:.0f}%"),
    "delay_tone": ("Tone", 800, 8000, 3500, "{:.0f} Hz"),
    "rev_size": ("Size", 0, 10, 4, "{:.1f}"),
    "rev_damp": ("Damp", 0, 10, 5, "{:.1f}"),
    "rev_mix": ("Mix", 0, 100, 20, "{:.0f}%"),
}

DEFAULT_FX = {k: v[3] for k, v in KNOBS.items()}
DEFAULT_FX.update(
    gate_on=False, drive_on=False, amp_on=True, amp_model="clean", cab="4x12 Rock",
    delay_on=False, reverb_on=False, ir_path="",
)

PRESETS = {
    "Clean Sparkle": dict(amp_model="clean", gain=3, bass=5, mid=4.5, treble=6.5, presence=6, master=5, cab="1x12 Open",
                          reverb_on=True, rev_size=4, rev_mix=22),
    "Edge Of Breakup": dict(amp_model="crunch", gain=3.2, bass=5, mid=6, treble=5.5, presence=5, master=5, cab="2x12 Blues",
                            reverb_on=True, rev_size=3, rev_mix=15),
    "Blues Crunch": dict(amp_model="crunch", gain=5, bass=5, mid=6.5, treble=5, presence=4.5, master=5, cab="2x12 Blues",
                         drive_on=True, drive_amt=2, drive_tone=5, drive_level=6,
                         reverb_on=True, rev_size=4, rev_mix=18),
    "Classic Rock": dict(amp_model="crunch", gain=7, bass=5.5, mid=6, treble=6, presence=5.5, master=5, cab="4x12 Rock",
                         delay_on=True, delay_time=110, delay_fb=15, delay_mix=14),
    "High Gain Lead": dict(amp_model="lead", gain=7.5, bass=5, mid=5.5, treble=6, presence=6, master=4.5, cab="4x12 Rock",
                           gate_on=True, gate_thresh=-52, drive_on=True, drive_amt=3, drive_tone=6, drive_level=6,
                           delay_on=True, delay_time=420, delay_fb=30, delay_mix=22,
                           reverb_on=True, rev_size=4, rev_mix=15),
    "Tight Metal Rhythm": dict(amp_model="lead", gain=8.5, bass=6, mid=4, treble=6, presence=6.5, master=4.5, cab="4x12 Rock",
                               gate_on=True, gate_thresh=-48, drive_on=True, drive_amt=1.5, drive_tone=6, drive_level=7),
    "Ambient Clean": dict(amp_model="clean", gain=2.5, bass=5, mid=4, treble=6, presence=5, master=5, cab="1x12 Open",
                          delay_on=True, delay_time=570, delay_fb=50, delay_mix=40,
                          reverb_on=True, rev_size=8, rev_mix=45),
}


def preset_params(name):
    p = dict(DEFAULT_FX)
    p.update(PRESETS.get(name, {}))
    return p


class GuitarChain:
    """The full per-track guitar effect.  Mono in, stereo (n, 2) float32 out."""

    def __init__(self, sr=48000):
        self.sr = sr
        self.gate = NoiseGate(sr)
        self.drive = DrivePedal(sr)
        self.amp = Amp(sr)
        self.cab = Cabinet(sr)
        self.delay = Delay(sr)
        self.reverb = Reverb(sr)
        self.p = dict(DEFAULT_FX)
        self._pending = None
        self._trim = 1.0
        self._trim_prev = 1.0
        self._apply(self.p)

    # ---- called from any thread: applied at the start of the next block
    def set_params(self, p):
        self._pending = dict(p)

    def set_ir(self, ir):
        self.cab.set_ir(ir)

    def reset(self):
        for s in (self.gate, self.drive, self.amp, self.cab, self.delay, self.reverb):
            s.reset()

    def _apply(self, p):
        full = dict(DEFAULT_FX)
        full.update(p)
        self.p = full
        self._trim = 10 ** (full["in_trim"] / 20.0)
        self.drive.configure(full)
        self.amp.configure(full)
        self.cab.configure(full)

    def process(self, x):
        if self._pending is not None:
            p, self._pending = self._pending, None
            self._apply(p)
        p = self.p
        x = np.asarray(x, dtype=np.float64)
        n = len(x)
        x = x * ramp(self._trim_prev, self._trim, n)
        self._trim_prev = self._trim
        if p["gate_on"]:
            x = self.gate.process(x, p["gate_thresh"])
        if p["drive_on"]:
            x = self.drive.process(x)
        if p["amp_on"]:
            x = self.amp.process(x)
        x = self.cab.process(x)
        if p["delay_on"]:
            x = self.delay.process(x, p["delay_time"], p["delay_fb"] / 100.0, p["delay_mix"] / 100.0, p["delay_tone"])
        if p["reverb_on"]:
            l, r = self.reverb.process(x, p["rev_size"], p["rev_damp"], p["rev_mix"] / 100.0)
        else:
            l = r = x
        out = np.empty((n, 2), dtype=np.float32)
        out[:, 0], out[:, 1] = l, r
        return out


def load_ir_file(path, sr):
    """Read a cabinet impulse response WAV and resample to the project rate."""
    import soundfile as sf
    data, fsr = sf.read(path, dtype="float64", always_2d=True)
    ir = data.mean(axis=1)
    if fsr != sr:
        g = math.gcd(int(fsr), int(sr))
        ir = signal.resample_poly(ir, int(sr) // g, int(fsr) // g)
    return ir[:4096]


# --------------------------------------------------------------------------- #
#  Tuner (YIN pitch detection)
# --------------------------------------------------------------------------- #

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def detect_pitch(x, sr, fmin=60.0, fmax=1000.0, thresh=0.15):
    """Returns frequency in Hz or None."""
    x = np.asarray(x, dtype=np.float64)
    x = x - x.mean()
    if len(x) < 2048 or math.sqrt(float(np.mean(x * x))) < 0.002:
        return None
    tau_max = int(sr / fmin)
    tau_min = max(2, int(sr / fmax))
    w = len(x) - tau_max
    if w <= tau_max:
        return None
    nfft = 1 << int(math.ceil(math.log2(len(x) + w)))
    r = np.fft.irfft(np.fft.rfft(x, nfft) * np.conj(np.fft.rfft(x[:w], nfft)), nfft)[: tau_max + 1]
    cs = np.concatenate(([0.0], np.cumsum(x * x)))
    taus = np.arange(tau_max + 1)
    d = cs[w] + (cs[w + taus] - cs[taus]) - 2 * r
    cm = np.ones_like(d)
    cm[1:] = d[1:] * taus[1:] / np.maximum(np.cumsum(d[1:]), 1e-12)
    tau = None
    for t in range(tau_min, tau_max):
        if cm[t] < thresh:
            while t + 1 < tau_max and cm[t + 1] < cm[t]:
                t += 1
            tau = t
            break
    if tau is None:
        return None
    if 1 <= tau < tau_max:
        a, b, c = d[tau - 1], d[tau], d[tau + 1]  # raw difference function is ~parabolic at its minimum
        den = a - 2 * b + c
        if abs(den) > 1e-12:
            tau = tau + 0.5 * (a - c) / den
    return sr / tau


def freq_to_note(f):
    """-> (name like 'E2', cents offset, target frequency)."""
    midi = 69 + 12 * math.log2(f / 440.0)
    nearest = int(round(midi))
    cents = (midi - nearest) * 100.0
    name = NOTE_NAMES[nearest % 12] + str(nearest // 12 - 1)
    return name, cents, 440.0 * 2 ** ((nearest - 69) / 12.0)
