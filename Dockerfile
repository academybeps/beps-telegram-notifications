FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 app && mkdir /data && chown app:app /data
COPY relay.py resolve_chat.py ./
USER app
ENV QUEUE_DB=/data/queue.sqlite
CMD ["uvicorn", "relay:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
