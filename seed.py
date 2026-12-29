import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import boto3
from botocore.config import Config
from dotenv import load_dotenv
from pymongo import MongoClient


BASE_DIR = Path(__file__).resolve().parent
BACKUP_PATH = BASE_DIR / "neon_messages_backup.json"


def required_setting(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is required in .env to migrate the old Neon data.")
    return value


def parse_timestamp(value: object, source_key: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError(f"{source_key} has no valid created_at timestamp.")
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def visitor_contact_keys(message: dict) -> list[str]:
    keys = []
    for method in ("instagram", "telegram", "whatsapp"):
        value = str(message.get(method, "")).strip()
        if value:
            normalized = re.sub(r"\D", "", value) if method == "whatsapp" else value.casefold().lstrip("@")
            keys.append(f"{method}:{normalized}")
    return list(dict.fromkeys(keys))


def write_local_backup(records: list[dict]) -> None:
    contents = json.dumps(records, ensure_ascii=False, indent=2) + "\n"
    if BACKUP_PATH.exists():
        if BACKUP_PATH.read_text(encoding="utf-8") != contents:
            raise RuntimeError(
                f"{BACKUP_PATH.name} already exists with different data; move it to safety before retrying."
            )
        return
    BACKUP_PATH.write_text(contents, encoding="utf-8")


def collect_legacy_messages(client) -> list[dict]:
    records = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=required_setting("NEON_STORAGE_BUCKET"), Prefix="messages/"):
        for item in page.get("Contents", []):
            source_key = item["Key"]
            response = client.get_object(Bucket=required_setting("NEON_STORAGE_BUCKET"), Key=source_key)
            with response["Body"] as body:
                message = json.loads(body.read().decode("utf-8"))
            if not isinstance(message, dict):
                raise ValueError(f"{source_key} does not contain a JSON object.")
            records.append({"source_key": source_key, "message": message})
    return sorted(records, key=lambda record: record["source_key"])


def deduplicate_visitors(records: list[dict]) -> tuple[list[dict], int]:
    imported = []
    contact_owner = {}
    duplicate_count = 0

    ordered = sorted(
        records,
        key=lambda record: (
            parse_timestamp(record["message"].get("created_at"), record["source_key"])
            if record["message"].get("kind") == "portfolio_access"
            else datetime.min.replace(tzinfo=timezone.utc),
            record["source_key"],
        ),
    )
    for record in ordered:
        source_key = record["source_key"]
        message = dict(record["message"])
        message["created_at"] = parse_timestamp(message.get("created_at"), source_key)
        if message.get("kind") != "portfolio_access":
            imported.append({"source_key": source_key, "message": message})
            continue

        keys = visitor_contact_keys(message)
        matching_indexes = {contact_owner[key] for key in keys if key in contact_owner}
        if matching_indexes:
            duplicate_count += 1
            keeper_index = min(matching_indexes)
            keeper = imported[keeper_index]["message"]
            for other_index in sorted(matching_indexes - {keeper_index}):
                other = imported[other_index]["message"]
                for method in ("instagram", "telegram", "whatsapp"):
                    if not keeper.get(method) and other.get(method):
                        keeper[method] = other[method]
                for key in other.get("visitor_contacts", []):
                    contact_owner[key] = keeper_index
                imported[other_index]["duplicate"] = True
            for method in ("instagram", "telegram", "whatsapp"):
                if not keeper.get(method) and message.get(method):
                    keeper[method] = message[method]
            merged_keys = list(dict.fromkeys(keeper.get("visitor_contacts", []) + keys))
            keeper["visitor_contacts"] = merged_keys
            for key in merged_keys:
                contact_owner[key] = keeper_index
            continue

        message["visitor_contacts"] = keys
        imported.append({"source_key": source_key, "message": message})
        owner_index = len(imported) - 1
        for key in keys:
            contact_owner[key] = owner_index

    return [record for record in imported if not record.get("duplicate")], duplicate_count


def main() -> int:
    load_dotenv(BASE_DIR / ".env")
    mongo_uri = required_setting("MONGODB_URI")
    legacy_bucket = required_setting("NEON_STORAGE_BUCKET")
    storage_client = boto3.client(
        "s3",
        region_name=required_setting("AWS_REGION"),
        endpoint_url=required_setting("AWS_ENDPOINT_URL_S3"),
        aws_access_key_id=required_setting("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=required_setting("AWS_SECRET_ACCESS_KEY"),
        config=Config(
            request_checksum_calculation="when_required",
            s3={"addressing_style": "path"},
            retries={"mode": "standard", "total_max_attempts": 4},
        ),
    )
    mongo_client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)
    try:
        mongo_client.admin.command("ping")
        records = collect_legacy_messages(storage_client)
        write_local_backup(records)

        database = mongo_client.get_default_database(default="golu_portfolio")
        backup_collection = database["legacy_neon_backups"]
        for record in records:
            backup_collection.update_one(
                {"_id": record["source_key"]},
                {
                    "$setOnInsert": {
                        "source": "neon_object_storage",
                        "message": record["message"],
                        "backed_up_at": datetime.now(timezone.utc),
                    }
                },
                upsert=True,
            )

        imported_records, duplicate_visitors = deduplicate_visitors(records)
        messages_collection = database["messages"]
        largest_visitor_number = 0
        for record in imported_records:
            message = dict(record["message"])
            message_id = str(message.get("id") or uuid5(NAMESPACE_URL, record["source_key"]))
            message["id"] = message_id
            message["_id"] = message_id
            message.setdefault("status", "new")
            if message.get("kind") == "portfolio_access":
                largest_visitor_number = max(
                    largest_visitor_number,
                    int(message.get("visitor_number", 0)),
                )
            messages_collection.replace_one({"_id": message_id}, message, upsert=True)

        for record in records:
            if record["message"].get("kind") == "portfolio_access":
                largest_visitor_number = max(
                    largest_visitor_number,
                    int(record["message"].get("visitor_number", 0)),
                )
        messages_collection.create_index(
            "visitor_contacts",
            unique=True,
            partialFilterExpression={
                "kind": "portfolio_access",
                "visitor_contacts": {"$exists": True},
            },
            name="unique_visitor_contacts",
        )
        database["counters"].update_one(
            {"_id": "visitor_number"},
            {"$max": {"value": largest_visitor_number}},
            upsert=True,
        )
        print(
            f"Backed up {len(records)} Neon records; imported {len(imported_records)} "
            f"MongoDB records and removed {duplicate_visitors} duplicate visitor records."
        )
        print(f"Local backup: {BACKUP_PATH}")
        print(f"Neon bucket left unchanged: {legacy_bucket}")
        return 0
    finally:
        mongo_client.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"Migration failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
