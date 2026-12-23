"""Helper CLI script to deploy the Roadtrip Planner ADK App to Vertex AI Agent Engine.

Usage:
    export GOOGLE_CLOUD_PROJECT="your-project-id"
    export GOOGLE_CLOUD_LOCATION="us-central1"
    export STAGING_BUCKET="gs://your-staging-bucket"
    python scripts/deploy_agent_engine.py
"""

from __future__ import annotations

import os
import subprocess
import sys


def main() -> int:
    project = os.getenv("GOOGLE_CLOUD_PROJECT")
    region = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    staging_bucket = os.getenv("STAGING_BUCKET")

    if not project or not staging_bucket:
        sys.stderr.write(
            "Error: Set GOOGLE_CLOUD_PROJECT and STAGING_BUCKET environment variables first.\n"
        )
        return 1

    cmd = [
        "adk",
        "deploy",
        "agent_engine",
        "--project",
        project,
        "--region",
        region,
        "--staging_bucket",
        staging_bucket,
        "--display_name",
        "Roadtrip Planner Concierge",
        "roadtrip_planner",
    ]
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
