import json
import os
import re
import unittest
from io import BytesIO
from unittest.mock import patch

from botocore.exceptions import ClientError
from fastapi import HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault("AWS_ACCESS_KEY_ID", "test-access-key")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test-secret-key")
os.environ.setdefault("AWS_ENDPOINT_URL_S3", "https://storage.example.test")
os.environ.setdefault("AWS_REGION", "us-east-2")
os.environ.setdefault("NEON_STORAGE_BUCKET", "test-bucket")
os.environ.setdefault("ADMIN_PASSWORD", "test-password")
os.environ.setdefault("SESSION_SECRET", "test-session-secret-that-is-long-enough-123456")

from pydantic import ValidationError

from main import ADMIN_PASSWORD, MessageSubmission, app, create_message


class MessageSubmissionTests(unittest.TestCase):
    def valid_message(self, **overrides):
        values = {
            "name": "Golu",
            "instagram": "golu.kumar",
            "message": "Hello!",
        }
        values.update(overrides)
        return MessageSubmission(**values)

    def test_trims_outer_whitespace_and_preserves_id_symbols(self):
        submission = self.valid_message(
            name="  Golu  ",
            instagram="  @golu-name*[]  ",
            telegram="  -@abc*  ",
            message="  Hello!  ",
        )
        self.assertEqual(submission.name, "Golu")
        self.assertEqual(submission.instagram, "@golu-name*[]")
        self.assertEqual(submission.telegram, "-@abc*")
        self.assertEqual(submission.message, "Hello!")

    def test_requires_at_least_one_contact_method(self):
        with self.assertRaises(ValidationError):
            self.valid_message(instagram="", telegram="", whatsapp="")

    def test_rejects_contact_ids_longer_than_79_characters(self):
        with self.assertRaises(ValidationError):
            self.valid_message(instagram="i" * 80)
        with self.assertRaises(ValidationError):
            self.valid_message(instagram="", telegram="t" * 80)

    def test_rejects_whatsapp_number_over_international_limit(self):
        with self.assertRaises(ValidationError):
            self.valid_message(instagram="", whatsapp="+1234567890123456")

    def test_validates_indian_whatsapp_number_length(self):
        self.assertEqual(
            self.valid_message(instagram="", whatsapp="+919876543210").whatsapp,
            "+919876543210",
        )
        with self.assertRaises(ValidationError):
            self.valid_message(instagram="", whatsapp="+91987654321")

    def test_rejects_unexpected_fields(self):
        with self.assertRaises(ValidationError):
            self.valid_message(sentAt="client-controlled timestamp")


class MessageStorageTests(unittest.TestCase):
    @patch("main.storage_client")
    def test_submission_is_saved_as_a_json_object_in_neon_storage(self, storage):
        submission = MessageSubmission(
            name="Golu",
            instagram="golu.kumar",
            message="Hello!",
        )

        result = create_message(submission)

        self.assertEqual(result["message"], "Thanks! Your message has been sent.")
        storage.put_object.assert_called_once()
        saved = storage.put_object.call_args.kwargs
        self.assertEqual(saved["Bucket"], "test-bucket")
        self.assertTrue(saved["Key"].startswith("messages/"))
        self.assertEqual(saved["ContentType"], "application/json")
        stored_message = json.loads(saved["Body"])
        self.assertEqual(stored_message["message"], "Hello!")
        self.assertEqual(stored_message["status"], "new")

    @patch("main.storage_client")
    def test_storage_errors_are_logged_and_return_service_unavailable(self, storage):
        storage.put_object.side_effect = ClientError(
            {
                "Error": {"Code": "AccessDenied", "Message": "Not authorized"},
                "ResponseMetadata": {"HTTPStatusCode": 403, "RequestId": "test-request"},
            },
            "PutObject",
        )
        submission = MessageSubmission(
            name="Golu",
            instagram="golu.kumar",
            message="Hello!",
        )

        with self.assertLogs("main", level="ERROR") as captured:
            with self.assertRaises(HTTPException) as raised:
                create_message(submission)

        self.assertEqual(raised.exception.status_code, 503)
        self.assertIn("AccessDenied", captured.output[0])
        self.assertIn("test-request", captured.output[0])

    @patch("main.storage_client")
    def test_admin_inbox_renders_iso_timestamp_from_storage(self, storage):
        stored_message = {
            "id": "test-message",
            "name": "Test sender",
            "instagram": "test_sender",
            "telegram": "",
            "whatsapp": "",
            "message": "Test message",
            "created_at": "2026-12-28T15:00:00+00:00",
        }
        storage.get_paginator.return_value.paginate.return_value = [
            {"Contents": [{"Key": "messages/test-message.json"}]}
        ]
        storage.get_object.side_effect = lambda **_: {
            "Body": BytesIO(json.dumps(stored_message).encode("utf-8"))
        }

        with TestClient(app, follow_redirects=False) as client:
            login_page = client.get("/admin/login")
            csrf_token = re.search(
                r'name="csrf_token" value="([^"]+)"',
                login_page.text,
            ).group(1)
            login_response = client.post(
                "/admin/login",
                data={"password": ADMIN_PASSWORD, "csrf_token": csrf_token},
            )
            response = client.get("/admin?status=new")
            solved_response = client.get("/admin?status=solved")
            all_statuses_response = client.get("/admin?status=")

        self.assertEqual(login_response.status_code, 303)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Dec 28, 2026 at 03:00 PM UTC", response.text)
        self.assertIn("New", response.text)
        self.assertIn("Showing 0 solved messages", solved_response.text)
        self.assertNotIn("Test sender", solved_response.text)
        self.assertEqual(all_statuses_response.status_code, 200)
        self.assertIn("Test sender", all_statuses_response.text)

    @patch("main.storage_client")
    def test_admin_can_update_message_status_and_preserves_filter(self, storage):
        stored_message = {
            "id": "00000000-0000-4000-8000-000000000001",
            "name": "Test sender",
            "instagram": "test_sender",
            "telegram": "",
            "whatsapp": "",
            "message": "Test message",
            "status": "new",
            "created_at": "2026-12-28T15:00:00+00:00",
        }
        storage.get_object.return_value = {
            "Body": BytesIO(json.dumps(stored_message).encode("utf-8"))
        }

        with TestClient(app, follow_redirects=False) as client:
            login_page = client.get("/admin/login")
            csrf_token = re.search(
                r'name="csrf_token" value="([^"]+)"',
                login_page.text,
            ).group(1)
            login_response = client.post(
                "/admin/login",
                data={"password": ADMIN_PASSWORD, "csrf_token": csrf_token},
            )
            inbox_page = client.get("/admin")
            inbox_csrf_token = re.search(
                r'name="csrf_token" value="([^"]+)"',
                inbox_page.text,
            ).group(1)
            response = client.post(
                "/admin/messages/00000000-0000-4000-8000-000000000001/status",
                data={
                    "csrf_token": inbox_csrf_token,
                    "status": "solved",
                    "filter_status": "new",
                },
            )

        self.assertEqual(login_response.status_code, 303)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/admin?status=new")
        storage.put_object.assert_called_once()
        saved = storage.put_object.call_args.kwargs
        self.assertEqual(saved["Key"], "messages/00000000-0000-4000-8000-000000000001.json")
        self.assertEqual(json.loads(saved["Body"])["status"], "solved")


class PortfolioAccessTests(unittest.TestCase):
    @patch("main.storage_client")
    def test_access_form_saves_sequential_user_and_unlocks_portfolio(self, storage):
        existing_visitor = {
            "kind": "portfolio_access",
            "visitor_number": 1,
        }
        storage.get_paginator.return_value.paginate.return_value = [
            {"Contents": [{"Key": "messages/existing.json"}]}
        ]
        storage.get_object.side_effect = lambda **_: {
            "Body": BytesIO(json.dumps(existing_visitor).encode("utf-8"))
        }

        with TestClient(app) as client:
            gate = client.get("/")
            response = client.post(
                "/portfolio-access",
                data={
                    "name": "New visitor",
                    "instagram": "@new_visitor",
                    "telegram": "",
                    "whatsapp": "",
                    "contact_methods": "instagram",
                },
            )
            portfolio = client.get("/")

        self.assertEqual(gate.status_code, 200)
        self.assertIn("View portfolio", gate.text)
        self.assertNotIn('id="main-content"', gate.text)
        self.assertIn('id="instagram-field" hidden', gate.text)
        self.assertIn('id="telegram-field" hidden', gate.text)
        self.assertIn('id="whatsapp-field" hidden', gate.text)
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="main-content"', portfolio.text)
        storage.put_object.assert_called_once()
        saved = storage.put_object.call_args.kwargs
        visitor = json.loads(saved["Body"])
        self.assertEqual(saved["Key"], f"messages/{visitor['id']}.json")
        self.assertEqual(visitor["name"], "New visitor")
        self.assertEqual(visitor["instagram"], "@new_visitor")
        self.assertEqual(visitor["message"], "User#2")
        self.assertEqual(visitor["visitor_number"], 2)
        self.assertEqual(visitor["status"], "new")

    @patch("main.storage_client")
    def test_access_phone_input_gets_indian_country_code_added(self, storage):
        storage.get_paginator.return_value.paginate.return_value = []

        with TestClient(app) as client:
            response = client.post(
                "/portfolio-access",
                data={
                    "name": "Phone test",
                    "whatsapp_number": "9876543210",
                    "contact_methods": "whatsapp",
                },
            )

        self.assertEqual(response.status_code, 200)
        stored = json.loads(storage.put_object.call_args.kwargs["Body"])
        self.assertEqual(stored["whatsapp"], "+919876543210")

    @patch("main.storage_client")
    def test_access_request_requires_a_valid_contact(self, storage):
        with TestClient(app) as client:
            response = client.post(
                "/portfolio-access",
                data={
                    "name": "No contact",
                    "instagram": "",
                    "telegram": "",
                    "whatsapp": "",
                },
            )
            gate = client.get("/")

        self.assertEqual(response.status_code, 422)
        self.assertNotIn('id="main-content"', gate.text)
        storage.put_object.assert_not_called()


if __name__ == "__main__":
    unittest.main()
