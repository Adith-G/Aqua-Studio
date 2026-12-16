# Aqua Studio v0.1.3

A compact Windows DAW for recording guitar and audio, shaping guitar tone, and exporting a mix. The home screen starts new sessions and lists recent projects. This is a separate iteration; the original v0.1 folder is unchanged.

## Run

```powershell
pip install -r requirements.txt
python aqua_studio.py
```

## First recording

1. Connect the Blackstar ID:CORE V3 by USB and the MPK Mini by USB.
2. Open **Audio / MIDI** and choose the Blackstar audio input/output or a suitable ASIO/WASAPI device. Choose 48 kHz for a good starting point; reduce the buffer if monitoring feels delayed.
3. Select the guitar input mode that matches the Blackstar driver, then check the input meter. Use headphones when monitoring through the Aqua amp to avoid feedback.
4. Track 1 starts armed. Press **Record** (or `R`); the count-in and metronome can be adjusted in the top bar. The app records a dry guitar take so its amp and effects can be changed later.
5. The MPK Mini is detected when available. Its knobs and pads can control amp settings and transport; right-click a knob or transport control to use MIDI learn.

The interface uses the supplied dark teal, charcoal, and berry palette with an aqua vinyl mark, a brief animated opening screen, and translucent glass-style surfaces. The editing workspace carries forward project saving, audio import, track arrangement, guitar effects, tuner, MIDI control mapping, and WAV/FLAC export from v0.1. The MPK Mini currently acts as a controller; this version does not yet include MIDI note sequencing or built-in software instruments.

## Build a Windows executable

```powershell
pip install pyinstaller
pyinstaller --noconfirm --onefile --windowed --name AquaStudio --hidden-import mido.backends.rtmidi aqua_studio.py
```

Settings are stored in `%APPDATA%\AquaStudio\settings.json`.
