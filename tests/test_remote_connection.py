import requests
import os
import sys
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.remote_config import get_remote_url, get_remote_headers, MINDMATE_USER_ID

def test_connection():
    print(f"Testing connection to: {get_remote_url('')}")
    print(f"User ID: {MINDMATE_USER_ID}")

    # 1. Health Check
    try:
        health_url = get_remote_url("health")
        response = requests.get(health_url)
        print(f"Health Check: {response.status_code} - {response.json()}")
    except Exception as e:
        print(f"Health Check Failed: {e}")

    # 2. Get User Profile
    if MINDMATE_USER_ID:
        try:
            profile_url = get_remote_url(f"users/{MINDMATE_USER_ID}")
            headers = get_remote_headers()
            response = requests.get(profile_url, headers=headers)
            print(f"Profile Check: {response.status_code}")
            if response.status_code == 200:
                print(f"Profile Data: {response.json()}")
            else:
                print(f"Profile Data: {response.text}")
        except Exception as e:
            print(f"Profile Check Failed: {e}")
    else:
        print("MINDMATE_USER_ID not set, skipping profile check.")

if __name__ == "__main__":
    test_connection()
