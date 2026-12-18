# Hearing with Whisper

Start with a local audio file and use the [voice shell](setup.md#voice-shell). Pass the path the channel returns as it is; do not copy it into the voice folder. The script decodes the file with ffmpeg and runs faster-whisper `small` on CPU with int8. The model and packages take about half a gigabyte.

```text
uv run --quiet transcribe.py '<audio-file>'
```

The printed score measures language detection. Check the wording for gaps or garbled phrases.

## transcribe.py

```python
# /// script
# requires-python = ">=3.12"
# dependencies = ["faster-whisper>=1.2", "requests", "numpy"]
# ///
"""Offline voice transcription: ffmpeg decodes, faster-whisper (small, CPU) transcribes."""

import subprocess
import sys
from pathlib import Path

import numpy as np
from faster_whisper import WhisperModel

here = Path(__file__).parent
raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", sys.argv[1], "-f", "s16le", "-ac", "1", "-ar", "16000", "-"], capture_output=True, check=True).stdout
audio = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
model = WhisperModel("small", device="cpu", compute_type="int8", download_root=str(here / "models"))
segments, info = model.transcribe(audio, beam_size=5)
print(f"[{info.language} {info.language_probability:.2f}]")
print(" ".join(s.text.strip() for s in segments))
```
