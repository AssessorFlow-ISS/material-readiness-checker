"""
MRC Drift Detection — checks if production predictions are drifting from training distribution.

Usage:
  # Local dev — hit FastAPI /metrics endpoint directly
  python monitoring/drift_detection.py --endpoint http://localhost:8080

  # Production — query Cloud Logging for prediction data
  python monitoring/drift_detection.py --cloud-logging --project aflow-491809

Checks:
  1. Readable ratio drift — is the readable/unreadable ratio shifting?
  2. Confidence drift — are predictions becoming less confident?
  3. Low confidence rate — too many uncertain predictions?
  4. Error rate — too many failed predictions?

Exit codes:
  0 = no drift detected (or insufficient data)
  1 = drift detected (used by monitoring.yml to trigger retrain)
"""
import argparse
import json
import sys


# =============================================================================
# EXPECTED BASELINES (from training)
# =============================================================================
BASELINES = {
    # From training results — what the model looked like at deploy time
    "expected_readable_ratio": 0.50,         # training was 50/50 balanced
    "expected_avg_confidence": 0.90,         # model was highly confident during test
    "max_low_confidence_rate": 0.05,         # at most 5% of predictions should be uncertain
    # Drift thresholds
    "readable_ratio_drift_threshold": 0.15,  # alert if ratio shifts by more than 15%
    "confidence_drift_threshold": 0.10,      # alert if avg confidence drops by more than 0.10
}

# Minimum predictions required before drift analysis is meaningful
MIN_PREDICTIONS_FOR_DRIFT = 10


def check_drift(metrics: dict) -> list:
    """Check metrics for drift. Returns list of alerts."""
    alerts = []

    # Check 1: Readable ratio drift
    readable_ratio = metrics.get("readable_ratio", 0)
    expected = BASELINES["expected_readable_ratio"]
    drift = abs(readable_ratio - expected)
    if drift > BASELINES["readable_ratio_drift_threshold"]:
        alerts.append({
            "type": "READABLE_RATIO_DRIFT",
            "severity": "WARNING",
            "message": (
                f"Readable ratio shifted: {readable_ratio:.2%} "
                f"(expected ~{expected:.2%}, drift={drift:.2%})"
            ),
            "value": readable_ratio,
            "expected": expected,
            "drift": drift,
        })

    # Check 2: Confidence drift
    avg_confidence = metrics.get("avg_confidence", 0)
    expected_conf = BASELINES["expected_avg_confidence"]
    conf_drop = expected_conf - avg_confidence
    if conf_drop > BASELINES["confidence_drift_threshold"]:
        alerts.append({
            "type": "CONFIDENCE_DRIFT",
            "severity": "WARNING",
            "message": (
                f"Avg confidence dropped: {avg_confidence:.4f} "
                f"(expected ~{expected_conf:.4f}, drop={conf_drop:.4f})"
            ),
            "value": avg_confidence,
            "expected": expected_conf,
            "drop": conf_drop,
        })

    # Check 3: Low confidence rate
    low_conf_rate = metrics.get("low_confidence_rate", 0)
    max_rate = BASELINES["max_low_confidence_rate"]
    if low_conf_rate > max_rate:
        alerts.append({
            "type": "HIGH_UNCERTAINTY",
            "severity": "CRITICAL",
            "message": (
                f"Too many uncertain predictions: {low_conf_rate:.2%} "
                f"(max allowed: {max_rate:.2%})"
            ),
            "value": low_conf_rate,
            "threshold": max_rate,
        })

    # Check 4: Error rate (if available)
    total_errors = metrics.get("total_errors", 0)
    total_requests = metrics.get("total_requests", 0)
    if total_requests > 0:
        error_rate = total_errors / total_requests
        if error_rate > 0.05:
            alerts.append({
                "type": "HIGH_ERROR_RATE",
                "severity": "CRITICAL",
                "message": f"Error rate: {error_rate:.2%} (threshold: 5%)",
                "value": error_rate,
            })

    return alerts


# =============================================================================
# METRICS SOURCE 1: Direct endpoint (local dev / testing)
# =============================================================================
def fetch_metrics_from_endpoint(endpoint: str) -> dict:
    """Fetch metrics from the FastAPI /metrics endpoint directly."""
    import requests

    print(f"Fetching metrics from {endpoint}/metrics ...")
    response = requests.get(f"{endpoint}/metrics", timeout=10)
    response.raise_for_status()
    return response.json()


# =============================================================================
# METRICS SOURCE 2: Cloud Logging (production)
# =============================================================================
def fetch_metrics_from_cloud_logging(project: str, hours: int = 24) -> dict:
    """
    Query Cloud Logging for recent prediction logs and aggregate into metrics.

    serve.py logs structured JSON for every prediction:
      {
        "type": "prediction",
        "overall_readiness": true/false,
        "overall_confidence": 0.87,
        "total_pages": 10,
        "readable_pages": 8,
        "unreadable_pages": 2,
        "inference_time_ms": 357.85
      }
    """
    from google.cloud import logging as cloud_logging

    print(f"Querying Cloud Logging (project: {project}, last {hours}h)...")

    client = cloud_logging.Client(project=project)

    log_filter = (
        'jsonPayload.type="prediction"\n'
        f'timestamp>="{_hours_ago(hours)}"'
    )

    entries = list(client.list_entries(
        filter_=log_filter,
        order_by=cloud_logging.DESCENDING,
        max_results=5000,
    ))

    print(f"  Found {len(entries)} prediction log entries")

    if not entries:
        return _empty_metrics()

    # Aggregate metrics from log entries
    total_requests = 0
    total_pages = 0
    total_readable = 0
    total_unreadable = 0
    total_errors = 0
    confidence_sum = 0.0
    low_confidence_count = 0
    latency_sum = 0.0

    for entry in entries:
        payload = entry.payload
        if not isinstance(payload, dict):
            continue

        total_requests += 1
        pages = payload.get("total_pages", 0)
        readable = payload.get("readable_pages", 0)
        unreadable = payload.get("unreadable_pages", 0)

        total_pages += pages
        total_readable += readable
        total_unreadable += unreadable
        latency_sum += payload.get("inference_time_ms", 0)

        # Per-page confidence from overall_confidence (avg across pages)
        overall_conf = payload.get("overall_confidence", 0)
        confidence_sum += overall_conf * pages if pages > 0 else 0

        # Estimate low confidence pages from overall confidence
        if overall_conf < 0.5 and pages > 0:
            low_confidence_count += pages

    return {
        "total_requests": total_requests,
        "total_pages_processed": total_pages,
        "total_readable_pages": total_readable,
        "total_unreadable_pages": total_unreadable,
        "total_errors": total_errors,
        "avg_latency_ms": (
            round(latency_sum / total_requests, 2) if total_requests > 0 else 0
        ),
        "avg_confidence": (
            round(confidence_sum / total_pages, 4) if total_pages > 0 else 0
        ),
        "readable_ratio": (
            round(total_readable / total_pages, 4) if total_pages > 0 else 0
        ),
        "low_confidence_count": low_confidence_count,
        "low_confidence_rate": (
            round(low_confidence_count / total_pages, 4) if total_pages > 0 else 0
        ),
    }


def _hours_ago(hours: int) -> str:
    """Return ISO timestamp for N hours ago."""
    from datetime import datetime, timedelta, timezone
    dt = datetime.now(timezone.utc) - timedelta(hours=hours)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _empty_metrics() -> dict:
    """Return zeroed metrics when no data is available."""
    return {
        "total_requests": 0,
        "total_pages_processed": 0,
        "total_readable_pages": 0,
        "total_unreadable_pages": 0,
        "total_errors": 0,
        "avg_latency_ms": 0,
        "avg_confidence": 0,
        "readable_ratio": 0,
        "low_confidence_count": 0,
        "low_confidence_rate": 0,
    }


def print_metrics(metrics: dict):
    """Print metrics summary."""
    print(f"\nCurrent Metrics:")
    print(f"  Total requests:         {metrics['total_requests']}")
    print(f"  Total pages processed:  {metrics['total_pages_processed']}")
    print(f"  Readable pages:         {metrics['total_readable_pages']}")
    print(f"  Unreadable pages:       {metrics['total_unreadable_pages']}")
    print(f"  Avg latency:            {metrics['avg_latency_ms']} ms")
    print(f"  Avg confidence:         {metrics['avg_confidence']}")
    print(f"  Readable ratio:         {metrics['readable_ratio']}")
    print(f"  Low confidence rate:    {metrics['low_confidence_rate']}")


def print_alerts(alerts: list):
    """Print drift analysis results."""
    print(f"\nDrift Analysis:")
    if not alerts:
        print("  No drift detected. Model is performing within expected parameters.")
    else:
        for alert in alerts:
            print(f"  [{alert['severity']}] {alert['type']}: {alert['message']}")
        print(f"\n  {len(alerts)} alert(s) detected.")


def main():
    parser = argparse.ArgumentParser(description="MRC Drift Detection")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--endpoint",
                       help="MRC serving endpoint URL (local/direct)")
    group.add_argument("--cloud-logging", action="store_true",
                       help="Query Cloud Logging for prediction data (production)")
    parser.add_argument("--project", default="aflow-491809",
                        help="GCP project ID (for --cloud-logging)")
    parser.add_argument("--hours", type=int, default=24,
                        help="Hours of log history to analyze (default: 24)")
    args = parser.parse_args()

    # Fetch metrics from the appropriate source
    try:
        if args.cloud_logging:
            metrics = fetch_metrics_from_cloud_logging(args.project, args.hours)
        else:
            metrics = fetch_metrics_from_endpoint(args.endpoint)
    except Exception as e:
        print(f"ERROR: Could not fetch metrics: {e}")
        sys.exit(0)  # don't fail the workflow on fetch errors

    print_metrics(metrics)

    # Need minimum data for meaningful drift analysis
    if metrics["total_requests"] < MIN_PREDICTIONS_FOR_DRIFT:
        print(
            f"\nInsufficient data for drift analysis "
            f"({metrics['total_requests']} requests, "
            f"need >= {MIN_PREDICTIONS_FOR_DRIFT})"
        )
        print("Skipping drift checks.")
        sys.exit(0)

    # Run drift checks
    alerts = check_drift(metrics)
    print_alerts(alerts)

    # Exit code 1 if drift detected (used by monitoring.yml)
    if alerts:
        print("\nDrift detected — exit code 1")
        sys.exit(1)
    else:
        sys.exit(0)


if __name__ == "__main__":
    main()
