import os
os.environ["BOT_PROFILE"] = "gurmad"
os.environ["PAGE_ID"] = "1525513923969627"
import unittest
import app

class BotTests(unittest.TestCase):
    def setUp(self):
        app.sessions.clear(); app.seen_comment_ids.clear(); app.seen_message_ids.clear()

    def test_welcome(self):
        self.assertIn("Gurmad Technology", app.handle_message("a", "Hi"))

    def test_ai_courses_typed_not_campaign(self):
        r = app.handle_message("b", "AI Courses")
        self.assertIn("Course 01", r); self.assertNotIn("VF3X6H", r)

    def test_sentence_with_ai_not_campaign(self):
        r = app.handle_message("c", "I want an AI course for my school")
        self.assertNotIn("VF3X6H", r)

    def test_exact_code_campaign(self):
        self.assertIn("VF3X6H", app.handle_message("d", "CODE"))

    def test_exact_ai_is_academy_not_teamily(self):
        r = app.handle_message("e", "AI")
        self.assertIn("AI Academy", r); self.assertNotIn("VF3X6H", r)

    def test_inquiry_capture_not_hijacked(self):
        app.handle_message("f", "COURSES")
        app.handle_message("f", "Ahmed")
        r = app.handle_message("f", "I want an AI course")
        self.assertIn("saved", r)

    def test_human_capture(self):
        app.handle_message("g", "human")
        app.handle_message("g", "Ahmed")
        r = app.handle_message("g", "Need help with payment")
        self.assertIn("person from the team", r)

    def test_feed_sentence_no_dm(self):
        r = app.handle_feed_change({"field": "feed", "value": {
            "item": "comment", "verb": "add", "comment_id": "x1",
            "message": "This AI is great", "from": {"id": "999"}}})
        self.assertIsNone(r)

    def test_feed_code_first_word_dm(self):
        r = app.handle_feed_change({"field": "feed", "value": {
            "item": "comment", "verb": "add", "comment_id": "x2",
            "message": "CODE please", "from": {"id": "999"}}})
        self.assertEqual(r, {"demo": True})

    def test_feed_own_page_ignored(self):
        r = app.handle_feed_change({"field": "feed", "value": {
            "item": "comment", "verb": "add", "comment_id": "x3",
            "message": "CODE", "from": {"id": "1525513923969627"}}})
        self.assertIsNone(r)

if __name__ == "__main__":
    unittest.main()

class FeedFetchTests(unittest.TestCase):
    def setUp(self):
        app.sessions.clear(); app.seen_comment_ids.clear()
    def test_missing_message_fetched_then_dm(self):
        orig_fetch, orig_send = app.fetch_comment, app.send_private_reply
        app.fetch_comment = lambda cid: ("CODE", "999")
        sent = []
        app.send_private_reply = lambda cid, text: sent.append((cid, text)) or {"ok": True}
        try:
            r = app.handle_feed_change({"field": "feed", "value": {
                "item": "comment", "verb": "add", "comment_id": "y1",
                "from": {"id": "29411606031839019"}}})
        finally:
            app.fetch_comment, app.send_private_reply = orig_fetch, orig_send
        self.assertEqual(r, {"ok": True}); self.assertIn("VF3X6H", sent[0][1])
    def test_fetched_own_page_comment_ignored(self):
        orig_fetch = app.fetch_comment
        app.fetch_comment = lambda cid: ("CODE", "61596833717211")
        try:
            r = app.handle_feed_change({"field": "feed", "value": {
                "item": "comment", "verb": "add", "comment_id": "y2",
                "from": {"id": "29411606031839019"}}})
        finally:
            app.fetch_comment = orig_fetch
        self.assertIsNone(r)

class WhatsAppTests(unittest.TestCase):
    def test_whatsapp_menu_and_code(self):
        self.assertIn("Gurmad Technology", app.whatsapp_reply_text("Hi"))
        self.assertIn("VF3X6H", app.whatsapp_reply_text("CODE"))
        self.assertNotIn("VF3X6H", app.whatsapp_reply_text("I want an AI course"))
    def test_whatsapp_webhook_demo_send(self):
        sent = []
        orig = app.send_whatsapp
        app.send_whatsapp = lambda to, text: sent.append((to, text)) or {"ok": True}
        try:
            with app.app.test_client() as c:
                r = c.post("/whatsapp/webhook", json={"entry": [{"changes": [{"value": {
                    "messages": [{"from": "252907327475", "text": {"body": "CODE"}}]}}]}]})
        finally:
            app.send_whatsapp = orig
        self.assertEqual(r.status_code, 200); self.assertEqual(sent[0][0], "252907327475")

class WhatsAppListTests(unittest.TestCase):
    def test_greeting_sends_list_and_tap_answers(self):
        lists, texts = [], []
        orig_l, orig_t = app.send_whatsapp_list, app.send_whatsapp
        app.send_whatsapp_list = lambda to, lang="en": lists.append(to) or {"ok": True}
        app.send_whatsapp = lambda to, text: texts.append(text) or {"ok": True}
        try:
            with app.app.test_client() as c:
                c.post("/whatsapp/webhook", json={"entry": [{"changes": [{"value": {
                    "messages": [{"from": "252907327475", "text": {"body": "Hi"}}]}}]}]})
                c.post("/whatsapp/webhook", json={"entry": [{"changes": [{"value": {
                    "messages": [{"from": "252907327475", "type": "interactive",
                                  "interactive": {"type": "list_reply",
                                                  "list_reply": {"id": "menu_1", "title": "Courses"}}}]}}]}]})
        finally:
            app.send_whatsapp_list, app.send_whatsapp = orig_l, orig_t
        self.assertEqual(lists, ["252907327475"]); self.assertIn("Course 01", texts[0])
