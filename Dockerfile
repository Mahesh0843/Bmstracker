# Official Playwright image: Chromium + all system libs preinstalled (amd64 & arm64)
FROM mcr.microsoft.com/playwright/python:v1.49.0-noble

WORKDIR /app
RUN pip install --no-cache-dir playwright==1.49.0
COPY tracker.py config.json ./

ENV DATA_DIR=/data \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Kolkata
VOLUME ["/data"]

CMD ["python", "tracker.py"]
