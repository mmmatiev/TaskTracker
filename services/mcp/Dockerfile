FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN --mount=type=cache,target=/root/.cache/pip pip install --timeout 100 --retries 5 -r requirements.txt
COPY main.py healthcheck.py ./
RUN useradd --system --uid 10001 --no-create-home axis
USER axis
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD ["python", "healthcheck.py"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8444", "--ssl-certfile", "/run/axis/tls.crt", "--ssl-keyfile", "/run/axis/tls.key", "--no-access-log"]
