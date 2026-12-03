FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PROTOTYPE_UI=/app/services/frontend/prototype.html
WORKDIR /app
COPY requirements-prototype.txt .
RUN pip install --no-cache-dir -r requirements-prototype.txt && useradd --create-home app
COPY services/backend/prototype.py services/backend/prototype.py
COPY services/frontend/prototype.html services/frontend/prototype.html
USER app
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn prototype:app --app-dir services/backend --host 0.0.0.0 --port ${PORT:-8000}"]
