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


def get_user_profiles_collection() -> Collection:
    return db["user_profiles"]


def get_interactions_collection() -> Collection:
    return db["interactions"]


def get_memory_summaries_collection() -> Collection:
    return db["memory_summaries"]


def get_tasks_collection() -> Collection:
    return db["tasks"]


def ensure_indexes() -> None:
    get_user_profiles_collection().create_index([("name", ASCENDING)])
    get_user_profiles_collection().create_index([("created_at", ASCENDING)])
    get_interactions_collection().create_index([("user_id", ASCENDING), ("created_at", ASCENDING)])
    get_interactions_collection().create_index([("session_id", ASCENDING)])
    get_memory_summaries_collection().create_index([("user_id", ASCENDING), ("created_at", ASCENDING)])
    get_tasks_collection().create_index([("user_id", ASCENDING), ("status", ASCENDING)])
    get_tasks_collection().create_index([("due_date", ASCENDING)])


def ping_database() -> bool:
    client.admin.command("ping")
    return True
