import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from transformers import pipeline

MODEL_ID = os.getenv("AUDIO_MODEL_ID", "cxlrd/revix-AST-engine-knock")
SERVICE_TOKEN = os.getenv("AUDIO_SERVICE_TOKEN", "")
MAX_BYTES = 20 * 1024 * 1024

app = FastAPI(title="AutoDoctor Audio Service", version="0.1.0")
classifier = None


@app.on_event("startup")
def load_model() -> None:
    global classifier
    # CPU mode keeps the service compatible with a basic hosted Space.
    classifier = pipeline("audio-classification", model=MODEL_ID, device=-1)


def check_token(authorization: str | None) -> None:
    if not SERVICE_TOKEN:
        raise HTTPException(status_code=503, detail="Audio service token is not configured")
    expected = f"Bearer {SERVICE_TOKEN}"
    if authorization != expected:
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok" if classifier is not None else "loading", "model": MODEL_ID}


@app.post("/analyze")
async def analyze_audio(
    file: UploadFile = File(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    check_token(authorization)
    suffix = Path(file.filename or "recording.bin").suffix.lower()
    allowed = {".wav", ".mp3", ".ogg", ".oga", ".m4a", ".aac", ".flac", ".webm", ".mp4", ".mov"}
    if suffix not in allowed:
        raise HTTPException(status_code=415, detail="Unsupported audio format")

    raw = await file.read(MAX_BYTES + 1)
    if not raw:
        raise HTTPException(status_code=400, detail="Empty audio file")
    if len(raw) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="Audio file exceeds 20 MB")
    if classifier is None:
        raise HTTPException(status_code=503, detail="Model is still loading")

    with tempfile.TemporaryDirectory() as temp_dir:
        source = Path(temp_dir) / f"source{suffix}"
        converted = Path(temp_dir) / "audio.wav"
        source.write_bytes(raw)
        try:
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file,pipe", "-i", str(source), "-vn", "-t", "20",
                 "-ac", "1", "-ar", "16000", str(converted)],
                check=True, capture_output=True, timeout=45,
            )
        except subprocess.TimeoutExpired:
            raise HTTPException(status_code=422, detail="Audio conversion timed out")
        except subprocess.CalledProcessError:
            raise HTTPException(status_code=422, detail="Could not decode this audio file")

        try:
            predictions = classifier(str(converted), top_k=2)
        except Exception:
            raise HTTPException(status_code=422, detail="Model could not analyze this recording")

    return {
        "model": MODEL_ID,
        "task": "engine_knock_binary_classification",
        "predictions": [
            {"label": str(item["label"]), "score": float(item["score"])}
            for item in predictions
        ],
        "notice": (
            "Experimental screening result only. Model labels and scores are not a "
            "vehicle diagnosis. Confirm findings with a qualified mechanic."
        ),
    }
