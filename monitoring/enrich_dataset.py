"""
Enrich Training Dataset — adds human-labeled edge cases to the training dataset.

This is the "active learning" step:
  1. Production identifies low-confidence predictions (edge cases)
  2. Human reviews and labels them via /review/label API
  3. This script copies labeled images into the training dataset
  4. Re-run training to improve the model on its weak spots

Usage:
  python monitoring/enrich_dataset.py                          # local review queue
  python monitoring/enrich_dataset.py --review-dir /path/to/queue  # custom path

After running:
  - New images added to dataset/generated/readable/ or dataset/generated/unreadable/
  - Upload enriched dataset to Cloud Storage
  - Retrain with: python training/train.py --experiment
"""
import argparse
import json
import os
import shutil
from pathlib import Path


def enrich_dataset(review_dir: str, dataset_dir: str):
    """Copy labeled edge cases into the training dataset."""
    labeled_dir = os.path.join(review_dir, "labeled")
    if not os.path.exists(labeled_dir):
        print("No labeled edge cases found.")
        return

    added = {"readable": 0, "unreadable": 0}

    for label in ["readable", "unreadable"]:
        source = os.path.join(labeled_dir, label)
        target = os.path.join(dataset_dir, label)

        if not os.path.exists(source):
            continue

        os.makedirs(target, exist_ok=True)

        for f in os.listdir(source):
            if f.endswith(".png"):
                src_path = os.path.join(source, f)
                dst_name = f"active_learning_{f}"
                dst_path = os.path.join(target, dst_name)

                if not os.path.exists(dst_path):
                    shutil.copy2(src_path, dst_path)
                    added[label] += 1
                    print(f"  Added: {dst_name} → {label}/")

    print(f"\nEnrichment complete:")
    print(f"  Readable added:   {added['readable']}")
    print(f"  Unreadable added: {added['unreadable']}")
    print(f"  Total new:        {added['readable'] + added['unreadable']}")

    if added["readable"] + added["unreadable"] > 0:
        print(f"\nNext steps:")
        print(f"  1. Retrain:  python training/train.py --experiment")
        print(f"  2. If metrics pass, model auto-uploads to Cloud Storage")
        print(f"  3. CI/CD builds new Docker image with updated model")
    else:
        print("\nNo new images to add.")


def main():
    parser = argparse.ArgumentParser(description="Enrich training dataset with labeled edge cases")
    parser.add_argument("--review-dir", default="/tmp/mrc_review_queue",
                        help="Path to review queue directory")
    args = parser.parse_args()

    base = Path(__file__).parent.parent
    dataset_dir = str(base / "dataset" / "generated")

    print("=" * 60)
    print("ENRICH TRAINING DATASET (Active Learning)")
    print("=" * 60)
    print(f"Review queue: {args.review_dir}")
    print(f"Dataset dir:  {dataset_dir}")
    print()

    enrich_dataset(args.review_dir, dataset_dir)


if __name__ == "__main__":
    main()
