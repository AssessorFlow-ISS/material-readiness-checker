"""
MRC Training Script — Fine-tune EfficientNet-B0 for document readability classification.

Usage:
  python train.py                    # local only (no Vertex AI logging)
  python train.py --experiment       # local + log to Vertex AI Experiments

Input:
  dataset/generated/readable/    → label 1 (readable)
  dataset/generated/unreadable/  → label 0 (unreadable)

Output:
  training/outputs/
    model_best.pth               → best model weights
    training_curves.png          → loss/accuracy plots
    confusion_matrix.png         → confusion matrix on test set
    classification_report.txt    → precision, recall, F1
    training_config.json         → hyperparameters used (reproducibility)
"""
import argparse
import json
import time
from pathlib import Path

import torch
import torch.nn as nn
import torch.optim as optim
from torch.utils.data import DataLoader, random_split
from torchvision import datasets, transforms, models
import matplotlib  # noqa: E402
matplotlib.use("Agg")  # non-interactive backend
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from sklearn.metrics import (  # noqa: E402
    classification_report,
    confusion_matrix,
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
)


# =============================================================================
# VERTEX AI EXPERIMENTS — optional, enabled with --experiment flag
# =============================================================================
GCP_PROJECT = "aflow-491809"
GCP_LOCATION = "asia-southeast1"
EXPERIMENT_NAME = "mrc-training"


def init_vertex_experiment(run_name: str) -> bool:
    """Initialize Vertex AI Experiment tracking. Returns True if successful."""
    try:
        from google.cloud import aiplatform
        aiplatform.init(
            project=GCP_PROJECT,
            location=GCP_LOCATION,
            experiment=EXPERIMENT_NAME,
        )
        aiplatform.start_run(run_name)
        print(f"Vertex AI Experiment: {EXPERIMENT_NAME}")
        print(f"Run: {run_name}")
        return True
    except Exception as e:
        print(f"WARNING: Could not initialize Vertex AI Experiments: {e}")
        print("Continuing without experiment tracking...")
        return False


def log_vertex_params(params: dict, enabled: bool):
    """Log parameters to Vertex AI Experiments."""
    if not enabled:
        return
    try:
        from google.cloud import aiplatform
        # Vertex AI only accepts string, int, float values
        clean_params = {}
        for k, v in params.items():
            if isinstance(v, (str, int, float, bool)):
                clean_params[k] = v
            elif isinstance(v, list):
                clean_params[k] = str(v)
            else:
                clean_params[k] = str(v)
        aiplatform.log_params(clean_params)
    except Exception as e:
        print(f"WARNING: Failed to log params: {e}")


def log_vertex_metrics(metrics: dict, enabled: bool):
    """Log metrics to Vertex AI Experiments."""
    if not enabled:
        return
    try:
        from google.cloud import aiplatform
        aiplatform.log_metrics(metrics)
    except Exception as e:
        print(f"WARNING: Failed to log metrics: {e}")


def log_vertex_time_series(metrics: dict, step: int, enabled: bool):
    """Log time series metrics (per-epoch) to Vertex AI Experiments."""
    if not enabled:
        return
    try:
        from google.cloud import aiplatform
        aiplatform.log_time_series_metrics(metrics, step=step)
    except Exception as e:
        print(f"WARNING: Failed to log time series: {e}")


def end_vertex_run(enabled: bool):
    """End the Vertex AI Experiment run."""
    if not enabled:
        return
    try:
        from google.cloud import aiplatform
        aiplatform.end_run()
    except Exception as e:
        print(f"WARNING: Failed to end run: {e}")


GCS_BUCKET = "accessorflow-ml-artifacts"


def upload_model_to_gcs(local_path: str, run_name: str):
    """Upload model to Cloud Storage (versioned + latest)."""
    try:
        from google.cloud import storage
        client = storage.Client(project="accessorflow")
        bucket = client.bucket(GCS_BUCKET)

        print()
        print("=" * 60)
        print("UPLOADING MODEL TO CLOUD STORAGE")
        print("=" * 60)

        # Upload as versioned (using run name)
        versioned_path = f"models/{run_name}/model_best.pth"
        blob_v = bucket.blob(versioned_path)
        blob_v.upload_from_filename(local_path)
        print(f"  Versioned: gs://{GCS_BUCKET}/{versioned_path}")

        # Upload as latest (CI/CD pulls from here)
        latest_path = "models/latest/model_best.pth"
        blob_l = bucket.blob(latest_path)
        blob_l.upload_from_filename(local_path)
        print(f"  Latest:    gs://{GCS_BUCKET}/{latest_path}")

        print("Model uploaded successfully.")

    except Exception as e:
        print(f"WARNING: Failed to upload model to Cloud Storage: {e}")
        print("Upload manually: gcloud storage cp training/outputs/"
              "model_best.pth gs://accessorflow-ml-artifacts/"
              "models/latest/model_best.pth")


# =============================================================================
# CONFIG — all hyperparameters in one place for reproducibility
# =============================================================================
CONFIG = {
    "model_name": "efficientnet_b0",
    "num_classes": 2,
    "input_size": 224,
    "batch_size": 32,
    "epochs": 20,
    "learning_rate": 0.001,
    "weight_decay": 1e-4,
    "unfrozen_layers": 20,       # number of layers to unfreeze for fine-tuning
    "train_split": 0.7,
    "val_split": 0.15,
    "test_split": 0.15,
    "random_seed": 42,
    "device": "mps" if torch.backends.mps.is_available() else "cpu",
    # ImageNet normalization
    "normalize_mean": [0.485, 0.456, 0.406],
    "normalize_std": [0.229, 0.224, 0.225],
}


def get_transforms(input_size, mean, std):
    """Get train and eval transforms."""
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

    return train_transform, eval_transform


def create_datasets(data_dir, train_transform, eval_transform, config):
    """Load dataset and split into train/val/test."""
    # Load full dataset with train transform (we'll override for val/test)
    full_dataset = datasets.ImageFolder(root=data_dir, transform=train_transform)

    # Class info
    class_names = full_dataset.classes
    class_counts = {}
    for _, label in full_dataset.samples:
        class_name = class_names[label]
        class_counts[class_name] = class_counts.get(class_name, 0) + 1

    print(f"Classes: {class_names}")
    print(f"Class counts: {class_counts}")
    print(f"Total samples: {len(full_dataset)}")

    # Split
    total = len(full_dataset)
    train_size = int(total * config["train_split"])
    val_size = int(total * config["val_split"])
    test_size = total - train_size - val_size

    generator = torch.Generator().manual_seed(config["random_seed"])
    train_dataset, val_dataset, test_dataset = random_split(
        full_dataset, [train_size, val_size, test_size], generator=generator
    )

    # Override transforms for val/test (no augmentation)
    val_dataset.dataset = datasets.ImageFolder(root=data_dir, transform=eval_transform)
    test_dataset.dataset = datasets.ImageFolder(root=data_dir, transform=eval_transform)

    print(f"Train: {train_size}, Val: {val_size}, Test: {test_size}")

    return train_dataset, val_dataset, test_dataset, class_names


def create_model(config):
    """Create EfficientNet-B0 with custom classification head."""
    # Load pre-trained EfficientNet-B0
    model = models.efficientnet_b0(weights=models.EfficientNet_B0_Weights.IMAGENET1K_V1)

    # Freeze all layers first
    for param in model.parameters():
        param.requires_grad = False

    # Unfreeze the last N layers for fine-tuning
    all_params = list(model.named_parameters())
    num_to_unfreeze = min(config["unfrozen_layers"], len(all_params))
    for name, param in all_params[-num_to_unfreeze:]:
        param.requires_grad = True

    # Replace classifier head: 1280 → 2 (binary)
    in_features = model.classifier[1].in_features
    model.classifier = nn.Sequential(
        nn.Dropout(p=0.3),
        nn.Linear(in_features, config["num_classes"]),
    )

    frozen = sum(1 for p in model.parameters() if not p.requires_grad)
    trainable = sum(1 for p in model.parameters() if p.requires_grad)
    print(f"Model: {config['model_name']}")
    print(f"Frozen params: {frozen}, Trainable params: {trainable}")

    return model


def train_one_epoch(model, dataloader, criterion, optimizer, device):
    """Train for one epoch."""
    model.train()
    running_loss = 0.0
    correct = 0
    total = 0

    for inputs, labels in dataloader:
        inputs, labels = inputs.to(device), labels.to(device)

        optimizer.zero_grad()
        outputs = model(inputs)
        loss = criterion(outputs, labels)
        loss.backward()
        optimizer.step()

        running_loss += loss.item() * inputs.size(0)
        _, predicted = torch.max(outputs, 1)
        total += labels.size(0)
        correct += (predicted == labels).sum().item()

    epoch_loss = running_loss / total
    epoch_acc = correct / total
    return epoch_loss, epoch_acc


def evaluate(model, dataloader, criterion, device):
    """Evaluate on val/test set."""
    model.eval()
    running_loss = 0.0
    correct = 0
    total = 0
    all_preds = []
    all_labels = []

    with torch.no_grad():
        for inputs, labels in dataloader:
            inputs, labels = inputs.to(device), labels.to(device)

            outputs = model(inputs)
            loss = criterion(outputs, labels)

            running_loss += loss.item() * inputs.size(0)
            _, predicted = torch.max(outputs, 1)
            total += labels.size(0)
            correct += (predicted == labels).sum().item()

            all_preds.extend(predicted.cpu().numpy())
            all_labels.extend(labels.cpu().numpy())

    epoch_loss = running_loss / total
    epoch_acc = correct / total
    return epoch_loss, epoch_acc, np.array(all_preds), np.array(all_labels)


def plot_training_curves(history, output_path):
    """Plot and save training/validation loss and accuracy curves."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 5))

    # Loss
    ax1.plot(history["train_loss"], label="Train Loss", linewidth=2)
    ax1.plot(history["val_loss"], label="Val Loss", linewidth=2)
    ax1.set_xlabel("Epoch")
    ax1.set_ylabel("Loss")
    ax1.set_title("Training & Validation Loss")
    ax1.legend()
    ax1.grid(True, alpha=0.3)

    # Accuracy
    ax2.plot(history["train_acc"], label="Train Acc", linewidth=2)
    ax2.plot(history["val_acc"], label="Val Acc", linewidth=2)
    ax2.set_xlabel("Epoch")
    ax2.set_ylabel("Accuracy")
    ax2.set_title("Training & Validation Accuracy")
    ax2.legend()
    ax2.grid(True, alpha=0.3)

    plt.tight_layout()
    plt.savefig(output_path, dpi=150)
    plt.close()
    print(f"Training curves saved to {output_path}")


def plot_confusion_matrix(y_true, y_pred, class_names, output_path):
    """Plot and save confusion matrix."""
    cm = confusion_matrix(y_true, y_pred)
    fig, ax = plt.subplots(figsize=(8, 6))

    im = ax.imshow(cm, cmap="Blues")
    ax.set_xticks(range(len(class_names)))
    ax.set_yticks(range(len(class_names)))
    ax.set_xticklabels(class_names, fontsize=12)
    ax.set_yticklabels(class_names, fontsize=12)
    ax.set_xlabel("Predicted", fontsize=14)
    ax.set_ylabel("Actual", fontsize=14)
    ax.set_title("Confusion Matrix (Test Set)", fontsize=16)

    # Add text annotations
    for i in range(len(class_names)):
        for j in range(len(class_names)):
            color = "white" if cm[i, j] > cm.max() / 2 else "black"
            ax.text(j, i, str(cm[i, j]), ha="center", va="center",
                    fontsize=18, fontweight="bold", color=color)

    plt.colorbar(im)
    plt.tight_layout()
    plt.savefig(output_path, dpi=150)
    plt.close()
    print(f"Confusion matrix saved to {output_path}")


def main():
    # Parse arguments
    parser = argparse.ArgumentParser(description="MRC Training Script")
    parser.add_argument("--experiment", action="store_true",
                        help="Enable Vertex AI Experiment tracking")
    args = parser.parse_args()

    config = CONFIG.copy()
    device = torch.device(config["device"])
    print(f"Device: {device}")
    print()

    # Paths
    base = Path(__file__).parent.parent
    data_dir = base / "dataset" / "generated"
    output_dir = Path(__file__).parent / "outputs"
    output_dir.mkdir(parents=True, exist_ok=True)

    # Initialize Vertex AI Experiment tracking (if enabled)
    run_name = f"run-{int(time.time())}"
    vertex_enabled = False
    if args.experiment:
        print("=" * 60)
        print("VERTEX AI EXPERIMENT TRACKING")
        print("=" * 60)
        vertex_enabled = init_vertex_experiment(run_name)
        print()

    # Transforms
    train_transform, eval_transform = get_transforms(
        config["input_size"], config["normalize_mean"], config["normalize_std"]
    )

    # Datasets
    print("=" * 60)
    print("LOADING DATASET")
    print("=" * 60)
    train_dataset, val_dataset, test_dataset, class_names = create_datasets(
        str(data_dir), train_transform, eval_transform, config
    )
    print()

    # Log hyperparameters to Vertex AI
    log_vertex_params(config, vertex_enabled)

    # DataLoaders
    train_loader = DataLoader(train_dataset, batch_size=config["batch_size"], shuffle=True, num_workers=0)
    val_loader = DataLoader(val_dataset, batch_size=config["batch_size"], shuffle=False, num_workers=0)
    test_loader = DataLoader(test_dataset, batch_size=config["batch_size"], shuffle=False, num_workers=0)

    # Model
    print("=" * 60)
    print("CREATING MODEL")
    print("=" * 60)
    model = create_model(config)
    model = model.to(device)
    print()

    # Loss & Optimizer
    criterion = nn.CrossEntropyLoss()
    optimizer = optim.Adam(
        filter(lambda p: p.requires_grad, model.parameters()),
        lr=config["learning_rate"],
        weight_decay=config["weight_decay"],
    )

    # Learning rate scheduler — reduce on plateau
    scheduler = optim.lr_scheduler.ReduceLROnPlateau(
        optimizer, mode="min", factor=0.5, patience=3
    )

    # Training loop
    print("=" * 60)
    print("TRAINING")
    print("=" * 60)
    history = {"train_loss": [], "train_acc": [], "val_loss": [], "val_acc": []}
    best_val_acc = 0.0
    start_time = time.time()

    for epoch in range(config["epochs"]):
        # Train
        train_loss, train_acc = train_one_epoch(model, train_loader, criterion, optimizer, device)

        # Validate
        val_loss, val_acc, _, _ = evaluate(model, val_loader, criterion, device)

        # Scheduler step
        scheduler.step(val_loss)

        # Record history
        history["train_loss"].append(train_loss)
        history["train_acc"].append(train_acc)
        history["val_loss"].append(val_loss)
        history["val_acc"].append(val_acc)

        # Save best model
        if val_acc > best_val_acc:
            best_val_acc = val_acc
            torch.save(model.state_dict(), str(output_dir / "model_best.pth"))

        # Log per-epoch metrics to Vertex AI
        log_vertex_time_series({
            "train_loss": train_loss,
            "train_accuracy": train_acc,
            "val_loss": val_loss,
            "val_accuracy": val_acc,
        }, step=epoch + 1, enabled=vertex_enabled)

        print(
            f"Epoch {epoch + 1:2d}/{config['epochs']}  "
            f"Train Loss: {train_loss:.4f}  Train Acc: {train_acc:.4f}  "
            f"Val Loss: {val_loss:.4f}  Val Acc: {val_acc:.4f}"
            f"{'  *best*' if val_acc >= best_val_acc else ''}"
        )

    elapsed = time.time() - start_time
    print(f"\nTraining complete in {elapsed:.1f}s")
    print(f"Best validation accuracy: {best_val_acc:.4f}")
    print()

    # Load best model for testing
    model.load_state_dict(torch.load(str(output_dir / "model_best.pth"), weights_only=True))

    # Test evaluation
    print("=" * 60)
    print("TEST SET EVALUATION")
    print("=" * 60)
    test_loss, test_acc, test_preds, test_labels = evaluate(model, test_loader, criterion, device)

    accuracy = accuracy_score(test_labels, test_preds)
    precision = precision_score(test_labels, test_preds, average="binary", pos_label=1)
    recall = recall_score(test_labels, test_preds, average="binary", pos_label=1)
    f1 = f1_score(test_labels, test_preds, average="binary", pos_label=1)

    print(f"Test Accuracy:  {accuracy:.4f}")
    print(f"Test Precision: {precision:.4f}")
    print(f"Test Recall:    {recall:.4f}")
    print(f"Test F1:        {f1:.4f}")
    print()

    # Log final test metrics to Vertex AI
    log_vertex_metrics({
        "test_accuracy": accuracy,
        "test_precision": precision,
        "test_recall": recall,
        "test_f1": f1,
        "test_loss": test_loss,
        "best_val_accuracy": best_val_acc,
        "training_time_seconds": elapsed,
    }, vertex_enabled)

    # Classification report
    report = classification_report(test_labels, test_preds, target_names=class_names)
    print(report)

    # Save classification report
    report_path = output_dir / "classification_report.txt"
    with open(str(report_path), "w") as f:
        f.write(f"Test Accuracy:  {accuracy:.4f}\n")
        f.write(f"Test Precision: {precision:.4f}\n")
        f.write(f"Test Recall:    {recall:.4f}\n")
        f.write(f"Test F1:        {f1:.4f}\n\n")
        f.write(report)
    print(f"Classification report saved to {report_path}")

    # Plot training curves
    plot_training_curves(history, str(output_dir / "training_curves.png"))

    # Plot confusion matrix
    plot_confusion_matrix(test_labels, test_preds, class_names, str(output_dir / "confusion_matrix.png"))

    # Save config for reproducibility
    config_path = output_dir / "training_config.json"
    config["device"] = str(config["device"])  # serialize device
    with open(str(config_path), "w") as f:
        json.dump(config, f, indent=2)
    print(f"Config saved to {config_path}")

    # Summary
    print()
    print("=" * 60)
    print("DONE")
    print("=" * 60)
    print(f"Model:              {output_dir / 'model_best.pth'}")
    print(f"Training curves:    {output_dir / 'training_curves.png'}")
    print(f"Confusion matrix:   {output_dir / 'confusion_matrix.png'}")
    print(f"Report:             {output_dir / 'classification_report.txt'}")
    print(f"Config:             {output_dir / 'training_config.json'}")

    # Metric gate check
    print()
    thresholds = {"accuracy": 0.90, "precision": 0.90, "recall": 0.85, "f1": 0.87}
    all_passed = True
    for metric_name, threshold in thresholds.items():
        value = {"accuracy": accuracy, "precision": precision, "recall": recall, "f1": f1}[metric_name]
        passed = value >= threshold
        status = "PASS" if passed else "FAIL"
        print(f"  {metric_name:>10}: {value:.4f} (threshold: {threshold:.2f}) [{status}]")
        if not passed:
            all_passed = False

    print()
    if all_passed:
        print("All metric thresholds PASSED. Model is ready for deployment.")

        # Auto-upload to Cloud Storage if experiment tracking is enabled
        if vertex_enabled:
            upload_model_to_gcs(
                local_path=str(output_dir / "model_best.pth"),
                run_name=run_name,
            )
    else:
        print("Some metric thresholds FAILED. Tune hyperparameters and retrain.")
        print("Model NOT uploaded to Cloud Storage.")

    # End Vertex AI Experiment run
    end_vertex_run(vertex_enabled)


if __name__ == "__main__":
    main()
