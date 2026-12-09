FROM python:3.11-slim AS app

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY backend ./backend
COPY schemas ./schemas
COPY migrations ./migrations
COPY frontend/app ./frontend/app

RUN useradd --create-home rddh && mkdir -p /var/log/rddh && chown rddh:rddh /var/log/rddh
USER rddh

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

FROM app AS ocr
USER root
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
USER rddh
CMD ["uvicorn", "backend.ocr:app", "--host", "0.0.0.0", "--port", "8080"]

FROM app AS production
