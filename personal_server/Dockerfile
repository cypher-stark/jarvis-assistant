# Cloud Run / VPS image for the JARVIS personal server (no pairing).
# Build from the repo root:
#   docker build -f personal_server/Dockerfile -t jarvis-personal-server .
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py ui.py ./
COPY core ./core
COPY memory ./memory
COPY actions ./actions
COPY plugins ./plugins
COPY personal_server ./personal_server
COPY config ./config

# Mount config/api_keys.json at runtime from Secret Manager; never bake keys in.
ENV PORT=8080
ENV PERSONAL_SERVER_HOST=0.0.0.0
EXPOSE 8080

# PERSONAL_SERVER_KEY is REQUIRED at deploy time (never bake it into the image).
CMD ["python", "personal_server/server.py"]
