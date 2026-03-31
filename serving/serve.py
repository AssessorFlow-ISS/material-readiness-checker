"""
MRC Serving Layer — FastAPI app for document readability prediction.

Locally:  uvicorn serve:app --host 0.0.0.0 --port 8080
Docker:   Same command inside the container
Vertex AI: Custom container prediction server

Accepts a PDF/image file, renders pages, runs EfficientNet-B0 on each page,
returns per-page readability results + aggregated summary.
"""
import io
import json
import logging
import os
import sys
import time
from pathlib import Path

import torch
import torch.nn as nn
import numpy as np
from torchvision import models, transforms
from PIL import Image
from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse

# =============================================================================
# STRUCTURED LOGGING — outputs JSON logs for Cloud Logging / ELK
# =============================================================================
logger = logging.getLogger("mrc")
logger.setLevel(logging.INFO)

# JSON formatter for structured logging (Cloud Logging parses this automatically)


class JSONFormatter(logging.Formatter):
    def format(self, record):
        log_entry = {
            "timestamp": self.formatTime(record),
            "severity": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
        }
        if hasattr(record, "extra_data"):
            log_entry.update(record.extra_data)
        return json.dumps(log_entry)


handler = logging.StreamHandler()
handler.setFormatter(JSONFormatter())
logger.addHandler(handler)

# pdf2image for rendering PDF pages
try:
    from pdf2image import convert_from_bytes
    PDF_SUPPORT = True
except ImportError:
    PDF_SUPPORT = False


# =============================================================================
# CONFIG
# =============================================================================
MODEL_PATH = os.environ.get(
    "MODEL_PATH",
    str(Path(__file__).parent.parent / "training" / "outputs" / "model_best.pth"),
)
INPUT_SIZE = 224
DEVICE = "mps" if torch.backends.mps.is_available() else "cpu"
CLASS_NAMES = ["readable", "unreadable"]

# ImageNet normalization (must match training)
NORMALIZE_MEAN = [0.485, 0.456, 0.406]
NORMALIZE_STD = [0.229, 0.224, 0.225]


# =============================================================================
# MODEL LOADING
# =============================================================================
def load_model(model_path: str, device: str) -> nn.Module:
    """Load the trained EfficientNet-B0 model."""
    model = models.efficientnet_b0(weights=None)
    in_features = model.classifier[1].in_features
    model.classifier = nn.Sequential(
        nn.Dropout(p=0.3),
        nn.Linear(in_features, 2),
    )
    model.load_state_dict(torch.load(model_path, map_location=device, weights_only=True))
    model = model.to(device)
    model.eval()
    return model


# =============================================================================
# INFERENCE
# =============================================================================
transform = transforms.Compose([
    transforms.Resize((INPUT_SIZE, INPUT_SIZE)),
    transforms.ToTensor(),
    transforms.Normalize(mean=NORMALIZE_MEAN, std=NORMALIZE_STD),
])


def predict_page(model: nn.Module, image: Image.Image, device: str) -> dict:
    """Run prediction on a single page image."""
    img_tensor = transform(image.convert("RGB")).unsqueeze(0).to(device)

    with torch.no_grad():
        outputs = model(img_tensor)
        probabilities = torch.softmax(outputs, dim=1)
        predicted_class = torch.argmax(probabilities, dim=1).item()
        confidence = probabilities[0][predicted_class].item()

    readiness = CLASS_NAMES[predicted_class] == "readable"
    return {
        "readiness": readiness,
        "confidence": round(confidence, 4),
    }


def predict_document(model: nn.Module, pages: list[Image.Image], device: str) -> dict:
    """Run prediction on all pages of a document."""
    page_results = []
    for i, page in enumerate(pages):
        result = predict_page(model, page, device)
        result["page"] = i + 1
        page_results.append(result)

    readable_count = sum(1 for r in page_results if r["readiness"])
    unreadable_count = len(page_results) - readable_count
    avg_confidence = np.mean([r["confidence"] for r in page_results])

    # Overall readiness: majority of pages are readable
    overall_readiness = readable_count > unreadable_count

    return {
        "overall_readiness": overall_readiness,
        "overall_confidence": round(float(avg_confidence), 4),
        "total_pages": len(page_results),
        "readable_pages": readable_count,
        "unreadable_pages": unreadable_count,
        "page_results": page_results,
    }


# =============================================================================
# FASTAPI APP
# =============================================================================
app = FastAPI(
    title="Material Readiness Checker (MRC)",
    description="Document readability classification — per-page analysis",
    version="1.0.0",
)

# Load model at startup
model = None

# =============================================================================
# PREDICTION METRICS — tracked in-memory, exposed via /metrics
# =============================================================================
prediction_metrics = {
    "total_requests": 0,
    "total_pages_processed": 0,
    "total_readable": 0,
    "total_unreadable": 0,
    "total_errors": 0,
    "latency_sum_ms": 0.0,
    "confidence_sum": 0.0,
    "low_confidence_count": 0,     # confidence < 0.8 (same as active learning)
    "predictions_log": [],          # last N predictions for drift analysis
}
PREDICTIONS_LOG_MAX = 1000  # keep last 1000 predictions

# Active learning — save low-confidence images to Cloud Storage for human review
GCS_REVIEW_BUCKET = os.environ.get("GCS_REVIEW_BUCKET", "accessorflow-ml-artifacts")
GCS_REVIEW_PREFIX = os.environ.get("GCS_REVIEW_PREFIX", "review_queue")
CONFIDENCE_REVIEW_THRESHOLD = 0.8  # save images with confidence below this

# GCS client (lazy init)
_gcs_client = None


def get_gcs_client():
    global _gcs_client
    if _gcs_client is None:
        try:
            from google.cloud import storage
            _gcs_client = storage.Client()
        except Exception as e:
            logger.warning(f"Could not init GCS client: {e}")
    return _gcs_client


def log_prediction(result: dict):
    """Log prediction for monitoring and drift detection."""
    metrics = prediction_metrics

    metrics["total_requests"] += 1
    metrics["total_pages_processed"] += result.get("total_pages", 0)
    metrics["total_readable"] += result.get("readable_pages", 0)
    metrics["total_unreadable"] += result.get("unreadable_pages", 0)
    metrics["latency_sum_ms"] += result.get("inference_time_ms", 0)

    # Track confidence distribution
    for page in result.get("page_results", []):
        metrics["confidence_sum"] += page["confidence"]
        if page["confidence"] < 0.8:
            metrics["low_confidence_count"] += 1

    # Store for drift analysis (circular buffer)
    metrics["predictions_log"].append({
        "timestamp": time.time(),
        "file_name": result.get("file_name", "unknown"),
        "overall_readiness": result.get("overall_readiness"),
        "overall_confidence": result.get("overall_confidence"),
        "total_pages": result.get("total_pages"),
        "readable_pages": result.get("readable_pages"),
        "unreadable_pages": result.get("unreadable_pages"),
    })
    if len(metrics["predictions_log"]) > PREDICTIONS_LOG_MAX:
        metrics["predictions_log"] = metrics["predictions_log"][-PREDICTIONS_LOG_MAX:]

    # Structured log — print raw JSON to stdout so Cloud Logging
    # parses it as top-level jsonPayload fields (not nested in message)
    log_entry = {
        "severity": "INFO",
        "message": "prediction_complete",
        "type": "prediction",
        "file_name": result.get("file_name"),
        "overall_readiness": result.get("overall_readiness"),
        "overall_confidence": result.get("overall_confidence"),
        "total_pages": result.get("total_pages"),
        "readable_pages": result.get("readable_pages"),
        "unreadable_pages": result.get("unreadable_pages"),
        "inference_time_ms": result.get("inference_time_ms"),
    }
    print(json.dumps(log_entry), file=sys.stdout, flush=True)


@app.on_event("startup")
async def startup():
    global model
    logger.info("Loading model", extra={"extra_data": {"model_path": MODEL_PATH, "device": DEVICE}})
    model = load_model(MODEL_PATH, DEVICE)
    logger.info("Model loaded successfully")


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy", "model_loaded": model is not None}


@app.get("/metrics")
async def metrics():
    """
    Metrics endpoint for monitoring.
    Exposes prediction counts, latency, confidence distribution, and drift indicators.
    Scraped by Prometheus or checked by monitoring scripts.
    """
    m = prediction_metrics
    total = m["total_requests"]
    total_pages = m["total_pages_processed"]

    return {
        "total_requests": total,
        "total_pages_processed": total_pages,
        "total_readable_pages": m["total_readable"],
        "total_unreadable_pages": m["total_unreadable"],
        "total_errors": m["total_errors"],
        "avg_latency_ms": round(m["latency_sum_ms"] / total, 2) if total > 0 else 0,
        "avg_confidence": round(m["confidence_sum"] / total_pages, 4) if total_pages > 0 else 0,
        "readable_ratio": round(m["total_readable"] / total_pages, 4) if total_pages > 0 else 0,
        "low_confidence_count": m["low_confidence_count"],
        "low_confidence_rate": round(m["low_confidence_count"] / total_pages, 4) if total_pages > 0 else 0,
    }


@app.get("/predictions/recent")
async def recent_predictions():
    """Return recent predictions for drift analysis."""
    return {"predictions": prediction_metrics["predictions_log"][-100:]}


# =============================================================================
# ACTIVE LEARNING — save edge cases to Cloud Storage for human review
# =============================================================================
def save_edge_cases(result: dict, pages: list, file_name: str):
    """Save low-confidence page images to Cloud Storage."""
    try:
        client = get_gcs_client()
        if client is None:
            return

        bucket = client.bucket(GCS_REVIEW_BUCKET)

        for page_result in result.get("page_results", []):
            if page_result["confidence"] < CONFIDENCE_REVIEW_THRESHOLD:
                page_num = page_result["page"]
                confidence = page_result["confidence"]
                predicted = ("readable" if page_result["readiness"]
                             else "unreadable")
                timestamp = int(time.time())

                img = pages[page_num - 1]
                if not isinstance(img, Image.Image):
                    continue

                stem = Path(file_name).stem
                base_name = (f"{timestamp}_{stem}_page{page_num}"
                             f"_pred-{predicted}_conf-{confidence:.2f}")

                # Upload image to GCS
                img_buffer = io.BytesIO()
                img.save(img_buffer, format="PNG")
                img_buffer.seek(0)
                gcs_img = f"{GCS_REVIEW_PREFIX}/pending/{base_name}.png"
                bucket.blob(gcs_img).upload_from_file(
                    img_buffer, content_type="image/png"
                )

                # Upload metadata to GCS
                meta = {
                    "file_name": file_name,
                    "page": page_num,
                    "predicted_label": predicted,
                    "confidence": confidence,
                    "timestamp": timestamp,
                    "gcs_path": f"gs://{GCS_REVIEW_BUCKET}/{gcs_img}",
                    "reviewed": False,
                    "human_label": None,
                }
                gcs_meta = f"{GCS_REVIEW_PREFIX}/pending/{base_name}.json"
                bucket.blob(gcs_meta).upload_from_string(
                    json.dumps(meta, indent=2),
                    content_type="application/json",
                )

                print(json.dumps({
                    "severity": "INFO",
                    "message": "edge_case_saved",
                    "type": "active_learning",
                    "file_name": file_name,
                    "page": page_num,
                    "predicted": predicted,
                    "confidence": confidence,
                    "gcs_path": gcs_img,
                }), file=sys.stdout, flush=True)

    except Exception as e:
        logger.warning(f"Failed to save edge case: {e}")


@app.get("/review/pending")
async def review_pending():
    """List pending edge cases from Cloud Storage."""
    try:
        client = get_gcs_client()
        if client is None:
            return {"pending": [], "count": 0}

        bucket = client.bucket(GCS_REVIEW_BUCKET)
        prefix = f"{GCS_REVIEW_PREFIX}/pending/"
        blobs = bucket.list_blobs(prefix=prefix)

        items = []
        for blob in blobs:
            if blob.name.endswith(".json"):
                meta = json.loads(blob.download_as_text())
                if not meta.get("reviewed"):
                    meta["blob_name"] = blob.name
                    items.append(meta)

        return {"pending": items, "count": len(items)}
    except Exception as e:
        logger.warning(f"Failed to list pending: {e}")
        return {"pending": [], "count": 0, "error": str(e)}


@app.post("/review/label")
async def review_label(image_name: str, human_label: str):
    """
    Human labels an edge case.

    Args:
        image_name: base filename (without extension)
        human_label: 'readable' or 'unreadable'
    """
    if human_label not in ("readable", "unreadable"):
        raise HTTPException(
            status_code=400,
            detail="human_label must be 'readable' or 'unreadable'",
        )

    try:
        client = get_gcs_client()
        if client is None:
            raise HTTPException(
                status_code=503, detail="GCS not available"
            )

        bucket = client.bucket(GCS_REVIEW_BUCKET)
        pending_meta = f"{GCS_REVIEW_PREFIX}/pending/{image_name}.json"
        pending_img = f"{GCS_REVIEW_PREFIX}/pending/{image_name}.png"

        meta_blob = bucket.blob(pending_meta)
        if not meta_blob.exists():
            raise HTTPException(
                status_code=404,
                detail=f"Edge case not found: {image_name}",
            )

        # Read metadata
        meta = json.loads(meta_blob.download_as_text())
        meta["reviewed"] = True
        meta["human_label"] = human_label

        # Copy to labeled folder
        labeled_img = (f"{GCS_REVIEW_PREFIX}/labeled/"
                       f"{human_label}/{image_name}.png")
        labeled_meta = (f"{GCS_REVIEW_PREFIX}/labeled/"
                        f"{human_label}/{image_name}.json")

        # Copy image
        img_blob = bucket.blob(pending_img)
        if img_blob.exists():
            bucket.copy_blob(img_blob, bucket, labeled_img)
            img_blob.delete()

        # Save updated metadata and delete pending
        meta["gcs_path"] = f"gs://{GCS_REVIEW_BUCKET}/{labeled_img}"
        bucket.blob(labeled_meta).upload_from_string(
            json.dumps(meta, indent=2),
            content_type="application/json",
        )
        meta_blob.delete()

        print(json.dumps({
            "severity": "INFO",
            "message": "edge_case_labeled",
            "type": "active_learning",
            "image_name": image_name,
            "predicted_label": meta["predicted_label"],
            "human_label": human_label,
            "was_correct": meta["predicted_label"] == human_label,
        }), file=sys.stdout, flush=True)

        return {
            "status": "labeled",
            "image_name": image_name,
            "predicted_label": meta["predicted_label"],
            "human_label": human_label,
            "was_correct": meta["predicted_label"] == human_label,
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/review/stats")
async def review_stats():
    """Stats on reviewed edge cases in Cloud Storage."""
    try:
        client = get_gcs_client()
        if client is None:
            return {"total_reviewed": 0, "correct": 0, "incorrect": 0}

        bucket = client.bucket(GCS_REVIEW_BUCKET)
        total = 0
        correct = 0

        for label in ["readable", "unreadable"]:
            prefix = f"{GCS_REVIEW_PREFIX}/labeled/{label}/"
            blobs = bucket.list_blobs(prefix=prefix)
            for blob in blobs:
                if blob.name.endswith(".json"):
                    meta = json.loads(blob.download_as_text())
                    total += 1
                    if meta.get("predicted_label") == meta.get(
                        "human_label"
                    ):
                        correct += 1

        return {
            "total_reviewed": total,
            "correct": correct,
            "incorrect": total - correct,
            "accuracy_on_edge_cases": (
                round(correct / total, 4) if total > 0 else 0
            ),
        }
    except Exception as e:
        logger.warning(f"Failed to get review stats: {e}")
        return {"total_reviewed": 0, "error": str(e)}


@app.post("/predict")
async def predict(file: UploadFile = File(...)):
    """
    Predict document readability.

    Accepts: PDF, PNG, JPG, JPEG
    Returns: Per-page readability results + aggregated summary
    """
    if model is None:
        raise HTTPException(status_code=503, detail="Model not loaded")

    start_time = time.time()
    file_name = file.filename or "unknown"
    file_bytes = await file.read()

    # Determine file type and convert to page images
    suffix = Path(file_name).suffix.lower()

    if suffix == ".pdf":
        if not PDF_SUPPORT:
            raise HTTPException(status_code=400, detail="PDF support not available (install poppler)")
        try:
            pages = convert_from_bytes(file_bytes, dpi=200)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Failed to render PDF: {str(e)}")

    elif suffix in {".png", ".jpg", ".jpeg", ".webp"}:
        try:
            img = Image.open(io.BytesIO(file_bytes))
            pages = [img]
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Failed to open image: {str(e)}")

    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type: {suffix}. Accepted: .pdf, .png, .jpg, .jpeg",
        )

    # Run prediction
    result = predict_document(model, pages, DEVICE)
    result["file_name"] = file_name
    result["inference_time_ms"] = round((time.time() - start_time) * 1000, 2)

    # Log for monitoring and drift detection
    log_prediction(result)

    # Active learning — save edge cases for human review
    save_edge_cases(result, pages, file_name)

    return JSONResponse(content=result)


# =============================================================================
# For Vertex AI custom container — health check on /health, predictions on /predict
# Vertex AI sends POST to /predict by default for custom containers
# =============================================================================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)
