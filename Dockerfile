FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000
WORKDIR /workspace

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY environment ./environment

EXPOSE 8000
CMD ["uvicorn", "environment.app.dispatch_api:app", "--host", "0.0.0.0", "--port", "8000"]
