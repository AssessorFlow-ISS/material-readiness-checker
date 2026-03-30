"""
MRC Serving Layer — FastAPI app for document readability prediction.

Locally:  uvicorn serve:app --host 0.0.0.0 --port 8080
Docker:   Same command inside the container
Vertex AI: Custom container prediction server

Accepts a PDF/image file, renders pages, runs EfficientNet-B0 on each page,
returns per-page readability results + aggregated summary.
"""
import io
import os
import time
from pathlib import Path

import torch
import torch.nn as nn
import numpy as np
from torchvision import models, transforms
from PIL import Image
from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse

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


@app.on_event("startup")
async def startup():
    global model
    print(f"Loading model from {MODEL_PATH}")
    print(f"Device: {DEVICE}")
    model = load_model(MODEL_PATH, DEVICE)
    print("Model loaded successfully")


@app.get("/health")
async def health():
    """Health check endpoint."""
    return {"status": "healthy", "model_loaded": model is not None}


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

    return JSONResponse(content=result)


# =============================================================================
# For Vertex AI custom container — health check on /health, predictions on /predict
# Vertex AI sends POST to /predict by default for custom containers
# =============================================================================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8080)
