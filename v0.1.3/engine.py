"""
engine.py - Aqua Studio audio engine: project model, real-time duplex stream,
recording with latency compensation, metronome / count-in, save/load, mixdown.
"""
from __future__ import annotations

import json
import math
import os
import queue
import shutil
import traceback
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

try:  # the app still runs (offline editing / export) without PortAudio
    import sounddevice as sd
    SD_ERROR = ""
except Exception as _e:  # pragma: no cover
    sd = None
    SD_ERROR = str(_e)

from dsp import DEFAULT_FX, GuitarChain, load_ir_file

DEFAULT_SR = 48000


def _uid():
    return uuid.uuid4().hex[:8]


# --------------------------------------------------------------------------- #
#  Project model
# --------------------------------------------------------------------------- #


class Clip:
    def __init__(self, data, start, name="Clip", uid=None, saved=False):
        self.data = data  # float32, (n,) mono or (n, 2) stereo
        self.start = int(start)
        self.name = name
        self.uid = uid or _uid()
        self.saved = saved
        self._peaks = None

    @property
    def length(self):
        return len(self.data)

    @property
    def end(self):
        return self.start + len(self.data)

    def peaks(self, block=128):
        if self._peaks is None or self._peaks[0] != block:
            d = self.data if self.data.ndim == 1 else self.data.mean(axis=1)
            m = len(d) // block
            if m == 0:
                mins = maxs = np.zeros(1, np.float32)
            else:
                head = d[: m * block].reshape(m, block)
                mins, maxs = head.min(axis=1), head.max(axis=1)
            self._peaks = (block, mins, maxs)
        return self._peaks[1], self._peaks[2]

    def copy(self):
        c = Clip(self.data, self.start, self.name, self.uid, self.saved)
        c._peaks = self._peaks
        return c

    def split(self, at):
        """Split at absolute sample position -> (left, right) or None."""
        k = at - self.start
        if k <= 0 or k >= self.length:
            return None
        a = Clip(self.data[:k], self.start, self.name)
        b = Clip(self.data[k:], at, self.name)
        return a, b


class Track:
    def __init__(self, name="Guitar", kind="guitar", sr=DEFAULT_SR, uid=None):
        self.uid = uid or _uid()
        self.name = name
        self.kind = kind  # 'guitar' (mono dry audio + amp sim) or 'audio' (plain)
        self.sr = sr
        self.clips: list[Clip] = []
        self.gain_db = 0.0
        self.pan = 0.0
        self.mute = False
        self.solo = False
        self.armed = False
        self.monitor = False
        self.fx = dict(DEFAULT_FX)
        self.ir_path = ""
        self.live = GuitarChain(sr)
        self.play = GuitarChain(sr)
        self.rec_blocks: list[np.ndarray] = []
        self.peak = (0.0, 0.0)
        self._idle = 10 ** 9
        self.apply_fx()

    def set_sr(self, sr):
        self.sr = sr
        self.live, self.play = GuitarChain(sr), GuitarChain(sr)
        self.apply_fx()
        self.reload_ir()

    def apply_fx(self):
        self.live.set_params(self.fx)
        self.play.set_params(self.fx)

    def reload_ir(self):
        ir = None
        if self.ir_path and os.path.exists(self.ir_path):
            try:
                ir = load_ir_file(self.ir_path, self.sr)
            except Exception:
                ir = None
        self.live.set_ir(ir)
        self.play.set_ir(ir)

    def end_sample(self):
        return max((c.end for c in self.clips), default=0)

    def dry_block(self, pos, n):
        guitar = self.kind == "guitar"
        buf = np.zeros(n, np.float32) if guitar else np.zeros((n, 2), np.float32)
        hit = False
        for c in self.clips:
            s = pos - c.start
            a, b = max(0, s), min(len(c.data), s + n)
            if b <= a:
                continue
            seg, off = c.data[a:b], a - s
            if guitar:
                if seg.ndim == 2:
                    seg = seg.mean(axis=1)
                buf[off:off + len(seg)] += seg
            elif seg.ndim == 1:
                buf[off:off + len(seg), 0] += seg
                buf[off:off + len(seg), 1] += seg
            else:
                buf[off:off + len(seg)] += seg
            hit = True
        return buf, hit

    def render(self, pos, n, chain):
        """Playback block -> (n, 2) float32 pre-fader, or None when silent."""
        dry, hit = self.dry_block(pos, n)
        if self.kind != "guitar":
            return dry if hit else None
        self._idle = 0 if hit else self._idle + n
        if self._idle > self.sr * 4:  # effect tails (delay/reverb) have died away
            return None
        return chain.process(dry)

    def monitor_block(self, x):
        if self.kind == "guitar":
            return self.live.process(x)
        return np.repeat(x[:, None], 2, axis=1)


class Project:
    def __init__(self, sr=DEFAULT_SR):
        self.name = "Untitled"
        self.sr = sr
        self.bpm = 100.0
        self.beats_per_bar = 4
        self.master_db = 0.0
        self.tracks: list[Track] = []
        self.path: Path | None = None

    def end_sample(self):
        return max((t.end_sample() for t in self.tracks), default=0)

    def add_track(self, kind="guitar", name=None):
        n = sum(1 for t in self.tracks if t.kind == kind) + 1
        t = Track(name or f"{'Guitar' if kind == 'guitar' else 'Audio'} {n}", kind, self.sr)
        self.tracks = self.tracks + [t]  # copy-on-write: the audio thread keeps its own reference
        return t

    def remove_track(self, t):
        self.tracks = [x for x in self.tracks if x is not t]

    # ---- persistence ----------------------------------------------------
    def save(self, folder):
        folder = Path(folder)
        audio = folder / "audio"
        audio.mkdir(parents=True, exist_ok=True)
        used = set()
        doc = dict(version=1, name=self.name, sr=self.sr, bpm=self.bpm, beats_per_bar=self.beats_per_bar,
                   master_db=self.master_db, tracks=[])
        for t in self.tracks:
            td = dict(uid=t.uid, name=t.name, kind=t.kind, gain_db=t.gain_db, pan=t.pan, mute=t.mute,
                      solo=t.solo, fx=t.fx, ir_path=t.ir_path, clips=[])
            for c in t.clips:
                fn = f"{c.uid}.wav"
                used.add(fn)
                fp = audio / fn
                if not c.saved or not fp.exists():
                    sf.write(str(fp), c.data, self.sr, subtype="FLOAT")
                    c.saved = True
                td["clips"].append(dict(uid=c.uid, start=c.start, name=c.name, file=f"audio/{fn}"))
            doc["tracks"].append(td)
        tmp = folder / "project.json.tmp"
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        os.replace(tmp, folder / "project.json")
        for f in audio.glob("*.wav"):  # tidy audio of deleted clips
            if f.name not in used:
                try:
                    f.unlink()
                except OSError:
                    pass
        self.path = folder

    @staticmethod
    def load(folder):
        folder = Path(folder)
        doc = json.loads((folder / "project.json").read_text(encoding="utf-8"))
        p = Project(int(doc.get("sr", DEFAULT_SR)))
        p.name = doc.get("name", folder.stem)
        p.bpm = float(doc.get("bpm", 100))
        p.beats_per_bar = int(doc.get("beats_per_bar", 4))
        p.master_db = float(doc.get("master_db", 0))
        p.path = folder
        for td in doc.get("tracks", []):
            t = Track(td["name"], td.get("kind", "guitar"), p.sr, td.get("uid"))
            t.gain_db, t.pan = td.get("gain_db", 0.0), td.get("pan", 0.0)
            t.mute, t.solo = td.get("mute", False), td.get("solo", False)
            t.fx.update(td.get("fx", {}))
            t.ir_path = td.get("ir_path", "")
            for cd in td.get("clips", []):
                fp = folder / cd["file"]
                if not fp.exists():
                    continue
                data, _ = sf.read(str(fp), dtype="float32", always_2d=False)
                t.clips.append(Clip(data, cd["start"], cd.get("name", "Clip"), cd.get("uid"), saved=True))
            t.apply_fx()
            t.reload_ir()
            p.tracks.append(t)
        return p


def read_audio_file(path, target_sr):
    data, sr = sf.read(path, dtype="float32", always_2d=False)
    if sr != target_sr:
        g = math.gcd(int(sr), int(target_sr))
        data = signal.resample_poly(data, int(target_sr) // g, int(sr) // g, axis=0).astype(np.float32)
    return data


# --------------------------------------------------------------------------- #
#  Mixing helpers
# --------------------------------------------------------------------------- #


def pan_gains(pan):
    ang = (max(-1.0, min(1.0, pan)) + 1.0) * math.pi / 4.0
    return math.cos(ang) * math.sqrt(2), math.sin(ang) * math.sqrt(2)


def render_mix(project, start=0, end=None, tail_s=2.5, progress=None, block=1024):
    """Offline mixdown -> (n, 2) float32.  progress(frac) may return False to cancel."""
    sr = project.sr
    end = project.end_sample() if end is None else end
    total = max(0, end - start) + int(tail_s * sr)
    chains = {}
    for t in project.tracks:
        c = GuitarChain(sr)
        c.set_params(t.fx)
        if t.ir_path and os.path.exists(t.ir_path):
            try:
                c.set_ir(load_ir_file(t.ir_path, sr))
            except Exception:
                pass
        chains[t.uid] = c
        t._idle = 10 ** 9
    soloed = any(t.solo for t in project.tracks)
    master = 10 ** (project.master_db / 20.0)
    out = np.zeros((total, 2), np.float32)
    for off in range(0, total, block):
        n = min(block, total - off)
        mix = out[off:off + n]
        for t in project.tracks:
            if t.mute or (soloed and not t.solo):
                continue
            s = t.render(start + off, n, chains[t.uid])
            if s is None:
                continue
            g = 10 ** (t.gain_db / 20.0)
            l, r = pan_gains(t.pan)
            mix[:, 0] += s[:, 0] * g * l
            mix[:, 1] += s[:, 1] * g * r
        if progress and not progress(off / total):
            return None
    return out * master


def write_mix(path, audio, sr, normalize=True):
    if normalize:
        pk = float(np.abs(audio).max())
        if pk > 1e-6:
            audio = audio * (10 ** (-1.0 / 20.0) / pk)
    audio = np.clip(audio, -1.0, 1.0)
    ext = Path(path).suffix.lower()
    fmt = "FLAC" if ext == ".flac" else "WAV"
    sf.write(str(path), audio, sr, subtype="PCM_24", format=fmt)


# --------------------------------------------------------------------------- #
#  Device helpers
# --------------------------------------------------------------------------- #


def list_devices():
    """-> list of dicts: index, name, hostapi, max_in, max_out"""
    if sd is None:
        return []
    apis = [a["name"] for a in sd.query_hostapis()]
    out = []
    for i, d in enumerate(sd.query_devices()):
        out.append(dict(index=i, name=d["name"], hostapi=apis[d["hostapi"]],
                        max_in=d["max_input_channels"], max_out=d["max_output_channels"]))
    return out


def guess_devices(devs):
    """Prefer an ASIO / WASAPI Blackstar, then fall back to system defaults."""
    def pick(api, key):
        for d in devs:
            if api.lower() in d["hostapi"].lower() and ("blackstar" in d["name"].lower() or "id:core" in d["name"].lower()):
                if d[key] > 0:
                    return d
        return None

    for api in ("ASIO", "WASAPI", "MME"):
        i, o = pick(api, "max_in"), pick(api, "max_out")
        if i and o:
            return i["index"], o["index"]
    if sd is not None:
        try:
            di, do = sd.default.device
            return (di if di is not None and di >= 0 else None), (do if do is not None and do >= 0 else None)
        except Exception:
            pass
    return None, None


# --------------------------------------------------------------------------- #
#  The engine
# --------------------------------------------------------------------------- #


class Engine:
    def __init__(self, project):
        self.project = project
        self.stream = None
        self.playing = False
        self.recording = False
        self.pos = 0
        self.countin = 0
        self.countin_total = 0
        self.count_in_bars = 1
        self.metronome = False
        self.in_mode = "mix"  # 'L' | 'R' | 'mix'
        self.in_peak = 0.0
        self.master_peak = (0.0, 0.0)
        self.xruns = 0
        self.last_error = ""
        self.latency_samples = 0
        self.extra_latency_ms = 0.0
        self.events = queue.Queue()
        self._stop_req = False
        self._rec_start = None
        self._clicks = []  # [(wave, offset)] click waveforms that straddle blocks
        self._tb = np.zeros(8192, np.float32)  # tuner ring
        self._build_clicks()

    # ---- stream ------------------------------------------------------------
    @property
    def sr(self):
        return self.project.sr

    def set_project(self, project):
        self.stop()
        self.project = project
        self.pos = 0
        self._build_clicks()

    def open_stream(self, in_dev, out_dev, block=256, exclusive=False):
        self.close_stream()
        if sd is None:
            raise RuntimeError("PortAudio / sounddevice not available: " + SD_ERROR)
        di = sd.query_devices(in_dev) if in_dev is not None else None
        ch_in = min(2, di["max_input_channels"]) if di else 0
        extra = None
        if exclusive:
            ws = sd.WasapiSettings(exclusive=True)
            extra = (ws, ws)
        kw = dict(samplerate=self.sr, blocksize=block, device=(in_dev, out_dev), channels=(ch_in, 2),
                  dtype="float32", callback=self._callback)
        if extra:
            kw["extra_settings"] = extra
        try:
            self.stream = sd.Stream(latency="low", **kw)
        except Exception:
            if not extra:
                raise
            kw.pop("extra_settings")  # exclusive mode refused: retry shared
            self.stream = sd.Stream(latency="low", **kw)
        self.stream.start()
        lat = self.stream.latency
        self.latency_samples = int(round((sum(lat) if isinstance(lat, (tuple, list)) else lat) * self.sr))
        self.xruns = 0

    def close_stream(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        self.playing = self.recording = False

    @property
    def running(self):
        return self.stream is not None

    @property
    def comp_samples(self):
        """Samples a recording is shifted earlier by (round-trip latency + manual offset)."""
        return self.latency_samples + int(self.extra_latency_ms * self.sr / 1000.0)

    # ---- transport (GUI thread) ---------------------------------------------
    @property
    def spb(self):
        return self.sr * 60.0 / self.project.bpm

    def seek(self, pos):
        self.pos = max(0, int(pos))

    def start(self, record=False):
        tracks = self.project.tracks
        if record and not any(t.armed for t in tracks):
            return False
        if not self.running:
            return False
        for t in tracks:
            t.play.reset()
            t.rec_blocks = []
            t._idle = 10 ** 9
        self._rec_start = None
        self._stop_req = False
        self.countin_total = int(self.count_in_bars * self.project.beats_per_bar * self.spb) if (record and self.count_in_bars > 0) else 0
        self.countin = self.countin_total
        self.recording = bool(record)
        self.playing = True
        return True

    def stop(self):
        if not self.playing:
            return
        if self.running:
            self._stop_req = True  # handled inside the audio callback (thread safe)
        else:
            self._do_stop()

    def _do_stop(self):
        if self.recording and self._rec_start is not None:
            takes = {}
            for t in self.project.tracks:
                if t.armed and t.rec_blocks:
                    takes[t.uid] = np.concatenate(t.rec_blocks)
            if takes:
                self.events.put(("take", self._rec_start, takes))
        for t in self.project.tracks:
            t.rec_blocks = []
        self.playing = self.recording = False
        self.countin = 0
        self._stop_req = False
        self._rec_start = None

    # ---- metronome -------------------------------------------------------------
    def _build_clicks(self):
        sr = self.sr
        n = int(0.03 * sr)
        t = np.arange(n) / sr
        env = np.exp(-t * 180)
        self._click_hi = (np.sin(2 * np.pi * 1600 * t) * env * 0.5).astype(np.float32)
        self._click_lo = (np.sin(2 * np.pi * 1000 * t) * env * 0.35).astype(np.float32)

    def _trigger_clicks(self, out, first_pos, count, j0, accent_ofs=0):
        """Add clicks for beats falling in [first_pos, first_pos+count), at out index j0 + offset."""
        spb = self.spb
        bpb = self.project.beats_per_bar
        b = math.ceil(first_pos / spb)
        n = len(out)
        while b * spb < first_pos + count:
            j = j0 + int(b * spb - first_pos)
            if 0 <= j < n:
                wave = self._click_hi if (b + accent_ofs) % bpb == 0 else self._click_lo
                seg = wave[: n - j]
                out[j:j + len(seg)] += seg[:, None]
                if len(wave) > n - j:
                    self._clicks.append((wave, n - j))
            b += 1

    # ---- audio callback ---------------------------------------------------------
    def _callback(self, indata, outdata, frames, time_info, status):
        if status:
            self.xruns += 1
        try:
            self._process(indata, outdata, frames)
        except Exception:
            outdata.fill(0)
            self.last_error = traceback.format_exc()

    def _input_mono(self, indata, n):
        if indata is None or indata.shape[1] == 0:
            return np.zeros(n, np.float32)
        m = self.in_mode
        if m == "L":
            x = indata[:, 0]
        elif m == "R":
            x = indata[:, min(1, indata.shape[1] - 1)]
        else:
            x = indata.mean(axis=1)
        return np.ascontiguousarray(x, dtype=np.float32)

    def _process(self, indata, outdata, n):
        proj = self.project
        x = self._input_mono(indata, n)
        self.in_peak = max(float(np.abs(x).max()) if n else 0.0, self.in_peak * 0.9)
        if n >= len(self._tb):
            self._tb[:] = x[-len(self._tb):]
        else:
            self._tb[:-n] = self._tb[n:]
            self._tb[-n:] = x
        if self._stop_req:
            self._do_stop()

        out = np.zeros((n, 2), np.float32)
        k = min(self.countin, n) if self.playing else 0
        m = n - k
        main = self.playing and m > 0
        pos = self.pos
        xm = x[k:]
        if main and self.recording:
            if self._rec_start is None:
                self._rec_start = pos
            for t in proj.tracks:
                if t.armed:
                    t.rec_blocks.append(xm.copy())

        tracks = proj.tracks
        soloed = any(t.solo for t in tracks)
        for t in tracks:
            mix = np.zeros((n, 2), np.float32)
            have = False
            if main:
                s = t.render(pos, m, t.play)
                if s is not None:
                    mix[k:] += s
                    have = True
            if t.armed and t.monitor:
                mix += t.monitor_block(x)
                have = True
            if not have:
                t.peak = (t.peak[0] * 0.9, t.peak[1] * 0.9)
                continue
            g = 10 ** (t.gain_db / 20.0)
            l, r = pan_gains(t.pan)
            mix[:, 0] *= g * l
            mix[:, 1] *= g * r
            t.peak = (max(float(np.abs(mix[:, 0]).max()), t.peak[0] * 0.9),
                      max(float(np.abs(mix[:, 1]).max()), t.peak[1] * 0.9))
            if not t.mute and (not soloed or t.solo):
                out += mix

        # metronome (count-in clicks + timeline clicks)
        if self.metronome or (self.playing and self.countin > 0):
            if self._clicks:
                keep = []
                for wave, off in self._clicks:
                    seg = wave[off:off + n]
                    out[:len(seg)] += seg[:, None]
                    if off + n < len(wave):
                        keep.append((wave, off + n))
                self._clicks = keep
            if k > 0:
                self._trigger_clicks(out, self.countin_total - self.countin, k, 0)
            if main and self.metronome:
                self._trigger_clicks(out, pos, m, k)

        if k:
            self.countin -= k
        if main:
            self.pos = pos + m
            if not self.recording and self.pos > proj.end_sample() + 3 * self.sr:
                self._stop_req = True

        out *= 10 ** (proj.master_db / 20.0)
        pkl, pkr = float(np.abs(out[:, 0]).max()), float(np.abs(out[:, 1]).max())
        self.master_peak = (max(pkl, self.master_peak[0] * 0.92), max(pkr, self.master_peak[1] * 0.92))
        np.clip(out, -1.0, 1.0, out=out)
        outdata[:] = out

    # ---- helpers for the GUI --------------------------------------------------------
    def tuner_snapshot(self):
        return self._tb[-4096:].copy()

    def poll_events(self):
        ev = []
        while True:
            try:
                ev.append(self.events.get_nowait())
            except queue.Empty:
                return ev
