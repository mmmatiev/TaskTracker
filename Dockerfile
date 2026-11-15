FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 tracker
COPY tracker tracker
COPY tests tests
USER tracker
CMD ["uvicorn", "tracker.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
