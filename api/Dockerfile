FROM python:3.11-slim

WORKDIR /app

# Empêche Python de bufferiser les logs (affichage immédiat dans docker compose logs)
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY api.py .

EXPOSE 8000

CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]