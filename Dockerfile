# syntax=docker/dockerfile:1

# ---------- 构建阶段 ----------
FROM python:3.11-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 先拷贝依赖声明，最大化层缓存命中
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --prefix=/install .

# ---------- 运行阶段 ----------
FROM python:3.11-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    INSPECTION_ENV=production \
    INSPECTION_LOG_LEVEL=INFO

# 非 root 运行
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin appuser

WORKDIR /app

COPY --from=builder /install /usr/local
COPY config ./config

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz').status==200 else 1)"

CMD ["python", "-m", "inspection_agent.cli", "serve", "--host", "0.0.0.0", "--port", "8000"]
