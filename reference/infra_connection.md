# MRC Infrastructure Connection Reference

> Maps material-checker repo resources to GCP infrastructure provisioned by Terraform.
> Infra Terraform module: `/Users/thetnaungsoe/Desktop/accessor_flow/infra/ml-model/`

---

## GCP Resources → How material-checker Uses Them

| GCP Resource | Terraform Output | Used By | How |
|-------------|-----------------|---------|-----|
| `gs://accessorflow-ml-artifacts/models/` | `ml_artifacts_bucket_url` | CI/CD pipeline | Upload `model_best.pth` after training |
| `gs://accessorflow-ml-artifacts/datasets/` | `ml_artifacts_bucket_url` | Vertex AI Datasets | Training data uploaded here, linked to Vertex AI Datasets |
| `gs://accessorflow-ml-artifacts/pipelines/` | `ml_artifacts_bucket_url` | KFP pipeline | Pipeline artifacts and intermediate outputs |
| `asia-southeast1-docker.pkg.dev/accessorflow/mrc-serving` | `mrc_docker_repository_url` | CI/CD pipeline | Push MRC Docker image (Dockerfile in `serving/`) |
| Vertex AI Endpoint (staging) | `mrc_staging_endpoint_id` | CI/CD pipeline | Deploy model for smoke tests before production |
| Vertex AI Endpoint (production) | `mrc_production_endpoint_id` | Validator Agent | Live prediction endpoint — called during Phase 3 and Phase 5 |
| `mrc-ml-sa` service account | `mrc_ml_sa_email` | GitHub Actions | Authenticates CI/CD to GCP for all ML operations |

## Deployment Flow

```
material-checker repo                          GCP (provisioned by Terraform)
─────────────────────                          ────────────────────────────────

training/train.py
  → trains model locally
  → outputs model_best.pth

serving/Dockerfile
  → builds Docker image
  → COPY model_best.pth

CI/CD (GitHub Actions)
  → docker build
  → docker push ───────────────────→  Artifact Registry (mrc-serving)
  → upload model ──────────────────→  Cloud Storage (ml-artifacts/models/)
  → deploy to staging ─────────────→  Vertex AI Endpoint (staging)
  → smoke tests against staging
  → deploy to production ──────────→  Vertex AI Endpoint (production)
                                      ↑
                                      Validator Agent calls this
```

## Environment Variables Needed

| Variable | Value | Source |
|----------|-------|--------|
| `GCP_PROJECT_ID` | `accessorflow` | Terraform variable |
| `GCP_REGION` | `asia-southeast1` | Terraform variable |
| `GCP_SA_KEY` | Base64 JSON key | Terraform output `mrc_ml_sa_key` |
| `DOCKER_REPO` | `asia-southeast1-docker.pkg.dev/accessorflow/mrc-serving` | Terraform output `mrc_docker_repository_url` |
| `STAGING_ENDPOINT_ID` | Endpoint ID | Terraform output `mrc_staging_endpoint_id` |
| `PRODUCTION_ENDPOINT_ID` | Endpoint ID | Terraform output `mrc_production_endpoint_id` |
| `ML_BUCKET` | `gs://accessorflow-ml-artifacts` | Terraform output `ml_artifacts_bucket_url` |

## Terraform State

| Module | State Location |
|--------|---------------|
| ml-model | `gs://accessorflow-terraform-state/ml-model/` |
| Other infra modules | Same bucket, different prefixes (see infra repo) |
