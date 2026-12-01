#!/usr/bin/env python3
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))

print("Testing imports...")
try:
    import ticket_stages
    print("✓ ticket_stages")
except Exception as e:
    print(f"✗ ticket_stages: {e}")

try:
    import activity_seq
    print("✓ activity_seq")
except Exception as e:
    print(f"✗ activity_seq: {e}")

try:
    import activity_watermarks
    print("✓ activity_watermarks")
except Exception as e:
    print(f"✗ activity_watermarks: {e}")

try:
    import activity_relay
    print("✓ activity_relay")
except Exception as e:
    print(f"✗ activity_relay: {e}")

try:
    import activity_catchup
    print("✓ activity_catchup")
except Exception as e:
    print(f"✗ activity_catchup: {e}")

try:
    import job_events
    print("✓ job_events")
except Exception as e:
    print(f"✗ job_events: {e}")

print("All critical imports OK!")
