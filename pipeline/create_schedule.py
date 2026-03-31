"""
Create Vertex AI Pipeline Schedule for monthly MRC retraining.

Usage:
  python pipeline/create_schedule.py              # create monthly schedule
  python pipeline/create_schedule.py --list        # list existing schedules
  python pipeline/create_schedule.py --delete ID   # delete a schedule

Schedule: 1st of each month at 2am SGT (6pm UTC previous day)
"""
import argparse
from google.cloud import aiplatform
from kfp import compiler

import sys
sys.path.insert(0, ".")
from pipeline.mrc_pipeline import (  # noqa: E402
    mrc_training_pipeline,
    PIPELINE_PROJECT,
    GCP_REGION,
    GCS_BUCKET,
    EXPERIMENT_NAME,
)

CRON = "0 18 1 * *"  # 1st of each month, 2am SGT = 6pm UTC prev day
SCHEDULE_NAME = "mrc-monthly-retrain-schedule"


def create_schedule():
    """Create a monthly retrain schedule on Vertex AI."""
    # Compile pipeline
    pipeline_file = "pipeline/mrc_pipeline.json"
    compiler.Compiler().compile(
        pipeline_func=mrc_training_pipeline,
        package_path=pipeline_file,
    )
    print(f"Pipeline compiled to {pipeline_file}")

    # Init
    aiplatform.init(project=PIPELINE_PROJECT, location=GCP_REGION)

    # Create pipeline job template
    job = aiplatform.PipelineJob(
        display_name="mrc-monthly-retrain",
        template_path=pipeline_file,
        pipeline_root=f"gs://{GCS_BUCKET}/pipelines",
        parameter_values={
            "run_name": "scheduled-monthly",
        },
        enable_caching=False,
    )

    # Create recurring schedule
    schedule = job.create_schedule(
        display_name=SCHEDULE_NAME,
        cron=CRON,
        max_concurrent_run_count=1,
        max_run_count=None,
    )

    print(f"Schedule created: {SCHEDULE_NAME}")
    print(f"Cron: {CRON} (1st of each month, 2am SGT)")
    print(f"View at: https://console.cloud.google.com/vertex-ai/"
          f"pipelines/schedules?project={PIPELINE_PROJECT}")


def list_schedules():
    """List all pipeline schedules."""
    aiplatform.init(project=PIPELINE_PROJECT, location=GCP_REGION)
    schedules = aiplatform.PipelineJobSchedule.list()

    if not schedules:
        print("No schedules found.")
        return

    for s in schedules:
        print(f"  Name: {s.display_name}")
        print(f"  ID: {s.name}")
        print(f"  State: {s.state}")
        print(f"  Cron: {s.cron}")
        print()


def delete_schedule(schedule_id: str):
    """Delete a pipeline schedule."""
    aiplatform.init(project=PIPELINE_PROJECT, location=GCP_REGION)
    schedule = aiplatform.PipelineJobSchedule(schedule_id)
    schedule.delete()
    print(f"Schedule deleted: {schedule_id}")


def main():
    parser = argparse.ArgumentParser(
        description="Manage Vertex AI Pipeline Schedules"
    )
    parser.add_argument("--list", action="store_true",
                        help="List existing schedules")
    parser.add_argument("--delete", type=str, default=None,
                        help="Delete a schedule by ID")
    args = parser.parse_args()

    if args.list:
        list_schedules()
    elif args.delete:
        delete_schedule(args.delete)
    else:
        create_schedule()


if __name__ == "__main__":
    main()
