"""
MRC Canary Promotion — auto-promote or rollback canary deployments.

Checks the production Vertex AI endpoint for a canary traffic split.
If a canary exists, queries Cloud Logging for prediction health and
either promotes (undeploy old) or rolls back (undeploy canary).

Usage:
  python monitoring/canary_promotion.py \
    --project aflow-491809 \
    --region asia-southeast1 \
    --endpoint mrc-endpoint-production

Exit codes:
  0 = success (promoted, rolled back, or no canary to process)
  1 = error
"""
import argparse
import json
import sys
from datetime import datetime, timezone


# Minimum predictions on the canary before we make a decision
MIN_PREDICTIONS = 10

# Minimum hours the canary must be deployed before evaluation
MIN_CANARY_AGE_HOURS = 6

# Import drift checking logic from drift_detection
from drift_detection import (
    check_drift,
    fetch_metrics_from_cloud_logging,
    print_metrics,
    print_alerts,
)


def get_deployed_models(project: str, region: str, endpoint: str) -> list:
    """
    Get deployed models on a Vertex AI endpoint with their traffic splits.
    Returns list of dicts: [{id, display_name, traffic_split, create_time}, ...]
    """
    from google.cloud import aiplatform

    aiplatform.init(project=project, location=region)

    ep = aiplatform.Endpoint(endpoint)
    deployed = ep.gca_resource.deployed_models
    traffic = ep.gca_resource.traffic_split

    models = []
    for dm in deployed:
        models.append({
            "id": dm.id,
            "display_name": dm.display_name,
            "model": dm.model,
            "traffic_percentage": traffic.get(dm.id, 0),
            "create_time": dm.create_time,
        })

    # Sort by traffic: highest first (old model), lowest last (canary)
    models.sort(key=lambda m: m["traffic_percentage"], reverse=True)
    return models


def detect_canary(models: list) -> dict:
    """
    Detect if there's a canary deployment.
    Returns {canary: model_dict, old: model_dict} or None if no canary.
    """
    if len(models) < 2:
        return None

    # Canary = the model with lower traffic percentage
    old_model = models[0]    # higher traffic (e.g. 90%)
    canary_model = models[1]  # lower traffic (e.g. 10%)

    # Sanity check: canary should have less traffic
    if canary_model["traffic_percentage"] >= old_model["traffic_percentage"]:
        return None

    return {
        "canary": canary_model,
        "old": old_model,
    }


def get_canary_age_hours(canary: dict) -> float:
    """Get how many hours the canary has been deployed."""
    create_time = canary.get("create_time")
    if create_time is None:
        return 0

    if hasattr(create_time, "timestamp"):
        created = datetime.fromtimestamp(create_time.timestamp(), tz=timezone.utc)
    else:
        created = create_time

    now = datetime.now(timezone.utc)
    delta = now - created
    return delta.total_seconds() / 3600


def undeploy_model(project: str, region: str, endpoint: str,
                   deployed_model_id: str):
    """Undeploy a model from a Vertex AI endpoint."""
    from google.cloud import aiplatform

    aiplatform.init(project=project, location=region)

    ep = aiplatform.Endpoint(endpoint)
    ep.undeploy(deployed_model_id=deployed_model_id)


def promote_canary(project: str, region: str, endpoint: str,
                   canary: dict, old: dict):
    """Promote canary to 100% by undeploying the old model."""
    print(f"\nPROMOTING canary to 100% traffic")
    print(f"  Canary: {canary['display_name']} ({canary['id']})")
    print(f"  Removing: {old['display_name']} ({old['id']})")

    undeploy_model(project, region, endpoint, old["id"])
    print("  Old model undeployed. Canary now serves 100% traffic.")


def rollback_canary(project: str, region: str, endpoint: str,
                    canary: dict, old: dict):
    """Rollback by undeploying the canary, old model gets 100%."""
    print(f"\nROLLING BACK canary")
    print(f"  Removing canary: {canary['display_name']} ({canary['id']})")
    print(f"  Keeping: {old['display_name']} ({old['id']})")

    undeploy_model(project, region, endpoint, canary["id"])
    print("  Canary undeployed. Old model restored to 100% traffic.")


def main():
    parser = argparse.ArgumentParser(description="MRC Canary Promotion")
    parser.add_argument("--project", default="aflow-491809",
                        help="GCP project ID")
    parser.add_argument("--region", default="asia-southeast1",
                        help="GCP region")
    parser.add_argument("--endpoint", default="mrc-endpoint-production",
                        help="Vertex AI endpoint name")
    parser.add_argument("--hours", type=int, default=24,
                        help="Hours of log history to analyze")
    parser.add_argument("--dry-run", action="store_true",
                        help="Check only, don't promote or rollback")
    args = parser.parse_args()

    print("=" * 60)
    print("MRC CANARY PROMOTION CHECK")
    print("=" * 60)
    print(f"  Project:  {args.project}")
    print(f"  Region:   {args.region}")
    print(f"  Endpoint: {args.endpoint}")
    print()

    # Step 1: Get deployed models
    print("Step 1: Checking deployed models...")
    try:
        models = get_deployed_models(args.project, args.region, args.endpoint)
    except Exception as e:
        print(f"ERROR: Could not describe endpoint: {e}")
        sys.exit(1)

    if not models:
        print("  No models deployed. Nothing to do.")
        sys.exit(0)

    for m in models:
        print(f"  - {m['display_name']} (ID: {m['id']}, "
              f"traffic: {m['traffic_percentage']}%)")

    # Step 2: Detect canary
    print("\nStep 2: Detecting canary split...")
    canary_info = detect_canary(models)

    if canary_info is None:
        print("  No canary detected (single model or equal split). Nothing to do.")
        sys.exit(0)

    canary = canary_info["canary"]
    old = canary_info["old"]
    print(f"  Canary: {canary['display_name']} "
          f"({canary['traffic_percentage']}% traffic)")
    print(f"  Old:    {old['display_name']} "
          f"({old['traffic_percentage']}% traffic)")

    # Step 3: Check canary age
    print("\nStep 3: Checking canary age...")
    age_hours = get_canary_age_hours(canary)
    print(f"  Canary deployed {age_hours:.1f} hours ago "
          f"(minimum: {MIN_CANARY_AGE_HOURS}h)")

    if age_hours < MIN_CANARY_AGE_HOURS:
        print("  Too early to evaluate. Skipping — will check again next run.")
        sys.exit(0)

    # Step 4: Check prediction health via Cloud Logging
    print("\nStep 4: Checking prediction health via Cloud Logging...")
    try:
        metrics = fetch_metrics_from_cloud_logging(args.project, args.hours)
    except Exception as e:
        print(f"ERROR: Could not fetch metrics: {e}")
        print("Skipping canary evaluation — will retry next run.")
        sys.exit(0)

    print_metrics(metrics)

    # Check if enough predictions to make a decision
    if metrics["total_requests"] < MIN_PREDICTIONS:
        print(f"\n  Not enough predictions ({metrics['total_requests']} "
              f"< {MIN_PREDICTIONS}). Skipping — will check again next run.")
        sys.exit(0)

    # Step 5: Run drift checks
    print("\nStep 5: Running drift checks...")
    alerts = check_drift(metrics)
    print_alerts(alerts)

    # Step 6: Promote or rollback
    print("\nStep 6: Decision...")
    if args.dry_run:
        if alerts:
            print("  DRY RUN: Would ROLLBACK canary (drift detected)")
        else:
            print("  DRY RUN: Would PROMOTE canary (healthy)")
        sys.exit(0)

    if alerts:
        print("  Drift detected — rolling back canary.")
        try:
            rollback_canary(args.project, args.region, args.endpoint,
                            canary, old)
            print("\n  Rollback complete.")
        except Exception as e:
            print(f"ERROR: Rollback failed: {e}")
            sys.exit(1)
    else:
        print("  No drift — promoting canary to 100%.")
        try:
            promote_canary(args.project, args.region, args.endpoint,
                           canary, old)
            print("\n  Promotion complete.")
        except Exception as e:
            print(f"ERROR: Promotion failed: {e}")
            sys.exit(1)

    print("\nDone.")


if __name__ == "__main__":
    main()
