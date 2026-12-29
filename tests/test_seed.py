import unittest
from datetime import datetime, timezone

from seed import deduplicate_visitors


class SeedMigrationTests(unittest.TestCase):
    def test_deduplicates_visitors_by_case_insensitive_contact_and_keeps_messages(self):
        records = [
            {
                "source_key": "messages/visitor-old.json",
                "message": {
                    "id": "visitor-old",
                    "kind": "portfolio_access",
                    "name": "First name",
                    "instagram": "@Alice",
                    "telegram": "",
                    "whatsapp": "",
                    "visitor_number": 2,
                    "message": "User#2",
                    "created_at": "2025-01-01T10:00:00+00:00",
                },
            },
            {
                "source_key": "messages/message.json",
                "message": {
                    "id": "message",
                    "name": "Alice",
                    "instagram": "alice",
                    "telegram": "",
                    "whatsapp": "",
                    "message": "A separate contact message",
                    "created_at": "2025-01-01T11:00:00+00:00",
                },
            },
            {
                "source_key": "messages/visitor-copy.json",
                "message": {
                    "id": "visitor-copy",
                    "kind": "portfolio_access",
                    "name": "Second name",
                    "instagram": "alice",
                    "telegram": "@alice_telegram",
                    "whatsapp": "",
                    "visitor_number": 9,
                    "message": "User#9",
                    "created_at": "2025-02-01T10:00:00+00:00",
                },
            },
        ]

        imported, duplicate_count = deduplicate_visitors(records)

        self.assertEqual(duplicate_count, 1)
        self.assertEqual({item["message"]["id"] for item in imported}, {"visitor-old", "message"})
        visitor = next(item["message"] for item in imported if item["message"].get("kind"))
        self.assertEqual(visitor["visitor_number"], 2)
        self.assertEqual(visitor["telegram"], "@alice_telegram")
        self.assertEqual(
            visitor["visitor_contacts"],
            ["instagram:alice", "telegram:alice_telegram"],
        )
        self.assertIsInstance(visitor["created_at"], datetime)
        self.assertEqual(visitor["created_at"].tzinfo, timezone.utc)


if __name__ == "__main__":
    unittest.main()
