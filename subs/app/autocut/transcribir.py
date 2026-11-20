"""Transcripción word-level con faster-whisper, sin depender de PyAV.

Decodifica con ffmpeg a f32le 16 kHz y pasa un ndarray (evita el bug de
PyAV 15+ con `av.open(metadata_errors=...)`).

    python transcribir.py --wav voz.wav --salida words.json
"""

import argparse
import json
import subprocess


def decodificar(wav, sr=16000):
    import numpy as np

    buf = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(wav),
            "-ac",
            "1",
            "-ar",
            str(sr),
            "-f",
            "f32le",
            "-",
        ],
        check=True,
        capture_output=True,
    ).stdout
    return np.frombuffer(buf, dtype="<f4").copy()


def transcribir(wav, modelo="large-v3-turbo", idioma="es"):
    from faster_whisper import WhisperModel

    audio = decodificar(wav)
    engine = WhisperModel(modelo, device="cuda", compute_type="int8_float16")
    segments, _ = engine.transcribe(
        audio,
        language=idioma,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
    )
    words = []
    for seg in segments:
        for w in seg.words or []:
            words.append(
                {
                    "w": w.word.strip(),
                    "s": round(w.start, 3),
                    "e": round(w.end, 3),
                    "p": round(w.probability, 3),
                }
            )
    return words


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--wav", required=True)
    p.add_argument("--salida", required=True)
    p.add_argument("--modelo", default="large-v3-turbo")
    p.add_argument("--idioma", default="es")
    a = p.parse_args()
    words = transcribir(a.wav, a.modelo, a.idioma)
    with open(a.salida, "w", encoding="utf-8") as f:
        json.dump(words, f, ensure_ascii=False, indent=2)
    print(f"{len(words)} palabras -> {a.salida}")


if __name__ == "__main__":
    main()
