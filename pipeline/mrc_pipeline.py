"""
MRC Training Pipeline — Kubeflow Pipelines (KFP) on Vertex AI.

Automated training lifecycle with intelligence:
  1. Ingest data from Cloud Storage
  2. Train EfficientNet-B0
  3. Evaluate new model
  4. Compare against current production model
  5. Only promote if new model is better

Usage:
  python pipeline/mrc_pipeline.py              # compile pipeline
  python pipeline/mrc_pipeline.py --submit     # compile + submit to Vertex AI
"""
from typing import NamedTuple
from kfp import dsl
from kfp.dsl import Output, Input, Artifact, Metrics, Model

# =============================================================================
# CONFIG
# =============================================================================
# Pipeline RUNS on aflow-491809 (has CPU quota)
# Data READ/WRITE from accessorflow (our project's Cloud Storage)
PIPELINE_PROJECT = "aflow-491809"
DATA_PROJECT = "accessorflow"
GCP_REGION = "asia-southeast1"
GCS_BUCKET = "accessorflow-ml-artifacts"
EXPERIMENT_NAME = "mrc-training"
PIPELINE_NAME = "mrc-training-pipeline"

# Base image with PyTorch for training components
PYTORCH_IMAGE = "pytorch/pytorch:2.5.1-cuda12.4-cudnn9-runtime"
PYTHON_IMAGE = "python:3.11-slim"


# =============================================================================
# COMPONENT 1: Ingest Data
# =============================================================================
@dsl.component(base_image=PYTHON_IMAGE, packages_to_install=["google-cloud-storage"])
def ingest_data(
    gcs_bucket: str,
    dataset_path: str,
    data_dir: Output[Artifact],
) -> int:
    """Pull dataset from Cloud Storage and count samples."""
    import os
    from google.cloud import storage

    client = storage.Client()
    bucket = client.bucket(gcs_bucket)

    local_dir = data_dir.path
    os.makedirs(f"{local_dir}/readable", exist_ok=True)
    os.makedirs(f"{local_dir}/unreadable", exist_ok=True)

    count = 0
    for label in ["readable", "unreadable"]:
        prefix = f"{dataset_path}/{label}/"
        blobs = bucket.list_blobs(prefix=prefix)
        for blob in blobs:
            if blob.name.endswith((".png", ".jpg", ".jpeg")):
                filename = os.path.basename(blob.name)
                local_path = f"{local_dir}/{label}/{filename}"
                blob.download_to_filename(local_path)
                count += 1

    print(f"Downloaded {count} images to {local_dir}")
    return count


# =============================================================================
# COMPONENT 2: Train Model
# =============================================================================
@dsl.component(
    base_image=PYTORCH_IMAGE,
    packages_to_install=["torchvision", "scikit-learn", "Pillow", "numpy"],
)
def train_model(
    data_dir: Input[Artifact],
    epochs: int,
    learning_rate: float,
    batch_size: int,
    unfrozen_layers: int,
    trained_model: Output[Model],
    metrics: Output[Metrics],
) -> NamedTuple("TrainOutputs", [("accuracy", float), ("precision", float), ("recall", float), ("f1", float)]):
    """Fine-tune EfficientNet-B0 on the dataset."""
    import torch
    import torch.nn as nn
    import torch.optim as optim
    from torch.utils.data import DataLoader, random_split
    from torchvision import datasets, transforms, models
    import numpy as np
    from sklearn.metrics import accuracy_score, precision_score, recall_score, f1_score

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"Device: {device}")

    # Transforms
    input_size = 224
    mean = [0.485, 0.456, 0.406]
    std = [0.229, 0.224, 0.225]

    train_transform = transforms.Compose([
        transforms.Resize((input_size, input_size)),
        transforms.RandomHorizontalFlip(p=0.3),
        transforms.RandomRotation(5),
        transforms.ColorJitter(brightness=0.2, contrast=0.2),
        transforms.ToTensor(),
        transforms.Normalize(mean=mean, std=std),
    ])
    eval_transform = transforms.Compose([
        transforms.Resize((input_size, input_size)),
        transforms.ToTensor(),
        transforms.Normalize(mean=mean, std=std),
    ])

    # Load dataset
    full_dataset = datasets.ImageFolder(root=data_dir.path, transform=train_transform)
    print(f"Classes: {full_dataset.classes}")
    print(f"Total samples: {len(full_dataset)}")

    # Split
    total = len(full_dataset)
    train_size = int(total * 0.7)
    val_size = int(total * 0.15)
    test_size = total - train_size - val_size

    generator = torch.Generator().manual_seed(42)
    train_set, val_set, test_set = random_split(full_dataset, [train_size, val_size, test_size], generator=generator)
    val_set.dataset = datasets.ImageFolder(root=data_dir.path, transform=eval_transform)
    test_set.dataset = datasets.ImageFolder(root=data_dir.path, transform=eval_transform)

    train_loader = DataLoader(train_set, batch_size=batch_size, shuffle=True, num_workers=2)
    val_loader = DataLoader(val_set, batch_size=batch_size, shuffle=False, num_workers=2)
    test_loader = DataLoader(test_set, batch_size=batch_size, shuffle=False, num_workers=2)

    # Create model
    model = models.efficientnet_b0(weights=models.EfficientNet_B0_Weights.IMAGENET1K_V1)
    for param in model.parameters():
        param.requires_grad = False
    all_params = list(model.named_parameters())
    for name, param in all_params[-unfrozen_layers:]:
        param.requires_grad = True
    in_features = model.classifier[1].in_features
    model.classifier = nn.Sequential(nn.Dropout(p=0.3), nn.Linear(in_features, 2))
    model = model.to(device)

    # Train
    criterion = nn.CrossEntropyLoss()
    optimizer = optim.Adam(filter(lambda p: p.requires_grad, model.parameters()), lr=learning_rate, weight_decay=1e-4)
    scheduler = optim.lr_scheduler.ReduceLROnPlateau(optimizer, mode="min", factor=0.5, patience=3)

    best_val_acc = 0.0
    for epoch in range(epochs):
        model.train()
        for inputs, labels in train_loader:
            inputs, labels = inputs.to(device), labels.to(device)
            optimizer.zero_grad()
            outputs = model(inputs)
            loss = criterion(outputs, labels)
            loss.backward()
            optimizer.step()

        # Validate
        model.eval()
        val_correct, val_total = 0, 0
        val_loss_sum = 0.0
        with torch.no_grad():
            for inputs, labels in val_loader:
                inputs, labels = inputs.to(device), labels.to(device)
                outputs = model(inputs)
                val_loss_sum += criterion(outputs, labels).item() * inputs.size(0)
                _, predicted = torch.max(outputs, 1)
                val_total += labels.size(0)
                val_correct += (predicted == labels).sum().item()

        val_acc = val_correct / val_total
        val_loss = val_loss_sum / val_total
        scheduler.step(val_loss)

        if val_acc > best_val_acc:
            best_val_acc = val_acc
            torch.save(model.state_dict(), f"{trained_model.path}.pth")

        print(f"Epoch {epoch+1}/{epochs}  Val Acc: {val_acc:.4f}  Val Loss: {val_loss:.4f}")

    # Test
    model.load_state_dict(torch.load(f"{trained_model.path}.pth", weights_only=True))
    model.eval()
    all_preds, all_labels = [], []
    with torch.no_grad():
        for inputs, labels in test_loader:
            inputs, labels = inputs.to(device), labels.to(device)
            outputs = model(inputs)
            _, predicted = torch.max(outputs, 1)
            all_preds.extend(predicted.cpu().numpy())
            all_labels.extend(labels.cpu().numpy())

    all_preds = np.array(all_preds)
    all_labels = np.array(all_labels)

    accuracy = accuracy_score(all_labels, all_preds)
    precision = precision_score(all_labels, all_preds, average="binary", pos_label=1)
    recall = recall_score(all_labels, all_preds, average="binary", pos_label=1)
    f1 = f1_score(all_labels, all_preds, average="binary", pos_label=1)

    print(f"Test Accuracy: {accuracy:.4f}")
    print(f"Test Precision: {precision:.4f}")
    print(f"Test Recall: {recall:.4f}")
    print(f"Test F1: {f1:.4f}")

    # Log metrics
    metrics.log_metric("test_accuracy", accuracy)
    metrics.log_metric("test_precision", precision)
    metrics.log_metric("test_recall", recall)
    metrics.log_metric("test_f1", f1)
    metrics.log_metric("best_val_accuracy", best_val_acc)

    from collections import namedtuple
    TrainOutputs = namedtuple("TrainOutputs", ["accuracy", "precision", "recall", "f1"])
    return TrainOutputs(accuracy=float(accuracy), precision=float(precision),
                        recall=float(recall), f1=float(f1))


# =============================================================================
# COMPONENT 3: Evaluate & Compare
# =============================================================================
@dsl.component(
    base_image=PYTHON_IMAGE,
    packages_to_install=["google-cloud-aiplatform", "google-cloud-storage"],
)
def evaluate_and_compare(
    gcs_bucket: str,
    gcp_project: str,
    gcp_region: str,
    experiment_name: str,
    new_accuracy: float,
    new_precision: float,
    new_recall: float,
    new_f1: float,
) -> bool:
    """Compare new model against current production. Return True if new is better."""
    from google.cloud import aiplatform

    aiplatform.init(project=gcp_project, location=gcp_region)

    print(f"New model metrics:")
    print(f"  accuracy:  {new_accuracy:.4f}")
    print(f"  precision: {new_precision:.4f}")
    print(f"  recall:    {new_recall:.4f}")
    print(f"  f1:        {new_f1:.4f}")

    # Minimum thresholds — must pass these first
    thresholds = {"accuracy": 0.90, "precision": 0.90, "recall": 0.85, "f1": 0.87}
    for metric_name, threshold in thresholds.items():
        value = {"accuracy": new_accuracy, "precision": new_precision,
                 "recall": new_recall, "f1": new_f1}[metric_name]
        if value < threshold:
            print(f"FAIL: {metric_name}={value:.4f} below threshold {threshold}")
            return False

    print("All minimum thresholds passed.")

    # Compare against previous production runs
    try:
        experiment = aiplatform.Experiment(experiment_name)
        runs_df = experiment.get_data_frame()

        if runs_df is not None and len(runs_df) > 1:
            # Get the best previous f1 score
            if "metric.test_f1" in runs_df.columns:
                previous_best_f1 = runs_df["metric.test_f1"].max()
                print(f"Previous best F1: {previous_best_f1:.4f}")
                print(f"New model F1:     {new_f1:.4f}")

                if new_f1 < previous_best_f1:
                    print(f"REJECT: New model F1 ({new_f1:.4f}) is worse than previous best ({previous_best_f1:.4f})")
                    return False
                else:
                    print(f"ACCEPT: New model F1 ({new_f1:.4f}) >= previous best ({previous_best_f1:.4f})")
            else:
                print("No previous F1 metrics found. Accepting new model as baseline.")
        else:
            print("No previous runs found. Accepting new model as baseline.")

    except Exception as e:
        print(f"WARNING: Could not fetch previous runs: {e}")
        print("Accepting new model (no comparison available).")

    return True


# =============================================================================
# COMPONENT 4: Upload Model (only if better)
# =============================================================================
@dsl.component(
    base_image=PYTHON_IMAGE,
    packages_to_install=["google-cloud-storage", "requests"],
)
def upload_model(
    trained_model: Input[Model],
    gcs_bucket: str,
    run_name: str,
    is_better: bool,
    github_repo: str,
    github_token: str,
):
    """Upload model to Cloud Storage and trigger CI/CD if better than production."""
    if not is_better:
        print("Model NOT uploaded — did not pass comparison check.")
        print("CI/CD NOT triggered.")
        return

    from google.cloud import storage
    import os
    import requests

    client = storage.Client()
    bucket = client.bucket(gcs_bucket)

    model_path = f"{trained_model.path}.pth"
    if not os.path.exists(model_path):
        print(f"ERROR: Model file not found at {model_path}")
        return

    # Upload versioned
    versioned_path = f"models/{run_name}/model_best.pth"
    bucket.blob(versioned_path).upload_from_filename(model_path)
    print(f"Uploaded: gs://{gcs_bucket}/{versioned_path}")

    # Upload as latest (CI/CD pulls from here)
    latest_path = "models/latest/model_best.pth"
    bucket.blob(latest_path).upload_from_filename(model_path)
    print(f"Uploaded: gs://{gcs_bucket}/{latest_path}")

    print("Model promoted to latest.")

    # Auto-trigger CI/CD via GitHub Actions workflow_dispatch API
    if github_token and github_repo:
        print(f"Triggering CD pipeline on {github_repo}...")
        url = f"https://api.github.com/repos/{github_repo}/actions/workflows/cd.yml/dispatches"
        headers = {
            "Authorization": f"token {github_token}",
            "Accept": "application/vnd.github.v3+json",
        }
        payload = {
            "ref": "test",
            "inputs": {
                "deploy_target": "staging",
            },
        }
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=30)
            if resp.status_code == 204:
                print("CI/CD triggered successfully. Deploying to staging.")
            else:
                print(f"WARNING: CI/CD trigger failed: {resp.status_code} {resp.text}")
        except Exception as e:
            print(f"WARNING: Could not trigger CI/CD: {e}")
    else:
        print("No GitHub token provided. Trigger CI/CD manually.")


# =============================================================================
# PIPELINE DEFINITION
# =============================================================================
@dsl.pipeline(
    name=PIPELINE_NAME,
    description="MRC training pipeline — train, evaluate, compare, promote",
)
def mrc_training_pipeline(
    gcs_bucket: str = GCS_BUCKET,
    dataset_path: str = "datasets/v1",
    gcp_project: str = DATA_PROJECT,
    gcp_region: str = GCP_REGION,
    experiment_name: str = EXPERIMENT_NAME,
    epochs: int = 20,
    learning_rate: float = 0.001,
    batch_size: int = 32,
    unfrozen_layers: int = 20,
    run_name: str = "kfp-run",
    github_repo: str = "assessorflow/material_readiness_checker",
    github_token: str = "",
):
    # Step 1: Ingest data from Cloud Storage
    ingest_task = ingest_data(
        gcs_bucket=gcs_bucket,
        dataset_path=dataset_path,
    ).set_cpu_limit("4").set_memory_limit("8Gi")

    # Step 2: Train model with GPU for fast training
    train_task = train_model(
        data_dir=ingest_task.outputs["data_dir"],
        epochs=epochs,
        learning_rate=learning_rate,
        batch_size=batch_size,
        unfrozen_layers=unfrozen_layers,
    ).set_cpu_limit("8").set_memory_limit("16Gi").set_gpu_limit(1).add_node_selector_constraint(
        "cloud.google.com/gke-accelerator", "NVIDIA_TESLA_T4"
    )

    # Step 3: Compare new model vs production
    compare_task = evaluate_and_compare(
        gcs_bucket=gcs_bucket,
        gcp_project=gcp_project,
        gcp_region=gcp_region,
        experiment_name=experiment_name,
        new_accuracy=train_task.outputs["accuracy"],
        new_precision=train_task.outputs["precision"],
        new_recall=train_task.outputs["recall"],
        new_f1=train_task.outputs["f1"],
    ).set_cpu_limit("2").set_memory_limit("4Gi")

    # Step 4: Upload model + auto-trigger CI/CD if better
    upload_task = upload_model(
        trained_model=train_task.outputs["trained_model"],
        gcs_bucket=gcs_bucket,
        run_name=run_name,
        is_better=compare_task.output,
        github_repo=github_repo,
        github_token=github_token,
    )
    upload_task.set_cpu_limit("2").set_memory_limit("2Gi")


# =============================================================================
# COMPILE & SUBMIT
# =============================================================================
if __name__ == "__main__":
    import argparse
    from kfp import compiler

    parser = argparse.ArgumentParser()
    parser.add_argument("--submit", action="store_true", help="Submit pipeline to Vertex AI")
    parser.add_argument("--run-name", default=None, help="Custom run name")
    args = parser.parse_args()

    # Compile pipeline to JSON
    pipeline_file = "pipeline/mrc_pipeline.json"
    compiler.Compiler().compile(
        pipeline_func=mrc_training_pipeline,
        package_path=pipeline_file,
    )
    print(f"Pipeline compiled to {pipeline_file}")

    if args.submit:
        import time
        from google.cloud import aiplatform

        run_name = args.run_name or f"kfp-run-{int(time.time())}"

        # Pipeline runs on friend's project (has quota), reads/writes to our bucket
        aiplatform.init(project=PIPELINE_PROJECT, location=GCP_REGION)

        job = aiplatform.PipelineJob(
            display_name=f"mrc-training-{run_name}",
            template_path=pipeline_file,
            pipeline_root=f"gs://{GCS_BUCKET}/pipelines",
            parameter_values={
                "run_name": run_name,
                "gcp_project": DATA_PROJECT,  # experiments/comparison uses our project
            },
            enable_caching=False,
        )

        try:
            job.submit(experiment=EXPERIMENT_NAME)
        except RuntimeError:
            # If experiment association fails (permission issue), submit without it
            print("WARNING: Could not associate with experiment. Submitting without.")
            job.submit()

        print(f"Pipeline submitted: {run_name}")
        print(f"View at: https://console.cloud.google.com/vertex-ai/pipelines?project={PIPELINE_PROJECT}")
