import os
import tempfile
import unittest
from pathlib import Path
import relay

class RelayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.previous_db = relay.DB
        relay.DB = str(Path(self.temp.name) / "queue.sqlite")
        relay.init_db()

    def tearDown(self):
        relay.DB = self.previous_db
        self.temp.cleanup()

    def test_events_and_duplicates(self):
        for kind, label in [("message", "Новое сообщение"), ("order", "Новый заказ"), ("payment", "Успешная оплата")]:
            event = relay.Event(source="getcourse", kind=kind, event_id="123", customer="Тест")
            self.assertIn(label, relay.render(event))
            self.assertTrue(relay.enqueue(event))
            self.assertFalse(relay.enqueue(event))
        event = relay.Event(source="prodamus_xl", kind="order", event_id="123")
        self.assertTrue(relay.enqueue(event))

    def test_reject_unsafe_links(self):
        with self.assertRaises(ValueError):
            relay.Event(source="getcourse", kind="message", event_id="1", link="javascript:alert(1)")

    def test_success_clears_payload(self):
        relay.enqueue(relay.Event(source="prodamus_xl", kind="message", event_id="m1", text="test"))
        row = relay.next_event()
        relay.update(row, True)
        self.assertIsNone(relay.next_event())
        db = relay.connect()
        try:
            self.assertEqual(db.execute("SELECT payload FROM events").fetchone()[0], "")
        finally:
            db.close()

if __name__ == "__main__":
    unittest.main()
