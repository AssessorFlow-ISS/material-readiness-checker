# MRC Serving Container — for Vertex AI Custom Container deployment
# Same code runs locally (uvicorn) and in production (Vertex AI Endpoint)

FROM python:3.11-slim

# Install poppler for PDF rendering
RUN apt-get update && \
    apt-get install -y --no-install-recommends poppler-utils && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy serving code
COPY serve.py .

# Copy model weights
COPY model_best.pth .

# Set model path
ENV MODEL_PATH=/app/model_best.pth

# Vertex AI sends health checks to /health and predictions to /predict
# Port 8080 is the default for Vertex AI custom containers
EXPOSE 8080

CMD ["uvicorn", "serve:app", "--host", "0.0.0.0", "--port", "8080"]
