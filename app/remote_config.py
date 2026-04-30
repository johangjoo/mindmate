import os
from dotenv import load_dotenv

load_dotenv()

# Remote Server Settings
MINDMATE_SERVER_URL = os.getenv("MINDMATE_SERVER_URL", "https://mindmate.brewertranslator.cloud/")
MINDMATE_USER_ID = os.getenv("MINDMATE_USER_ID")
MINDMATE_API_KEY = os.getenv("MINDMATE_API_KEY")

def get_remote_headers():
    return {
        "X-API-Key": MINDMATE_API_KEY,
        "Content-Type": "application/json"
    }

def get_remote_url(path: str):
    return f"{MINDMATE_SERVER_URL.rstrip('/')}/{path.lstrip('/')}"
