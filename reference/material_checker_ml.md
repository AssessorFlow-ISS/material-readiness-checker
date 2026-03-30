# Material Readiness Checker (MRC) — ML Design Document

> **Purpose:** Single source of truth for the Material Readiness Checker ML model before coding begins.
> **Service #11** in AssessorFlow. The only ML model in the system — everything else uses LLMs.
> **Owner:** Thet Naung Soe
> **Last Updated:** 28 March 2026

---

## 1. What Is the MRC?

The Material Readiness Checker is a **binary image classification model** deployed on a **Vertex AI Endpoint**. Its job is to determine whether an uploaded document (PDF/DOCX) is **readable and parseable** — i.e., not blurry, corrupted, or otherwise unusable for downstream OCR and text extraction.

It answers one question: **"Can this document be read?"**

- `readiness: true` → document is readable
- `readiness: false` → document is blurry, corrupted, or unreadable

It also returns a `confidence` score (0.0–1.0).

---

## 2. Where MRC Sits in the Architecture

### Role: A Tool Used by the Validator Agent

MRC is **not** a standalone decision-maker. It is a **tool** called by the **Validator Agent (#12)**. The Validator Agent is the centralized quality gate for all content entering the system.

```
Orchestrator
  │
  └──Pub/Sub──→ Validator Agent (#12)
                  │
                  ├── Tool 1: Material Readiness Checker (#11, Vertex AI Endpoint)
                  │             → blur/readability classification
                  │
                  ├── Tool 2: Vertex AI Vision (OCR)
                  │             → text extraction from PDFs/documents
                  │
                  └── Tool 3: Content Safety Check (LLM reasoning)
                                → harmful content, PII, copyright detection
```

The Validator Agent orchestrates all three tools and makes the final `PROCEED`/`TERMINATE` decision per file. MRC provides one signal (readability) that the Validator Agent reasons about — it does **not** simply apply a boolean threshold.

### When MRC Is Called

| Phase | Trigger | What Gets Validated |
|-------|---------|---------------------|
| Phase 3 | Orchestrator publishes `assessorflow.validation.trigger` | Assessor-uploaded learning materials (PDF/DOCX) |
| Phase 3 | Same trigger | Assessor-uploaded marking rubrics (PDF/DOCX), if any |
| Phase 5 | Orchestrator publishes `assessorflow.validation.trigger` after web research | Web Research Agent collected content (`.md` files + images) |

---

## 3. API Contract (Vertex AI Prediction Endpoint)

MRC is deployed as a Vertex AI Endpoint. The Validator Agent calls it via the standard Vertex AI prediction API.

### Request

```
POST https://{region}-aiplatform.googleapis.com/v1/projects/{project_id}/locations/{region}/endpoints/{endpoint_id}:predict
Authorization: Bearer {gcp_access_token}
```

```json
{
  "instances": [
    {
      "file_name": "world_history.pdf",
      "storage_path": "gs://bucket/assessments/uuid/world_history.pdf"
    }
  ]
}
```

### Response

The response provides **per-page classification** so the Validator Agent can reason about partial readability rather than receiving a single opaque boolean.

```json
{
  "predictions": [
    {
      "file_name": "world_history.pdf",
      "overall_readiness": true,
      "overall_confidence": 0.87,
      "total_pages": 10,
      "readable_pages": 8,
      "unreadable_pages": 2,
      "page_results": [
        { "page": 1, "readiness": true,  "confidence": 0.98 },
        { "page": 2, "readiness": true,  "confidence": 0.95 },
        { "page": 3, "readiness": false, "confidence": 0.35 },
        { "page": 4, "readiness": true,  "confidence": 0.92 },
        { "page": 5, "readiness": true,  "confidence": 0.97 },
        { "page": 6, "readiness": true,  "confidence": 0.91 },
        { "page": 7, "readiness": false, "confidence": 0.28 },
        { "page": 8, "readiness": true,  "confidence": 0.99 },
        { "page": 9, "readiness": true,  "confidence": 0.94 },
        { "page": 10, "readiness": true, "confidence": 0.96 }
      ]
    }
  ]
}
```

| Field | Type | Notes |
|-------|------|-------|
| overall_readiness | boolean | `true` if majority of pages are readable. Summary signal for quick checks |
| overall_confidence | float (0.0–1.0) | Average confidence across all pages |
| total_pages | integer | Number of pages in the document |
| readable_pages | integer | Count of pages classified as readable |
| unreadable_pages | integer | Count of pages classified as unreadable |
| page_results | array | Per-page classification — each page has its own `readiness` and `confidence` |
| page_results[].page | integer | Page number (1-indexed) |
| page_results[].readiness | boolean | `true` = this page is readable, `false` = this page is blurry/corrupted |
| page_results[].confidence | float (0.0–1.0) | Model confidence for this specific page |

### How the Validator Agent uses this

The Validator Agent receives the rich per-page response and **reasons** about it:

```
Scenario A — mostly readable (8/10 pages):
  → PROCEED with message: "8 of 10 pages readable. Pages 3 and 7
     are blurry — extracted text from these pages may be incomplete."

Scenario B — mostly unreadable (2/10 pages):
  → TERMINATE with reason_code: BLURRY_UNREADABLE
     message: "Only 2 of 10 pages are readable. Document is too
     degraded for reliable text extraction."

Scenario C — borderline (5/10 pages):
  → Validator Agent weighs other signals (content safety, OCR output)
     and makes a judgment call based on the assessment context.
```

The model itself is still a simple binary classifier per page. The **serving layer** wraps it: renders all pages → runs the model on each page → aggregates into the rich response above.

### Infrastructure

| Parameter | Value |
|-----------|-------|
| Hosting | Vertex AI Endpoint |
| Region | `asia-southeast1` (same as GKE cluster) |
| Auth | GCP Workload Identity (K8s service account) |
| Config | Endpoint URL, project_id, region, endpoint_id via environment variables |

---

## 4. What the Model Needs to Do (Classification Task)

### Problem Definition

Given an image (rendered page from a PDF/DOCX), classify it as:

- **Readable** — text is clear, layout is parseable, suitable for OCR extraction
- **Unreadable** — blurry, low resolution, corrupted, heavily distorted, or otherwise not suitable for reliable text extraction

This is a **binary image classification** task.

### Input

- Document pages rendered as images (e.g., PDF pages converted to images)
- Supported file types: PDF, DOCX (pages rendered to images before inference)

### Output (per page)

- `readiness`: boolean (this page is readable or not)
- `confidence`: float (0.0–1.0) (model certainty for this page)

The serving layer aggregates per-page results into a rich response with `overall_readiness`, page counts, and the full `page_results` array (see Section 3 API Contract).

### Key Consideration

The Validator Agent does **not** blindly trust MRC's output. From the API contract:

> *"The Validator Agent uses this as one input for its reasoning — it does not simply apply a boolean threshold but reasons about whether the document is usable for the assessment purpose."*

By providing **per-page results**, the Validator Agent can make nuanced decisions. A 10-page document with 2 blurry pages (80% readable) might still get `PROCEED` with a note about reduced OCR quality on those pages. A document with 8 blurry pages (20% readable) would get `TERMINATE`. The Validator Agent has the granular data to reason about these cases — not just a single boolean.

---

## 5. Approach: Pre-Trained Model

Per professor's recommendation, we use a **pre-trained model** rather than training from scratch.

### Why Pre-Trained?

1. MRC is a focused binary classification task (readable vs unreadable)
2. Pre-trained image classification models (e.g., ResNet, EfficientNet, MobileNet) already understand visual features like edges, textures, and blur patterns
3. Fine-tuning on a small dataset of blurry/clear document images is sufficient
4. Faster development, proven performance

### Candidate Pre-Trained Models

| Model | Size | Why Consider |
|-------|------|-------------|
| EfficientNet-B0/B1 | Small | Good accuracy-to-size ratio, efficient inference on Vertex AI |
| MobileNetV2/V3 | Very small | Fast inference, good for simple binary classification |
| ResNet-50 | Medium | Well-understood, strong baseline, widely supported |

### Fine-Tuning Strategy

1. **Base model:** Load pre-trained weights (ImageNet)
2. **Replace final classification head:** Binary output (readable vs unreadable)
3. **Training data:** Dataset of document page images — clear vs blurry/corrupted
4. **Augmentation:** Add synthetic blur, noise, compression artifacts to clean document images to create unreadable samples
5. **Fine-tune:** Train the classification head (and optionally unfreeze later layers) on the document readability dataset

---

## 6. Training Data Strategy

### Real-World Inputs MRC Will See

Assessors upload diverse document types. MRC must handle all of them:

| Type | Example | Frequency |
|------|---------|-----------|
| **Digital PDF** | Textbook chapter, slides exported to PDF | Common |
| **Scanned document** | Printed worksheet scanned via flatbed scanner | Common |
| **Phone photo of handwritten notes** | Assessor/student takes phone photo of handwritten page, saves as PDF | **Primary use case** |
| **Phone photo of printed text** | Phone photo of a textbook page | Common |
| **DOCX** | Word document (always clean/digital) | Common — always readable |

The hardest case is **phone photos of handwritten notes** — they have uneven lighting, shadows, skewed angles, and faint pen marks. MRC must distinguish between "imperfect but readable" (still PROCEED) and "genuinely unreadable" (TERMINATE).

### Data Categories

| Category | Label | What It Means |
|----------|-------|---------------|
| Readable | 1 (positive) | A human can read the content — even if imperfect (slight shadows, mild skew, phone photo quality) |
| Unreadable | 0 (negative) | Content is NOT readable — severe blur, too dark, out of focus, illegible |

### Dataset Composition (~1000 images per class)

**Readable (~1000 images):**

| Source Type | Count | Where From |
|-------------|-------|-----------|
| Digital PDF pages | ~300 | Rendered from real educational PDFs |
| Scanned documents | ~200 | Public datasets (RVL-CDIP) |
| Phone photos of printed text | ~250 | Public datasets + self-captured |
| Phone photos of handwritten notes | ~250 | IAM Handwriting Dataset + Kaggle + self-captured |

**Unreadable (~1000 images) — generated via augmentation from the readable set:**

| Source Type | Count | Augmentation Applied |
|-------------|-------|---------------------|
| Degraded digital pages | ~300 | Gaussian blur, noise, compression artifacts |
| Degraded scans | ~200 | Heavy blur, noise, low resolution |
| Degraded phone photos of printed text | ~250 | Motion blur, extreme low-light, out of focus |
| Degraded phone photos of handwriting | ~250 | Severe blur, too dark, too far away, illegible |

### Data Sources

| Source | What It Provides | Effort |
|--------|-----------------|--------|
| **IAM Handwriting Dataset** | 1500+ pages of handwritten English text, high-res scans | Free download |
| **Kaggle handwritten document datasets** | Full-page handwritten documents (not single characters like MNIST) | Free download |
| **RVL-CDIP** | 400k document images across 16 categories (letters, forms, memos, etc.) | Free download |
| **Self-captured handwriting** | 10-20 pages of handwritten notes photographed with phone in various conditions (good light, bad light, blurry, angled) | 1-2 hours |
| **Self-rendered PDFs** | Render pages from any educational PDFs to images | Automated via script |

### Data Augmentation for Unreadable Samples

A Python script generates the "unreadable" class by applying realistic degradations to clean images:

- **Gaussian blur** at varying kernel sizes (simulates out-of-focus camera)
- **Motion blur** (simulates hand shake during photo capture)
- **JPEG compression artifacts** at very low quality (simulates over-compressed files)
- **Noise injection** — Gaussian and salt-and-pepper (simulates poor camera sensor)
- **Resolution downscaling + upscaling** (simulates low-res scans or zoomed-out photos)
- **Brightness reduction** (simulates poor lighting / too dark)
- **Partial occlusion** (simulates finger in frame, folded pages)
- **Combinations** of the above for realistic multi-degradation scenarios

### Data Management with Vertex AI Datasets

We use **Vertex AI Datasets** to manage training data — no need for external tools like DVC or Git LFS since we're fully on GCP.

| Capability | What Vertex AI Datasets Provides |
|------------|----------------------------------|
| **Storage** | Backed by Cloud Storage — upload images + labels via console or API |
| **Versioning** | Native dataset versioning — track changes (new samples, relabeling, augmentation) |
| **Train/val/test split** | Built-in automatic splitting |
| **Labeling** | Built-in labeling UI (Vertex AI Data Labeling) |
| **Lineage** | Automatic link to Vertex AI Experiments — every training run records which dataset version was used |

- **"Garbage in, garbage out"** still applies — data quality is the foundation
- Data changes must be versioned just like code changes
- Every training run must reference a specific dataset version for reproducibility

---

## 7. MLOps Lifecycle (Slide 01 — Full Lifecycle)

The course defines 7 stages in the MLOps lifecycle. MRC must implement all of them:

```
┌─────────────────────────────────────────────────────────────────┐
│                    MLOps Lifecycle (MRC)                         │
│                                                                 │
│  1. Data Collection & Preparation                               │
│     └─→ 2. Experimentation & Development                       │
│            └─→ 3. Model Training Pipeline                       │
│                   └─→ 4. Model Evaluation & Validation          │
│                          └─→ 5. Model Deployment                │
│                                 └─→ 6. Model Monitoring         │
│                                        └─→ 7. Model Retraining  │
│                                               └─→ (back to 1)  │
└─────────────────────────────────────────────────────────────────┘
```

### Stage 1: Data Collection & Preparation

- **Data ingestion:** Collect document images (clean + blurry/corrupted)
- **Cleaning & validation:** Remove duplicates, verify labels, ensure consistent image dimensions
- **Labeling:** Binary labels — `readable` (1) vs `unreadable` (0)
- **Feature engineering:** Image preprocessing (resize to model input size, normalization)
- "Garbage in, garbage out" — data quality is the foundation

### Stage 2: Experimentation & Development

- **Model selection:** Compare EfficientNet, MobileNet, ResNet on validation set
- **Hyperparameter tuning:** Learning rate, batch size, number of unfrozen layers, augmentation intensity
- **Cross-validation:** k-fold to ensure robustness given our small dataset
- **Experiment tracking:** Log every run with Vertex AI Experiments (params, metrics, artifacts)

### Stage 3: Model Training Pipeline

- **Pipeline automation:** Reproducible training pipeline (not ad-hoc notebook runs)
- **Training script** that takes config (model type, hyperparams, data version) and outputs a trained model
- **Distributed training:** Not needed for MRC (small model, small dataset) but pipeline should be structured to support it

### Stage 4: Model Evaluation & Validation

- **Classification metrics** (from Slide 03):
  - **Accuracy:** (TP + TN) / Total
  - **Precision:** TP / (TP + FP) — important: a false positive means we let a blurry doc through
  - **Recall:** TP / (TP + FN) — important: a false negative means we reject a readable doc
  - **F1 Score:** Harmonic mean of precision and recall
- **Error analysis:** Examine misclassified samples to understand failure modes
- **Validation gate:** Model must meet minimum metric thresholds before it can proceed to deployment

### Stage 5: Model Deployment

- See Section 13 (CI/CD Pipeline) and Section 14 (Deployment to Vertex AI)

### Stage 6: Model Monitoring

- See Section 15 (Monitoring & Logging)

### Stage 7: Model Retraining & Governance

- See Section 16 (Retraining Triggers) and Section 17 (Governance & Security)

---

## 8. Experiment Tracking & Model Registry with Vertex AI

We use **Vertex AI** natively for the full ML lifecycle instead of MLflow. Since AssessorFlow already runs entirely on GCP, this eliminates the need to host and maintain a separate MLflow server.

### What to Track Per Experiment Run

| Category | Examples |
|----------|---------|
| **Parameters** | model_type (efficientnet_b0), learning_rate (0.001), batch_size (32), epochs (20), unfrozen_layers (10), data_version (v1.2) |
| **Metrics** | accuracy, precision, recall, f1_score, val_loss, inference_latency_ms |
| **Artifacts** | trained model file (model.pth / saved_model), confusion matrix plot, classification report, training curves |
| **Tags** | experiment purpose, dataset version, git commit hash |

### Vertex AI Components We Use

| Component | Purpose for MRC |
|-----------|----------------|
| **Vertex AI Experiments** | Log params, metrics, artifacts for every training run |
| **Vertex AI Model Registry** | Store, version, and manage trained models |
| **Vertex AI Endpoints** | Serve model via prediction API (already in our API contract) |
| **Vertex AI Model Monitoring** | Drift detection, prediction monitoring |
| **Vertex AI Training** | Managed training jobs (optional — can also train locally and upload) |

### Model Promotion via CI/CD (Not Labels)

Instead of MLflow's label-based staging (Dev/Staging/Prod tags on a single server), we use **real environment separation** managed by CI/CD:

```
CI/CD trains & validates model
  → Upload to Vertex AI Model Registry
  → Deploy to STAGING Vertex AI Endpoint → run smoke tests
  → If pass → Deploy to PRODUCTION Vertex AI Endpoint (canary)
  → If fail → stop, alert, rollback
```

Each stage is a **real, isolated deployment target** — not just a label. The model is actually running and being tested at each stage.

- Vertex AI Model Registry tracks version history and metadata
- CI/CD pipeline (GitHub Actions) controls which version goes where
- Rollback = redeploy the previous model version to the production endpoint

### Reproducibility (Slide 01)

Every training run must be reproducible from scratch:
- Same code (Git commit hash)
- Same data (versioned dataset)
- Same environment (Docker image / requirements.txt)
- Same hyperparameters (logged in Vertex AI Experiments)
- Vertex AI Experiments stores all run metadata in Vertex AI ML Metadata, queryable via GCP console or API

---

## 9. Integration Flow (End-to-End)

```
Phase 3 starts:
  1. Orchestrator publishes assessorflow.validation.trigger → Validator Agent
  2. Validator Agent calls GetMaterials (gRPC) → gets file metadata + storage_path
  3. Validator Agent downloads file from Cloud Object Storage
  4. Validator Agent sends file to MRC (Vertex AI Endpoint)
  5. MRC serving layer:
       → Renders each document page to an image
       → Runs the classification model on each page individually
       → Returns rich response: per-page readiness + confidence + summary
  6. Validator Agent reasons about the per-page results:
       → IF enough pages are readable (e.g., 8/10):
            → Runs OCR (Vertex AI Vision) on readable pages → extracts text
            → Runs content safety check (LLM) on extracted text
            → IF safe → passes text to Knowledge Service (ProcessMaterial gRPC)
            → Updates assessment_materials.readiness_status = PROCEED
            → validation_message = "8 of 10 pages readable. Pages 3,7 may have reduced OCR quality."
       → IF too few pages are readable (e.g., 2/10):
            → Updates assessment_materials.readiness_status = TERMINATE
            → reason_code = BLURRY_UNREADABLE
            → validation_message = "Only 2 of 10 pages are readable."
            → Workflow terminated
  7. Validator Agent publishes assessorflow.validation.complete with results
```

---

## 10. Reason Codes (Terminal Signal)

When MRC flags a document as unreadable, the Validator Agent uses these reason codes:

| Reason Code | Source | Description |
|-------------|--------|-------------|
| `VALIDATION_PASSED` | MRC + OCR + Safety | All checks passed |
| `BLURRY_UNREADABLE` | MRC | Document is blurry or unreadable |
| `HARMFUL_CONTENT` | Content Safety (LLM) | Harmful content detected |
| `PII_DETECTED` | Content Safety (LLM) | Personally identifiable information found |
| *(others per taxonomy)* | Various | See CR-STA-001 Q-7 for full taxonomy |

---

## 11. Scope Boundaries

### MRC Does:
- Binary classification: readable vs unreadable (**per page**)
- Returns per-page results (readiness + confidence for each page)
- Aggregates into summary (overall_readiness, readable/unreadable page counts)
- Enables the Validator Agent to reason about partial readability

### MRC Does NOT:
- OCR (that's Vertex AI Vision)
- Content safety checking (that's LLM reasoning in Validator Agent)
- Make PROCEED/TERMINATE decisions (that's the Validator Agent)
- Store any data (it's stateless — no database tables)
- Communicate via Pub/Sub (it's called synchronously by Validator Agent)

---

## 12. MLOps Tool Stack (Slide 02 — Implement CI/CD Table)

Mapped from the course's 10-stage tool table to MRC's specific needs:

| # | Stage | Tool | Purpose for MRC |
|---|-------|------|-----------------|
| 1 | Version Control | **Git + GitHub** | Track code, model configs, training scripts |
| 2 | CI/CD Orchestration | **GitHub Actions** | Automate testing, linting, model packaging, deployment |
| 3 | Data & Feature Management | **Vertex AI Datasets** | Version, label, and manage training datasets (document images). Built-in train/val/test split and lineage tracking |
| 4 | Experiment Tracking | **Vertex AI Experiments** | Log metrics, params, artifacts per training run |
| 5 | Model Registry | **Vertex AI Model Registry** | Store, version, manage models. Promotion via CI/CD pipeline (not labels) |
| 6 | Pipeline Orchestration | **Vertex AI Pipelines (KFP)** for training pipeline + **GitHub Actions** for CI/CD | KFP orchestrates the ML training pipeline (ingest → preprocess → train → evaluate → register). GitHub Actions orchestrates CI/CD (lint, test, security scan, build, deploy) |
| 7 | Testing | **pytest** | Data validation, model quality tests, unit tests |
| 8 | Containerization | **Docker** | Package model + dependencies for reproducible serving |
| 9 | Deployment | **FastAPI** (local) / **Vertex AI Endpoint** (prod) | Serve model as prediction API |
| 10 | Monitoring | **Vertex AI Model Monitoring** + **Prometheus/Grafana** (infra) + **Evidently AI** (drift) | Monitor drift, performance, alerts |

---

## 13. CI/CD Pipeline for MRC (Slide 02)

### Why Traditional CI/CD Is Not Enough (Slide 02)

Traditional software CI/CD assumes code is deterministic, tests are pass/fail, and behavior is stable. ML breaks all three:
- Model outputs are probabilistic, not deterministic
- Tests include data validation and model quality checks (not just unit tests)
- Production behavior can degrade silently over time (drift)

### Two Orchestrators — Clear Separation of Concerns

```
GitHub Actions                          Vertex AI Pipelines (KFP)
(CI/CD — code quality & deployment)     (ML Pipeline — training lifecycle)

Handles:                                Handles:
  - Lint, SAST, container scan            - Data ingestion from Vertex AI Datasets
  - Unit tests                            - Preprocessing & augmentation
  - Build Docker image                    - Model training (fine-tune EfficientNet)
  - Push to Artifact Registry             - Evaluation (metrics gate)
  - Trigger KFP pipeline                  - Register model in Vertex AI Model Registry
  - Deploy to Vertex AI Endpoint
  - Smoke tests                         Each step = a KFP @component
  - Canary promotion                    Each component = its own container
                                        Logged in Vertex AI Experiments automatically
```

### CI Pipeline — GitHub Actions (on push / pull_request)

```yaml
# Continuous Integration — code quality & security
steps:
  1. Checkout code
  2. Install dependencies (pip install -r requirements.txt)
  3. Lint & static analysis (flake8, pylint)
  4. SAST scan (SonarQube or Bandit — security vulnerabilities)
  5. Run unit tests (pytest — code tests)
  6. Build Docker image
  7. Container image scan (Trivy — dependency vulnerabilities)
  8. Push Docker image to GCP Artifact Registry
```

### Training Pipeline — Vertex AI Pipelines / KFP (triggered by GitHub Actions or manual)

```python
# ML Training Pipeline — defined in KFP
@component
def ingest_data() -> Dataset:
    # Pull versioned dataset from Vertex AI Datasets
    # Compensation: delete invalid records

@component
def preprocess(data: Dataset) -> Dataset:
    # Resize to 224x224, normalize, augment
    # Compensation: revert to original dataset version

@component
def train(data: Dataset) -> Model:
    # Fine-tune EfficientNet-B0 on document images
    # Log params + metrics to Vertex AI Experiments
    # Compensation: delete model artifacts

@component
def evaluate(model: Model) -> bool:
    # Accuracy, Precision, Recall, F1
    # Gate: must meet minimum thresholds
    # If fail → pipeline stops, alert sent

@component
def register(model: Model):
    # Upload to Vertex AI Model Registry (new version)
    # Compensation: remove model version

@pipeline
def mrc_training_pipeline():
    data = ingest_data()
    processed = preprocess(data)
    model = train(processed)
    passed = evaluate(model)
    with Condition(passed == True):
        register(model)
```

Each `@component` runs in its own container — isolated, logged, compensable. This IS the Saga pattern implemented natively via KFP.

### CD Pipeline — GitHub Actions (on merge to main / release tag)

```yaml
# Continuous Deployment — deploy to Vertex AI
steps:
  1. Checkout latest code
  2. Run ALL automated tests (unit + data validation + model validation)
  3. DAST scan (OWASP ZAP — runtime endpoint vulnerabilities)
  4. Trigger KFP training pipeline on Vertex AI Pipelines (if retraining needed)
  5. Wait for pipeline completion → model registered in Vertex AI Model Registry
  6. Deploy to Vertex AI Endpoint (staging first):
     - Deploy to staging endpoint
     - Run smoke tests against staging endpoint
  7. Promote to production:
     - Deploy to production Vertex AI Endpoint
     - Use deployment strategy (canary or blue/green)
  8. Notification of deployment outcome
```

### CI/CD Artifacts (Slide 02 — MLOps vs DevOps)

| Traditional DevOps | MLOps (MRC) |
|-------------------|-------------|
| Code binaries | Code + data + trained model + config |
| Unit & integration tests | Data validation + model quality checks + unit tests |
| Immediate failures | Silent performance decay (drift) |
| Replace application | Promote model versions |
| Revert code | Roll back model + data version |
| Change trigger: code change | Change trigger: code, data, OR concept drift |

---

## 14. Deployment to Vertex AI (Slide 04)

### GCP Platform — MRC Deployment

Since AssessorFlow runs on GCP (Vertex AI, GKE, Cloud Storage), MRC deploys natively:

| Component | GCP Service |
|-----------|-------------|
| Model Training | Vertex AI Training (managed training jobs) |
| Training Pipeline | Vertex AI Pipelines (KFP) — orchestrates ingest → preprocess → train → evaluate → register |
| Model Registry | Vertex AI Model Registry |
| Model Serving | Vertex AI Endpoint (online prediction) |
| Container Registry | GCP Artifact Registry |
| Data Storage | Vertex AI Datasets + Cloud Storage |
| CI/CD | GitHub Actions (code quality, security, deployment) |
| Monitoring | Vertex AI Model Monitoring + Cloud Monitoring |
| Drift Detection | Vertex AI Model Monitoring |
| Security | IAM, VPC, Workload Identity |

### Serving Container

Vertex AI supports:
- **Pre-built containers** for TensorFlow, PyTorch, scikit-learn
- **Custom containers** if needed

For MRC, a pre-built TensorFlow or PyTorch serving container is sufficient.

### Model Versioning

- Model version tracked in Vertex AI Model Registry
- Also tracked in `token_usage_ledger` (per schema.md Section 6) for drift detection
- New model versions can be deployed to the same endpoint with traffic splitting for canary deployment

### Deployment Strategies (Slide 02)

| Strategy | Description | Use for MRC |
|----------|-------------|-------------|
| **Blue/Green** | V2 live alongside V1; switch after confirmed working | Good for major model updates |
| **Canary** | V2 handles small % of traffic (e.g. 5-10%), gradually increase | Recommended for MRC — safe rollout |
| **Rolling Update** | V2 progressively replaces V1 without downtime | Alternative to canary |
| **Shadowing** | Requests sent to both V1 and V2, but V2 doesn't respond to client | Good for validation before any live traffic |

### Containerization (Slide 04)

Containers are critical for ML reproducibility:
- Same Docker image for dev, test, prod — no "works on my laptop" issues
- Training jobs run as short-lived containers
- Inference (MRC endpoint) runs as a long-lived service
- Easy to replicate, restart, rollback

---

## 15. Monitoring & Logging (Slide 03)

### Infrastructure Metrics

| Metric | Description | Tool |
|--------|-------------|------|
| CPU & memory usage | Resource utilization of the serving endpoint | Prometheus + Grafana / Cloud Monitoring |
| Request volume | Prediction requests per second | Cloud Monitoring |
| Inference latency | Time per prediction call (p50, p95, p99) | Cloud Monitoring |
| Request success/failure rate | Error rate of prediction endpoint | Cloud Monitoring |
| Request/response payload size | Size of image payloads | Cloud Monitoring |
| Model load time | Startup latency on deployment | Cloud Monitoring |

### ML Model Metrics (Classification — Slide 03)

Since MRC is a classification model, we track these specific metrics:

| Metric | Description | Why It Matters for MRC |
|--------|-------------|----------------------|
| **Accuracy** | (TP + TN) / Total | Overall correctness |
| **Precision** | TP / (TP + FP) | False positive = blurry doc passes → bad OCR downstream |
| **Recall** | TP / (TP + FN) | False negative = readable doc rejected → unnecessary workflow termination |
| **F1 Score** | Harmonic mean of precision & recall | Balanced measure |

### Data Drift & Quality Metrics (Slide 03)

| Metric | Description | MRC Application |
|--------|-------------|-----------------|
| **Data Drift** | Distribution shift in input features (KS test, PSI) | Are incoming document images different from training data? (e.g., new scan types, different resolutions) |
| **Target Drift** | Change in label distribution over time | Are we seeing more/fewer blurry documents than during training? |
| **Feature Missing Rate** | % of missing/malformed inputs | Corrupt image files, empty uploads |
| **Outlier Rate** | Inputs significantly different from training set | Unusual file types, extreme resolutions |
| **Feature Importance Drift** | Change in key contributing features | Shift in what makes documents unreadable |
| **Input Schema Changes** | Structural differences in incoming data | API contract changes, new file formats |

### Latency & Throughput Metrics (Slide 03)

| Metric | Description |
|--------|-------------|
| Inference Latency | Time taken for a single prediction |
| Throughput | Predictions per second the endpoint can handle |
| Time to Load Model | Startup latency when model is deployed/restarted |

### Monitoring Tools

| Tool | Purpose |
|------|---------|
| **Vertex AI Model Monitoring** | Data drift detection, prediction monitoring (GCP-native) |
| **Evidently AI** | Open-source drift monitoring, integrates with pipelines |
| **Prometheus + Grafana** | Infrastructure metrics (CPU, memory, latency, throughput) — already in AssessorFlow's observability stack |
| **Cloud Logging** | Centralized log aggregation (GCP-native) |

### Aggregated Logging (Slide 03)

In production, MRC runs in a container alongside other agents/services. Each has its own logs. The solution:

```
MRC container → writes logs to local file
  → Lightweight log shipping agent (e.g., Fluentd/Fluent Bit) ships raw logs
    → Log transformer/parser
      → Central log server (Cloud Logging / ELK stack)
        → Dashboards (Grafana / Kibana)
```

### What to Log

| Category | Examples |
|----------|---------|
| **Prediction logs** | Input file_name, readiness result, confidence score, inference time |
| **Error logs** | Failed predictions, malformed inputs, model load failures |
| **Experiment logs** | Hyperparameters, metrics, artifacts (via Vertex AI Experiments) |
| **Model registry logs** | Model version promoted, stage transitions |
| **Drift alerts** | When drift metrics exceed thresholds |

---

## 16. Retraining Triggers (Slide 02)

MRC will degrade over time if the nature of incoming documents changes. Retraining is triggered by:

| Trigger | Description | MRC Example |
|---------|-------------|-------------|
| **Scheduled Retraining** | Train on a fixed schedule with latest data | Monthly retrain during low-traffic hours |
| **Data Drift** | Input data distribution changes | New types of scanned documents (e.g., phone photos vs flatbed scans) |
| **Target Drift** | Label distribution shifts over time | Proportion of blurry vs readable docs changes |
| **Concept Drift** | Relationship between features and labels changes | What "readable" means evolves (e.g., new OCR can handle lower quality) |
| **Dips in Accuracy** | Model metrics degrade below threshold | Precision drops below acceptable level |
| **Bugs / Unexpected Predictions** | Anomalous outputs detected in production | Model consistently returning high confidence for obviously blurry docs |

### Retraining Pipeline

```
Trigger detected (drift / schedule / manual)
  → Pull latest versioned dataset from Vertex AI Datasets
  → Run training pipeline (same as CI — automated, not ad-hoc)
  → Evaluate on test set
  → If metrics pass → upload to Vertex AI Model Registry (new version)
  → Run CD pipeline → staging endpoint → production endpoint (canary)
  → Log retraining event for audit
```

---

## 17. Governance & Security (Slide 01, 02)

### Governance (Slide 01)

| Aspect | MRC Implementation |
|--------|-------------------|
| **Model Explainability** | Log confidence scores, feature attribution (e.g., Grad-CAM to show which image regions drive the prediction) |
| **Auditability** | Every model version, training run, dataset version, and deployment is tracked in Vertex AI Experiments + Vertex AI Model Registry |
| **Access Controls** | RBAC on model registry, training pipelines, and deployment endpoints. Only trusted CI/CD bots can deploy to production |
| **Ethical & Bias Evaluation** | Ensure model doesn't systematically reject documents from specific sources, languages, or scan qualities |

### Security Best Practices (Slide 02)

| Practice | Tool / Approach | MRC Implementation |
|----------|-----------------|--------------------|
| **Authentication & Authorization** | RBAC + SSO | Role-based access to Vertex AI, GitHub, GCP console. Restrict deploy permissions to CI/CD bots |
| **Secret Management** | GCP Secret Manager | Never hardcode API keys or credentials. Inject via CI/CD environment variables. GCP Workload Identity for service auth |
| **SAST (Static Application Security Testing)** | SonarQube / Bandit | Scan training code and serving code for vulnerabilities and code smells in CI pipeline |
| **DAST (Dynamic Application Security Testing)** | OWASP ZAP | Scan the FastAPI/serving endpoint for injection, XSS, CSRF, insecure headers |
| **Container Image Scan** | Trivy | Scan Docker image and all dependencies for known vulnerabilities before deployment |

### Security in CI/CD Pipeline

```
Code push
  → SAST scan (Bandit/SonarQube — code vulnerabilities)
  → Unit tests + model validation
  → Docker build
  → Container image scan (Trivy — dependency vulnerabilities)
  → DAST scan (OWASP ZAP — runtime endpoint vulnerabilities)
  → If all pass → deploy
```

---

## 18. Scaling (Slide 04)

### Cloud-Native Architecture for MRC

MRC follows the cloud-native principles from the course:

| Principle | MRC Application |
|-----------|----------------|
| **Independent scaling of pipeline stages** | Training scales with GPU pools; inference (Vertex AI Endpoint) scales with horizontal autoscaling independently |
| **Containers = reproducibility + horizontal scale** | Same Docker image for dev, test, prod. Training as short-lived containers, serving as long-lived service |
| **Kubernetes orchestration** | Vertex AI handles this for endpoints; GKE handles it for the Validator Agent calling MRC |
| **Control plane vs data plane separation** | Control plane = Vertex AI Model Registry, CI/CD pipelines, policies. Data plane = training jobs, Vertex AI endpoint serving |
| **Event-driven pipelines** | Drift detected → trigger retraining → trigger evaluation → trigger deployment. No manual coordination |

### Autoscaling the Inference Endpoint

Vertex AI Endpoint supports:
- Scale up on demand (more prediction requests from Validator Agent)
- Scale down when idle (no assessments being validated)
- Pay only for what you use

### Why Not Monolith Pipeline (Slide 04)

The course warns against monolith ML pipelines. MRC avoids this by separating:
- **Training** (batch, GPU, infrequent) from **Serving** (online, CPU, always-on)
- **Data prep** from **Model evaluation** from **Deployment**
- Each stage can fail, scale, and iterate independently

---

## 19. Saga Design Pattern for ML Pipeline (Slide 04 — Original)

The course teaches the **Saga Design Pattern** for scaling ML pipelines. Instead of treating the entire ML lifecycle as a single monolithic transaction, break it into smaller, independent steps — each with a **compensation action** (rollback) if it fails.

### Why Saga for MRC?

- **Resilient:** A failure in deployment won't corrupt the model registry
- **Auditable:** Each step is logged independently
- **Compensable:** Easy rollback on failures at any stage
- **Modular:** Encourages reusable, containerized ML steps
- **Scalable:** The system can safely scale because each step is isolated

### MRC Saga Steps

| Step | Saga Step | Action | Compensation (Rollback) |
|------|-----------|--------|------------------------|
| 1 | Data Ingest | Collect and store document images | Delete invalid/corrupt records |
| 2 | Preprocess | Clean, normalize, augment images | Revert changes, restore original dataset version |
| 3 | Train Model | Fine-tune pre-trained model on data | Delete model artifacts from this run |
| 4 | Evaluate | Run metrics (accuracy, precision, recall, F1) | Log failure, no model to clean up |
| 5 | Register Model | Upload to Vertex AI Model Registry | Remove model version from registry |
| 6 | Deploy Model | Deploy to Vertex AI Endpoint | Rollback to previous model version on endpoint |
| 7 | Notify | Send completion alert (Slack/email) | Send failure alert |

### Orchestration Approach

- **Orchestrated Saga** (recommended for ML): Two central coordinators with clear separation:
  - **Vertex AI Pipelines (KFP)** orchestrates the training saga (Steps 1-5) — each step is a `@component` running in its own container. KFP handles step sequencing, failure detection, and logging natively
  - **GitHub Actions** orchestrates the deployment saga (Steps 6-7) — triggered after KFP pipeline completes successfully
- Each KFP component is isolated, logged in Vertex AI Experiments, and compensable
- If any step fails, subsequent steps don't run and compensation actions execute in reverse order

### Implementation Status

**Pipeline code:** Complete and compiled (`pipeline/mrc_pipeline.py` → `pipeline/mrc_pipeline.json`)

**4 KFP components implemented:**
1. `ingest_data` — downloads dataset from Cloud Storage
2. `train_model` — fine-tunes EfficientNet-B0, outputs metrics (accuracy, precision, recall, F1)
3. `evaluate_and_compare` — checks thresholds AND compares new model against previous best in Vertex AI Experiments. Only promotes if new model is better
4. `upload_model` — uploads to `gs://.../models/latest/` only if `evaluate_and_compare` returns True

**Comparison intelligence (Step 3):**
- First gate: minimum thresholds (accuracy >= 90%, precision >= 90%, recall >= 85%, F1 >= 87%)
- Second gate: fetch previous best F1 from Vertex AI Experiments — reject if new model is worse
- Prevents regression: a model that passes thresholds but is worse than production gets rejected

**Known issue:** Vertex AI `custom_model_training_cpus` quota in `asia-southeast1` is limited to 1 for this project. KFP pipeline requires at least 2 CPUs. Quota increase has been requested. Pipeline graph renders correctly on Vertex AI console and code compiles successfully — pending quota approval to run end-to-end.

**Workaround:** Local training with `python3 training/train.py --experiment` performs the same training + evaluation + auto-upload workflow. The comparison logic (vs previous best) is unique to the KFP pipeline.

---

## 20. Cost Optimization (Slide 04 — Original)

### Infrastructure Right-Sizing

| Strategy | MRC Application |
|----------|----------------|
| **Auto-scaling K8s pods** | Vertex AI Endpoint auto-scales based on prediction demand from Validator Agent |
| **Serverless for bursty workloads** | Consider Cloud Functions / Cloud Run for scheduled retraining triggers |
| **Job scheduling in off-peak hours** | Schedule retraining during low-traffic hours (e.g., overnight) |

### Resource Quotas

- Define per-project quotas (CPU, GPU, storage) for training jobs
- Track infrastructure usage with Prometheus + Grafana
- Estimate infra costs with Terraform Cost Estimation before deploying

### Storage Optimization (GCP Storage Tiers)

| Storage Tier | Cost | What Goes Here | Access Pattern |
|-------------|------|----------------|----------------|
| **Standard** | Highest | Current production model, active dataset versions | Frequent — used by live endpoint and active training |
| **Nearline** (30-day min) | Lower | Recent model versions for rollback (last 2-3 versions) | Infrequent — only accessed if rollback needed |
| **Coldline** (90-day min) | Lower still | Old model versions kept for audit | Rare — only accessed for auditing/investigation |
| **Archive** (365-day min) | Cheapest | Very old models/datasets for compliance retention | Almost never — regulatory/compliance purposes only |

**Automatic lifecycle policies** — set once, runs forever:

```
Rule 1: Move objects older than 60 days  → Nearline
Rule 2: Move objects older than 180 days → Coldline
Rule 3: Move objects older than 365 days → Archive
Rule 4: Delete objects older than 730 days (optional)
```

Example over time:
```
model-v5 (current production)     → Standard
model-v4 (previous, 1 month old) → Standard (rollback candidate)
model-v3 (3 months old)          → Nearline (auto-moved)
model-v2 (7 months old)          → Coldline (auto-moved)
model-v1 (13 months old)         → Archive (auto-moved)
```

### A/B Testing Before Full Deployment

- Use Vertex AI Endpoint traffic splitting to prove a new model is better before committing
- Deploy model-v2 alongside model-v1 → split traffic (90/10) → compare metrics → promote or remove
- Avoids unnecessary full deployments of models that turn out to be worse

### Model Serving Cost

- MRC is called only during material validation (Phase 3 and Phase 5) — it's **not** a high-traffic endpoint
- Consider **scaling to zero** when no assessments are being validated (Vertex AI supports min replica = 0 with cold start)
- Monitor with Prometheus + Grafana to right-size the endpoint

---

## 21. Environment Segregation (Slide 04 — Best Practices)

Use a **multi-environment strategy** for dev/test/prod segregation:

| Environment | Purpose | MRC Usage |
|-------------|---------|-----------|
| **Development** | Local experimentation, notebook-based exploration | Train model locally, log to Vertex AI Experiments |
| **Staging** | Pre-production validation, integration tests | Deploy to staging Vertex AI Endpoint, run smoke tests |
| **Production** | Live serving to Validator Agent | Production Vertex AI Endpoint with canary deployment |

- Each environment has its own GCP project or namespace
- CI/CD pipeline promotes models across these environments (not label-based staging)
- CI/CD promotes models across environments only after passing all quality gates

---

## 22. End-to-End MLSecOps Pipeline Summary

Putting it all together — the complete lifecycle for MRC:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                        MRC MLSecOps Pipeline                                │
│                                                                             │
│  DATA                                                                       │
│  ├── Collect document images (clean + blurry)                               │
│  ├── Label (readable / unreadable)                                          │
│  ├── Augment (blur, noise, compression)                                     │
│  ├── Version dataset (Vertex AI Datasets)                                    │
│  └── Validate (schema, distribution, completeness)                          │
│                                                                             │
│  EXPERIMENT                                                                 │
│  ├── Select model (EfficientNet / MobileNet / ResNet)                       │
│  ├── Tune hyperparameters                                                   │
│  ├── Train (fine-tune pre-trained model)                                    │
│  ├── Track with Vertex AI Experiments (params, metrics, artifacts)          │
│  └── Cross-validate                                                         │
│                                                                             │
│  EVALUATE                                                                   │
│  ├── Accuracy, Precision, Recall, F1                                        │
│  ├── Error analysis (examine misclassifications)                            │
│  └── Gate: metrics must pass thresholds                                     │
│                                                                             │
│  CI (GitHub Actions — on push/PR)                                           │
│  ├── Lint + SAST scan (Bandit/SonarQube)                                    │
│  ├── Unit tests (pytest)                                                    │
│  ├── Build Docker image                                                     │
│  ├── Container image scan (Trivy)                                           │
│  └── Push image to GCP Artifact Registry                                    │
│                                                                             │
│  TRAIN (Vertex AI Pipelines / KFP)                                          │
│  ├── Ingest data from Vertex AI Datasets                                    │
│  ├── Preprocess (resize, normalize, augment)                                │
│  ├── Train (fine-tune EfficientNet)                                         │
│  ├── Evaluate (metric thresholds gate)                                      │
│  └── Register in Vertex AI Model Registry                                   │
│                                                                             │
│  CD (GitHub Actions — on merge/release)                                     │
│  ├── DAST scan (OWASP ZAP)                                                  │
│  ├── Trigger KFP pipeline (if retraining needed)                            │
│  ├── Deploy to Vertex AI (staging endpoint → canary → production endpoint)  │
│  └── Notify team                                                            │
│                                                                             │
│  MONITOR (Continuous)                                                       │
│  ├── Infrastructure: CPU, memory, latency, throughput (Prometheus/Grafana)  │
│  ├── ML metrics: accuracy, precision, recall, F1 (Vertex AI Monitoring)     │
│  ├── Drift: data drift, target drift, concept drift (Evidently AI)          │
│  ├── Logging: aggregated logs to Cloud Logging                              │
│  └── Alerts: on degradation or anomalies                                    │
│                                                                             │
│  RETRAIN (Triggered)                                                        │
│  ├── Trigger: drift detected / scheduled / manual                           │
│  ├── Pull latest versioned dataset from Vertex AI Datasets                   │
│  ├── Run training pipeline                                                  │
│  ├── Evaluate → gate → CI/CD → deploy                                       │
│  └── Log retraining event for audit                                         │
│                                                                             │
│  GOVERN                                                                     │
│  ├── Explainability (confidence scores, Grad-CAM)                           │
│  ├── Auditability (Vertex AI Experiments + Model Registry)                  │
│  ├── Access control (RBAC, Workload Identity)                               │
│  ├── Secret management (GCP Secret Manager)                                 │
│  └── Bias evaluation (cross-source fairness)                                │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 23. Design Decisions (Finalized)

All open questions have been resolved:

### D1. Model Choice → EfficientNet-B0

| Considered | Decision | Reason |
|-----------|----------|--------|
| EfficientNet-B0 | **Selected** | Best accuracy-to-size ratio. Small enough for fast inference on Vertex AI, accurate enough for production |
| MobileNetV2/V3 | Rejected | Designed for mobile edge devices — we're on Vertex AI, don't need that level of compression |
| ResNet-50 | Rejected | Overkill for binary classification — larger model with no meaningful accuracy gain for this task |

### D2. Page-Level vs Document-Level → Page-Level with Aggregation

- Classify **every page individually**
- Aggregate into rich response: `overall_readiness`, `readable_pages`, `unreadable_pages`, `page_results[]`
- Validator Agent reasons about per-page results (e.g., "8/10 pages readable → PROCEED with note")
- See Section 3 (API Contract) for full response format

### D3. Training Dataset → Self-Generated + Public Datasets + Augmentation

- **~1000 images per class** (readable / unreadable)
- 4 source types: digital PDFs, scanned docs, phone photos of printed text, phone photos of handwritten notes
- Public datasets: IAM Handwriting, Kaggle handwritten docs, RVL-CDIP
- Self-captured: 10-20 handwritten pages photographed in various conditions
- Unreadable class generated via augmentation (blur, noise, compression, dark, motion blur)
- See Section 6 for full dataset composition

### D4. Confidence Threshold Guidance → Yes, Guidance Bands (Not Hard Gates)

| Confidence Range | Interpretation |
|-----------------|----------------|
| `>= 0.8` | High confidence — model is sure about this page |
| `0.5 – 0.8` | Medium confidence — Validator Agent should weigh other signals |
| `< 0.5` | Low confidence — model is uncertain about this page |

These are guidance for the Validator Agent's reasoning, not hard cutoffs. The Validator Agent makes the final PROCEED/TERMINATE decision.

### D5. Image Preprocessing → 224x224, ImageNet Normalization

- Render PDF pages at **150-200 DPI**
- Resize to **224x224 pixels** (EfficientNet-B0 standard input size)
- Preserve aspect ratio with padding if needed
- Normalize using ImageNet mean `[0.485, 0.456, 0.406]` and std `[0.229, 0.224, 0.225]`

### D6. Batch vs Single Inference → Batch Per Document

- One API call per document
- Serving layer renders all pages → runs model on all pages as a batch → returns aggregated response
- Externally: one request per document. Internally: batch inference across pages for efficiency

### D7. Framework → PyTorch

| Considered | Decision | Reason |
|-----------|----------|--------|
| PyTorch | **Selected** | EfficientNet-B0 via torchvision is standard. KFP works with any framework. Vertex AI has pre-built PyTorch serving containers. Most widely used in CV research |
| TensorFlow | Rejected | Tighter Vertex AI integration but less flexible. PyTorch is the CV community standard |

### D8. Metric Thresholds → Precision-Weighted Gates

| Metric | Minimum Threshold | Why |
|--------|------------------|-----|
| **Accuracy** | >= 90% | Overall correctness |
| **Precision** | >= 90% | **Critical** — false positive = blurry doc passes → garbage OCR → bad chunks in Knowledge Service |
| **Recall** | >= 85% | False negative = readable doc rejected → assessor re-uploads (inconvenient but not harmful) |
| **F1** | >= 87% | Balanced measure |

Precision is weighted higher than recall because letting a bad document through causes **downstream system failures**, while rejecting a good document only causes **user inconvenience**.

### D9. Drift Monitoring Frequency → Daily Batch + Event-Driven Alerts

| Method | When | What |
|--------|------|------|
| **Daily batch** | Every 24 hours | Check accumulated predictions — input distribution, confidence distribution, readable/unreadable ratio |
| **Event-driven alerts** | Real-time | Trigger on anomalies — sudden spike in low-confidence predictions, sudden shift in readable/unreadable ratio |

MRC is low-traffic (only called during Phase 3 and Phase 5). Per-request monitoring is wasteful. Daily batch with anomaly alerts is the right balance.

---

## 24. Summary

The Material Readiness Checker is a focused, well-scoped ML component, but it requires the **full MLSecOps lifecycle** as taught in the course:

| Aspect | What We Build |
|--------|--------------|
| **Model** | Binary image classification (readable vs unreadable) — fine-tuned pre-trained model |
| **Experiment Tracking** | Vertex AI Experiments (params, metrics, artifacts) |
| **Data Management** | Vertex AI Datasets (versioning, labeling, train/val/test split, lineage) |
| **Training Pipeline** | Vertex AI Pipelines (KFP) — ingest → preprocess → train → evaluate → register (Saga pattern, each step is a containerized component) |
| **CI/CD** | GitHub Actions — lint, SAST, container scan, DAST, trigger KFP pipeline, deploy to Vertex AI |
| **Security** | SAST (Bandit), DAST (OWASP ZAP), container scan (Trivy), secret management (GCP Secret Manager), RBAC |
| **Deployment** | Vertex AI Endpoint with canary deployment strategy |
| **Monitoring** | Infrastructure (Prometheus/Grafana), ML metrics (Vertex AI Monitoring), drift (Evidently AI), logs (Cloud Logging) |
| **Retraining** | Triggered by drift detection, scheduled, or manual — automated pipeline |
| **Governance** | Explainability, auditability, access control, bias evaluation |

This is the **only ML model** in AssessorFlow. Everything else uses LLMs. The professor has approved and recommended using pre-trained models rather than training from scratch.
