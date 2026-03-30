"""
MRC Drift Detection — checks if production predictions are drifting from training distribution.

Usage:
  python monitoring/drift_detection.py --endpoint http://localhost:8080
  python monitoring/drift_detection.py --endpoint https://<vertex-ai-endpoint-url>

Checks:
  1. Confidence distribution drift — are predictions becoming less confident?
  2. Readability ratio drift — is the readable/unreadable ratio shifting?
  3. Low confidence rate — too many uncertain predictions?

If drift is detected, prints an alert. In production, this would trigger
a retraining pipeline via KFP.
"""
import argparse
import json
import requests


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
            "message": f"Readable ratio shifted: {readable_ratio:.2%} (expected ~{expected:.2%}, drift={drift:.2%})",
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
            "message": f"Avg confidence dropped: {avg_confidence:.4f} (expected ~{expected_conf:.4f}, drop={conf_drop:.4f})",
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
            "message": f"Too many uncertain predictions: {low_conf_rate:.2%} (max allowed: {max_rate:.2%})",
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


def main():
    parser = argparse.ArgumentParser(description="MRC Drift Detection")
    parser.add_argument("--endpoint", required=True, help="MRC serving endpoint URL")
    args = parser.parse_args()

    endpoint = args.endpoint.rstrip("/")

    # Fetch metrics
    print(f"Fetching metrics from {endpoint}/metrics ...")
    try:
        response = requests.get(f"{endpoint}/metrics", timeout=10)
        response.raise_for_status()
        metrics = response.json()
    except Exception as e:
        print(f"ERROR: Could not fetch metrics: {e}")
        return

    print(f"\nCurrent Metrics:")
    print(f"  Total requests:         {metrics['total_requests']}")
    print(f"  Total pages processed:  {metrics['total_pages_processed']}")
    print(f"  Readable pages:         {metrics['total_readable_pages']}")
    print(f"  Unreadable pages:       {metrics['total_unreadable_pages']}")
    print(f"  Avg latency:            {metrics['avg_latency_ms']} ms")
    print(f"  Avg confidence:         {metrics['avg_confidence']}")
    print(f"  Readable ratio:         {metrics['readable_ratio']}")
    print(f"  Low confidence rate:    {metrics['low_confidence_rate']}")

    # Check for drift
    alerts = check_drift(metrics)

    print(f"\nDrift Analysis:")
    if not alerts:
        print("  No drift detected. Model is performing within expected parameters.")
    else:
        for alert in alerts:
            print(f"  [{alert['severity']}] {alert['type']}: {alert['message']}")

        print(f"\n  {len(alerts)} alert(s) detected.")
        print("  Action: Consider triggering retraining pipeline.")
        print("    python pipeline/mrc_pipeline.py --submit")


if __name__ == "__main__":
    main()
