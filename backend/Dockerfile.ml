FROM python:3.12-slim

WORKDIR /app

# Minimal runtime system packages for PostgreSQL client, OpenMP, and Tesseract OCR (Marathi, Hindi, English)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    libpq5 \
    libgomp1 \
    tesseract-ocr \
    tesseract-ocr-mar \
    tesseract-ocr-hin \
    tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

# Install uv for deterministic package installation
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

# Install core dependencies plus CPU ONNX Runtime, OCR, and offline faster-whisper (no PyTorch/CUDA)
COPY requirements.txt .
RUN uv pip install --system --no-cache -r requirements.txt \
    "onnxruntime>=1.19.0" \
    "tokenizers>=0.19.0" \
    "numpy>=1.26.4" \
    "pytesseract>=0.3.10" \
    "Pillow>=10.3.0" \
    "faster-whisper>=1.0.3" \
    "av>=11,<19"

# Copy backend source
COPY src/ /app/src/

ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=4 \
    ONNX_INTRA_OP_THREADS=4 \
    MURIL_MODEL_DIR=/models/muril \
    EMBEDDINGS_MODEL_DIR=/models/embeddings \
    STGNN_MODEL_DIR=/models/stgnn \
    WHISPER_MODEL_DIR=/models/whisper \
    OCR_LANGUAGES=mar+hin+eng

# Non-root worker user
RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app
USER appuser

CMD ["celery", "-A", "eureka.core.celery_app.celery_app", "worker", "--loglevel=info", "-c", "2", "-Q", "processor,ml_inference"]
