# BankGuard API. Build context: the repository root (the app reads data/, config/, prompts/ and
# evaluations/ relative to it):  docker build -f backend/Dockerfile -t bankguard-api .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/opt/hf \
    BANKGUARD_VAR_DIR=/app/var \
    BANKGUARD_EVAL_RUNS_DIR=/app/var/eval_runs \
    BANKGUARD_EMBEDDING_OFFLINE=true

WORKDIR /app/backend

# Dependencies first (cached layer). Runtime dependencies only, read from pyproject.toml; the app itself runs
# from source so its repository-relative paths resolve to /app.
COPY backend/pyproject.toml ./
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" \
        > /tmp/requirements.txt \
    && pip install -r /tmp/requirements.txt

COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/alembic.ini ./
COPY data /app/data
COPY config /app/config
COPY prompts /app/prompts
COPY evaluations /app/evaluations

# The pinned embedding model is baked into the image: containers start with no network access to the hub.
RUN python -c "from huggingface_hub import hf_hub_download as d; from app.core.config import Settings; \
s = Settings(_env_file=None); [d(s.embedding_model, f, revision=s.embedding_revision) for f in ('tokenizer.json', 'onnx/model.onnx')]"

RUN useradd --create-home --uid 10001 bankguard \
    && mkdir -p /app/var \
    && chown -R bankguard:bankguard /app/var
USER bankguard

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=5 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=4).status == 200 else 1)"

# Only the frontend proxy can reach this port inside the compose network, so forwarded client IPs are trusted.
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
