FROM python:3.11-slim

WORKDIR /app

COPY ai ./ai

RUN pip install --no-cache-dir ./ai

EXPOSE 8000

CMD ["uvicorn", "ai.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
