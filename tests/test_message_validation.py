import os
import re
import unittest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

from pymongo.errors import PyMongoError
from fastapi import HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault("MONGODB_URI", "mongodb://localhost:27017/golu_portfolio")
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
    @patch("main.messages_collection")
    def test_submission_is_saved_as_a_mongodb_document(self, collection):
        submission = MessageSubmission(
            name="Golu",
            instagram="golu.kumar",
            message="Hello!",
        )

        result = create_message(submission)

        self.assertEqual(result["message"], "Thanks! Your message has been sent.")
        collection.insert_one.assert_called_once()
        stored_message = collection.insert_one.call_args.args[0]
        self.assertEqual(stored_message["message"], "Hello!")
        self.assertEqual(stored_message["status"], "new")
        self.assertEqual(stored_message["id"], stored_message["_id"])
        self.assertIsInstance(stored_message["created_at"], datetime)

    @patch("main.messages_collection")
    def test_database_errors_are_logged_and_return_service_unavailable(self, collection):
        collection.insert_one.side_effect = PyMongoError("test database failure")
        submission = MessageSubmission(
            name="Golu",
            instagram="golu.kumar",
            message="Hello!",
        )

        with self.assertLogs("main", level="ERROR") as captured:
            with self.assertRaises(HTTPException) as raised:
                create_message(submission)

        self.assertEqual(raised.exception.status_code, 503)
        self.assertIn("MongoDB save message failed", captured.output[0])

    @patch("main.messages_collection")
    def test_admin_inbox_renders_mongodb_timestamp(self, collection):
        stored_message = {
            "id": "test-message",
            "name": "Test sender",
            "instagram": "test_sender",
            "telegram": "",
            "whatsapp": "",
            "message": "Test message",
            "created_at": datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc),
        }

        def find(query, projection):
            cursor = MagicMock()
            cursor.sort.return_value.limit.return_value = (
                [] if query.get("status") == "solved" else [stored_message]
            )
            return cursor

        collection.find.side_effect = find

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

    @patch("main.messages_collection")
    def test_admin_can_update_message_status_and_preserves_filter(self, collection):
        collection.update_one.return_value.matched_count = 1

        with TestClient(app, follow_redirects=False) as client:
            login_page = client.get("/admin/login")
            csrf_token = re.search(r'name="csrf_token" value="([^"]+)"', login_page.text).group(1)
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
        collection.update_one.assert_called_once_with(
            {"id": "00000000-0000-4000-8000-000000000001"},
            {"$set": {"status": "solved"}},
        )


class PortfolioAccessTests(unittest.TestCase):
    @patch("main.counters_collection")
    @patch("main.messages_collection")
    @patch("main.visitor_index_created", False)
    def test_access_form_saves_sequential_user_and_unlocks_portfolio(
        self, collection, counters
    ):
        collection.find_one.return_value = None
        counters.find_one_and_update.return_value = {"value": 2}

        with TestClient(app, follow_redirects=False) as client:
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
        self.assertEqual(response.status_code, 303)
        self.assertEqual(portfolio.status_code, 200)
        self.assertIn('id="main-content"', portfolio.text)
        collection.insert_one.assert_called_once()
        visitor = collection.insert_one.call_args.args[0]
        self.assertEqual(visitor["name"], "New visitor")
        self.assertEqual(visitor["instagram"], "@new_visitor")
        self.assertEqual(visitor["message"], "User#2")
        self.assertEqual(visitor["visitor_number"], 2)
        self.assertEqual(visitor["visitor_contacts"], ["instagram:new_visitor"])
        self.assertEqual(visitor["status"], "new")

    @patch("main.messages_collection")
    @patch("main.visitor_index_created", False)
    def test_repeat_contact_is_welcomed_without_creating_another_visitor(self, collection):
        collection.find_one.return_value = {
            "name": "Existing visitor",
            "message": "User#4",
            "visitor_number": 4,
        }

        with TestClient(app, follow_redirects=False) as client:
            response = client.post(
                "/portfolio-access",
                data={
                    "name": "Returning visitor",
                    "instagram": "@EXISTING_VISITOR",
                    "contact_methods": "instagram",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Welcome back, Existing visitor!", response.text)
        self.assertIn("visitor username is User#4", response.text)
        collection.insert_one.assert_not_called()

    @patch("main.counters_collection")
    @patch("main.messages_collection")
    @patch("main.visitor_index_created", False)
    def test_access_phone_input_gets_indian_country_code_added(self, collection, counters):
        collection.find_one.return_value = None
        counters.find_one_and_update.return_value = {"value": 1}

        with TestClient(app, follow_redirects=False) as client:
            response = client.post(
                "/portfolio-access",
                data={
                    "name": "Phone test",
                    "whatsapp_number": "9876543210",
                    "contact_methods": "whatsapp",
                },
            )

        self.assertEqual(response.status_code, 303)
        stored = collection.insert_one.call_args.args[0]
        self.assertEqual(stored["whatsapp"], "+919876543210")

    @patch("main.messages_collection")
    def test_access_request_requires_a_valid_contact(self, collection):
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
        collection.insert_one.assert_not_called()


if __name__ == "__main__":
    unittest.main()
