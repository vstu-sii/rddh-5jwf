"""Лёгкий OCR-адаптер MVP. PaddleOCR остаётся задачей AI Engineer."""

import subprocess

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile

from backend.observability import instrument
from backend.security import internal

app = FastAPI(title="RDDH OCR", dependencies=[Depends(internal)])
instrument(app, "ocr_service")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/extract")
def extract(file: UploadFile = File()):
    data = file.file.read(5_242_881)
    if len(data) > 5_242_880:
        raise HTTPException(413, "File too large")
    try:
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "rus+eng"],
            input=data,
            capture_output=True,
            timeout=20,
            check=True,
        )
    except (subprocess.SubprocessError, FileNotFoundError):
        raise HTTPException(422, "Фото не удалось прочитать; переснимите чек") from None
    return {"text": result.stdout.decode("utf-8", errors="replace")[:20_000]}
