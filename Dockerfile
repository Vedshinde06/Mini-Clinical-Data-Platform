# The query API with the release that `run` made on your computer. No raw data, key or log goes in: see .gcloudignore.
FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY clinic clinic
COPY config config
COPY questions questions
COPY out/release/research.duckdb out/release/research.duckdb
RUN useradd --no-create-home visitor && chown visitor out
USER visitor
# Cloud Run sets PORT, and serve reads it.
CMD ["python", "-m", "clinic", "serve", "--host", "0.0.0.0"]
