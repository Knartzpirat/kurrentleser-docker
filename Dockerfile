FROM python:3.12-slim
LABEL org.opencontainers.image.source="https://github.com/Knartzpirat/kurrentleser-docker"
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core tzdata libarchive-tools && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ .
COPY pc-helfer/ ./helfer/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Europe/Berlin \
    KL_BIND=0.0.0.0 KL_DATEN=/config KL_QUELLE=/data/scans KL_AUSGABE=/data/ausgewertet
EXPOSE 8377
USER 99:100
CMD ["python", "gui.py"]
