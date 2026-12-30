FROM python:3.12.7-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.lock ./requirements.lock
RUN pip install --no-cache-dir -r requirements.lock
COPY environment/ ./environment/
COPY db/init/ ./db/init/
COPY fixtures/ ./fixtures/
COPY instruction.md ./instruction.md
COPY LICENSE ./LICENSE
RUN useradd --create-home --uid 10001 fleet && chown -R fleet:fleet /app
USER fleet
WORKDIR /app/environment
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=6 \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"
CMD ["python3", "-m", "fleet_routing", "serve", "--host", "0.0.0.0", "--port", "8080"]
