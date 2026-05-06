from __future__ import annotations

import os

from dotenv import load_dotenv
from pymongo import ASCENDING
from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.database import Database


load_dotenv()

MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
MONGODB_DB_NAME = os.getenv("MONGODB_DB_NAME", "mindmate")

client = MongoClient(MONGODB_URI)
db: Database = client[MONGODB_DB_NAME]


def get_database() -> Database:
    return db


def get_users_collection() -> Collection:
    return db["users"]


def get_interactions_collection() -> Collection:
    return db["interactions"]


def get_diaries_collection() -> Collection:
    return db["diaries"]


def get_tasks_collection() -> Collection:
    return db["tasks"]


def get_emotion_analyses_collection() -> Collection:
    return db["emotion_analyses"]


def get_organize_jobs_collection() -> Collection:
    return db["organize_jobs"]


def ensure_indexes() -> None:
    get_users_collection().create_index([("user_id", ASCENDING)], unique=True)
    get_users_collection().create_index([("user_name", ASCENDING)])
    get_users_collection().create_index([("created_at", ASCENDING)])
    get_interactions_collection().create_index(
        [("user_id", ASCENDING), ("interaction_date", ASCENDING)],
        unique=True,
    )
    get_diaries_collection().create_index(
        [("user_id", ASCENDING), ("diary_date", ASCENDING)],
        unique=True,
    )
    get_tasks_collection().create_index(
        [("user_id", ASCENDING), ("task_date", ASCENDING)],
        unique=True,
    )
    get_emotion_analyses_collection().create_index(
        [("user_id", ASCENDING), ("period_type", ASCENDING), ("period_key", ASCENDING)],
        unique=True,
    )
    get_organize_jobs_collection().create_index(
        [("user_id", ASCENDING), ("status", ASCENDING), ("created_at", ASCENDING)],
    )


def ping_database() -> bool:
    client.admin.command("ping")
    return True
