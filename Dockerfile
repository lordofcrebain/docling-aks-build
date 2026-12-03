# syntax=docker/dockerfile:1.7
# doc2json: Docling with baked-in models, LibreOffice (legacy Office formats) and Tesseract (German/English OCR).
# Targets: runtime (default, also the last stage), test (runs pytest incl. PDF/scan tests).

ARG PYTHON_VERSION=3.12

FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DOCLING_ARTIFACTS_PATH=/opt/docling-models \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    OMP_NUM_THREADS=4 \
    HOME=/home/app

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui \
      tesseract-ocr tesseract-ocr-deu tesseract-ocr-eng \
      libgl1 libglib2.0-0 fonts-dejavu-core fonts-liberation2 ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# CPU-only PyTorch keeps the image about 2 GB smaller than the default CUDA build.
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch torchvision

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install .

# Bake the Docling models into the image: no Hugging Face access needed at runtime.
RUN HF_HUB_OFFLINE=0 TRANSFORMERS_OFFLINE=0 docling-tools models download -o "${DOCLING_ARTIFACTS_PATH}" \
 && chmod -R a+rX "${DOCLING_ARTIFACTS_PATH}"

RUN useradd --create-home --home-dir /home/app --uid 10001 app
USER 10001

EXPOSE 8000
CMD ["doc2json", "serve", "--host", "0.0.0.0", "--port", "8000"]


FROM runtime AS test
USER root
RUN pip install pytest httpx
COPY tests ./tests
RUN chown -R 10001 /app
USER 10001
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rs"]


FROM runtime AS final
