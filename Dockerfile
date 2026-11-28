# Image của app TaxAssistant (docs/architecture.md, Chạy ở đâu). Hai đích:
#   web       web app + luồng trả lời (mặc định của docker-compose.yml)
#   pipeline  thêm Java 21 để chạy pipeline dữ liệu (Dagster + Apache Tika)
# Model, Apache Tika, bản gốc văn bản và database không nằm trong image — gắn từ máy chủ (docker-compose.yml).

FROM python:3.12-slim-trixie AS web
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY pyproject.toml ./
COPY app ./app
RUN pip install ".[answer]" \
    && useradd --create-home --uid 1000 app
USER app
CMD ["python", "-m", "app.web.server"]

FROM web AS pipeline
USER root
# Tika 4.1.0 cần Java 17 trở lên; laptop chạy Java 21
RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-21-jre-headless \
    && rm -rf /var/lib/apt/lists/* \
    && pip install ".[ingest,pipeline]"
USER app
# chạy job, ghi data/pipeline_status.json, email cho quản trị khi lỗi (app/pipeline/run_weekly_update.py)
CMD ["python", "-m", "app.pipeline.run_weekly_update"]
