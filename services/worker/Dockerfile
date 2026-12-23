FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
WORKDIR /app
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install --timeout 100 --retries 5 -r requirements.txt
COPY axis_worker ./axis_worker
USER 65534:65534
EXPOSE 9104
HEALTHCHECK --interval=10s --timeout=5s --retries=3 CMD python -c "import socket; s=socket.create_connection(('127.0.0.1',8765),3); assert s.recv(2)==b'OK'" || exit 1
CMD ["python", "-m", "axis_worker"]
