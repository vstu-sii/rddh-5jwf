FROM python:3.11.14-slim-bookworm@sha256:65a93d69fa75478d554f4ad27c85c1e69fa184956261b4301ebaf6dbb0a3543d AS app

WORKDIR /app

COPY locks/runtime.lock ./locks/runtime.lock
COPY locks/model.json ./locks/model.json
COPY scripts/verify_model.py ./scripts/verify_model.py
RUN pip install --no-cache-dir --require-hashes -r locks/runtime.lock

COPY app ./app
COPY backend ./backend
COPY ml/receipt_prompt.py ./ml/receipt_prompt.py
COPY schemas ./schemas
COPY migrations ./migrations
COPY frontend/app ./frontend/app

RUN useradd --create-home rddh && mkdir -p /var/log/rddh && chown rddh:rddh /var/log/rddh
USER rddh

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

FROM app AS ocr
USER root
RUN rm /etc/apt/sources.list.d/debian.sources \
    && printf 'deb [check-valid-until=no] https://snapshot.debian.org/archive/debian/20251015T000000Z bookworm main\n' > /etc/apt/sources.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
USER rddh
CMD ["uvicorn", "backend.ocr:app", "--host", "0.0.0.0", "--port", "8080"]

FROM app AS production
