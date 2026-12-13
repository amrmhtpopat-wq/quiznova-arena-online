"""Regression checks for public QR guest joins in standalone TAG LAB."""
import json
import unittest
from unittest.mock import patch

import tag_lab_cards as cards


class FakeHandler:
    client_address = ("127.0.0.1", 5151)

    def __init__(self):
        self.payload = None
        self.status = 200

    def send_json(self, payload, status=200):
        self.payload = payload
        self.status = status


class FakeCursor:
    def __init__(self, assigned=False):
        self.assigned = assigned
        self.last_sql = ""
        self.inserted = []

    def execute(self, query, params=()):
        self.last_sql = query
        if "INSERT INTO game_lab_runs" in query:
            self.inserted.append(params)
        return self

    def fetchone(self):
        if "tag_lab_card_assignments" in self.last_sql:
            return (1,) if self.assigned else None
        return None


class FakeConnection:
    def __init__(self, assigned=False):
        self.cursor_obj = FakeCursor(assigned)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def cursor(self):
        return self.cursor_obj


ACTIVITY = {
    "id": "demo-quiz",
    "teacher_id": "demo-teacher",
    "title": "Test QR guest quiz",
    "mode": "quiz",
    "public_code": "abcdefghijklmnopqrstuvwxyz",
    "max_attempts": 1,
    "payload": json.dumps({
        "mode": "quiz",
        "time": 25,
        "rows": [{"q": "Question " + str(i), "a": "Answer " + str(i),
                  "g": "Basics"} for i in range(4)],
    }),
}


class GuestJoinTests(unittest.TestCase):
    def start(self, assigned=False, data=None):
        con = FakeConnection(assigned)
        handler = FakeHandler()
        with patch.object(cards.db, "db_connection", return_value=con), \
             patch.object(cards.db, "sql", side_effect=lambda sql: sql), \
             patch.object(cards.solo_api, "limited", return_value=False):
            cards.start_game(ACTIVITY, data or {"guestName": "طالب تجريبي"}, handler)
        return handler, con.cursor_obj

    def test_public_unassigned_guest_can_start_and_has_no_xp(self):
        handler, cursor = self.start()
        self.assertEqual(handler.status, 200)
        self.assertTrue(handler.payload["ok"])
        self.assertTrue(handler.payload["state"]["guest"])
        self.assertEqual(handler.payload["state"]["xpGain"], 0)
        self.assertEqual(len(cursor.inserted), 1)
        # INSERT values: token_hash, activity_id, teacher_id, student_id,...
        self.assertIsNone(cursor.inserted[0][3])

    def test_assigned_activity_does_not_allow_guest(self):
        handler, cursor = self.start(assigned=True)
        self.assertEqual(handler.status, 403)
        self.assertEqual(handler.payload["error"], "card_required_for_assignment")
        self.assertFalse(cursor.inserted)

    def test_missing_student_name_is_rejected(self):
        handler, _ = self.start(data={"guestName": " "})
        self.assertEqual(handler.payload["error"], "name_required")

    def test_invalid_card_session_does_not_fall_back_to_guest(self):
        handler = FakeHandler()
        with patch.object(cards, "session", return_value=None):
            cards.start_game(ACTIVITY, {
                "guestName": "طالب تجريبي", "cardSession": "invalid-session"
            }, handler)
        self.assertEqual(handler.status, 403)
        self.assertEqual(handler.payload["error"], "invalid_session")


if __name__ == "__main__":
    unittest.main()
