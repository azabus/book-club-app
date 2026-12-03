FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home app
COPY app.py .
COPY migrate.py .
COPY migrations ./migrations
USER app
EXPOSE 8000
CMD ["sh", "-c", "python migrate.py apply && exec uvicorn app:app --host 0.0.0.0 --port 8000"]
