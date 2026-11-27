"""Transcripción word-level con faster-whisper, sin depender de PyAV.

Decodifica con ffmpeg a f32le 16 kHz y pasa un ndarray (evita el bug de
PyAV 15+ con `av.open(metadata_errors=...)`).

    python transcribir.py --wav voz.wav --salida words.json

El VAD de faster-whisper viene DESACTIVADO (``--vad`` para activarlo): en
grabaciones con muchas tomas y pausas, ``restore_speech_timestamps`` corrió
los tiempos ~3,5 s y se comió una frase dicha en bajo volumen ("Si pensás
lo contrario, tendrás"). El silencio ya se recorta después en
``pipeline.recortar_silencios``, así que el VAD no aporta nada acá.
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


def transcribir(
    wav, modelo="large-v3-turbo", idioma="es", vad=False, dispositivo="cuda"
):
    from faster_whisper import WhisperModel

    audio = decodificar(wav)
    # En GPU conviene int8_float16; en CPU CTranslate2 no lo soporta.
    tipo = "int8_float16" if dispositivo == "cuda" else "int8"
    engine = WhisperModel(modelo, device=dispositivo, compute_type=tipo)
    opciones = {
        "language": idioma,
        "word_timestamps": True,
        "vad_filter": bool(vad),
    }
    if vad:
        opciones["vad_parameters"] = {"min_silence_duration_ms": 500}
    segments, _ = engine.transcribe(audio, **opciones)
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
    p.add_argument("--dispositivo", default="cuda", help="cuda o cpu")
    p.add_argument(
        "--vad", action="store_true", help="activar VAD (desactivado por defecto)"
    )
    a = p.parse_args()
    words = transcribir(a.wav, a.modelo, a.idioma, vad=a.vad, dispositivo=a.dispositivo)
    with open(a.salida, "w", encoding="utf-8") as f:
        json.dump(words, f, ensure_ascii=False, indent=2)
    print(f"{len(words)} palabras -> {a.salida}")


if __name__ == "__main__":
    main()
