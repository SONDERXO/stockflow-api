FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY accounts.py auth_limits.py config.py database.py main.py migrate.py schemas.py security.py ./
COPY migrations/ migrations/
COPY routes/ routes/

USER 65532:65532
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
