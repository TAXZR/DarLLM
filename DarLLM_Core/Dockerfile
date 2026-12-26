FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIP_DISABLE_PIP_VERSION_CHECK=1

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin darllm
WORKDIR /opt/darllm

COPY pyproject.toml requirements-core.txt README.md ./
COPY app ./app

RUN pip install --no-cache-dir --disable-pip-version-check . \
    && mkdir -p /sandbox/work /sandbox/out \
    && chown -R darllm:darllm /opt/darllm /sandbox

ENV PYTHONPATH=/opt/darllm

USER 10001:10001
WORKDIR /sandbox/work

ENTRYPOINT ["python", "-m", "app.core.sandbox_worker"]
