# Image của app TaxAssistant (docs/architecture.md, Chạy ở đâu). Hai đích:
#   web       web app + luồng trả lời (mặc định của docker-compose.yml)
#   pipeline  thêm Java 21 để chạy pipeline dữ liệu (Dagster + Apache Tika)
# Model, Apache Tika, bản gốc văn bản và database không nằm trong image — gắn từ máy chủ (docker-compose.yml).
#
# Thư viện cài TRƯỚC khi chép code: lớp cài thư viện chỉ phụ thuộc pyproject.toml, nên đổi code thì Docker dùng lại lớp
# đó từ bộ nhớ đệm và build lại chỉ chép code (scripts/deploy_new_commits.sh build sau mỗi commit). Lúc cài chưa có
# app/ → gói taxassistant trong site-packages chỉ có thông tin gói, không có code; code chạy từ /app (PYTHONPATH), nên
# mọi lệnh python trong container dùng đúng một bản code.

FROM python:3.12-slim-trixie AS libraries
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 PYTHONIOENCODING=utf-8 PYTHONPATH=/app \
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_DEFAULT_TIMEOUT=60
WORKDIR /app
RUN useradd --create-home --uid 1000 app
COPY pyproject.toml ./
RUN pip install ".[answer]" && rm -rf build taxassistant.egg-info

FROM libraries AS web
COPY app ./app
# Commit đang chạy → header X-App-Version (scripts/deploy_new_commits.sh kiểm qua địa chỉ internet sau mỗi lần lên).
# Đặt sau COPY: đổi commit chỉ build lại lớp này, không đụng lớp thư viện.
ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}
USER app
CMD ["python", "-m", "app.web.server"]

FROM libraries AS pipeline
# Tika 4.1.0 cần Java 17 trở lên; laptop chạy Java 21. Java và thư viện Python hai lớp riêng: pip đứt mạng thì lần build
# sau không phải tải lại Java.
RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-21-jre-headless \
    && rm -rf /var/lib/apt/lists/*
RUN pip install ".[ingest,pipeline]" && rm -rf build taxassistant.egg-info
COPY app ./app
USER app
# chạy job, ghi data/pipeline_status.json, email cho quản trị khi lỗi (app/pipeline/run_weekly_update.py)
CMD ["python", "-m", "app.pipeline.run_weekly_update"]
