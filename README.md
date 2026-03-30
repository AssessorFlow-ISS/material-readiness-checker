# Material Readiness Checker (MRC)

> **Service #11** in AssessorFlow — the only ML model in the system.

Binary image classification model that determines whether uploaded documents (PDF/DOCX) are readable and parseable for downstream OCR and text extraction.

## Architecture

MRC is a **tool** used by the Validator Agent (#12). It provides a readability signal per page — the Validator Agent makes the final PROCEED/TERMINATE decision.

```
Validator Agent
  ├── Tool 1: MRC (this service) → blur/readability classification
  ├── Tool 2: Vertex AI Vision   → OCR text extraction
  └── Tool 3: Content Safety     → harmful content detection
```

## Model

- **Architecture:** EfficientNet-B0 (fine-tuned from ImageNet weights)
- **Task:** Binary classification — readable vs unreadable (per page)
- **Framework:** PyTorch
- **Serving:** FastAPI + Docker → Vertex AI Endpoint

## Project Structure

```
material-checker/
├── dataset/
│   ├── scripts/            # Data collection and augmentation pipeline
│   └── raw_sources/        # Source PDFs and handwritten photos (not in git)
├── training/
│   └── train.py            # Model training script
├── serving/
│   ├── serve.py            # FastAPI prediction server
│   ├── Dockerfile          # Container for Vertex AI deployment
│   └── requirements.txt    # Python dependencies
├── .github/workflows/
│   ├── ci.yml              # CI: lint, SAST, tests, Docker build, container scan
│   └── cd.yml              # CD: deploy to Vertex AI (staging → production)
├── reference/              # Architecture and design docs
├── slides/                 # Course slides (MLOps)
└── slides_explanation/     # Slide summaries
```

## API

```
POST /predict  (multipart/form-data, field: file)

Response:
{
  "overall_readiness": true,
  "overall_confidence": 0.87,
  "total_pages": 10,
  "readable_pages": 8,
  "unreadable_pages": 2,
  "page_results": [
    { "page": 1, "readiness": true, "confidence": 0.98 },
    ...
  ]
}
```

## Infrastructure (Terraform)

GCP resources managed via Terraform at `infra/ml-model/`:
- Cloud Storage: `gs://accessorflow-ml-artifacts`
- Artifact Registry: `asia-southeast1-docker.pkg.dev/accessorflow/mrc-serving`
- Vertex AI Endpoints: staging + production
- Service Account: `mrc-ml-sa`

## Local Development

```bash
# Train model
python training/train.py

# Run serving locally
cd serving && python serve.py
# → http://localhost:8080/docs

# Build dataset
python dataset/scripts/build_dataset.py
```
