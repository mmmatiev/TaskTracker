FROM python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
WORKDIR /app
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install --timeout 100 --retries 5 -r requirements.txt
COPY axis_core ./axis_core
COPY alembic.ini .
COPY migrations ./migrations
USER 65534:65534
EXPOSE 8445 8446 9102
HEALTHCHECK --interval=10s --timeout=5s --retries=3 CMD python -c "import ssl,urllib.request; c=ssl.create_default_context(cafile='/run/axis/ca.crt'); urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=c)).open('https://core:8445/live',timeout=3).close()" || exit 1
CMD ["python", "-m", "axis_core"]
