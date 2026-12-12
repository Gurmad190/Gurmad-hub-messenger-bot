import unittest
from unittest.mock import patch

import app as bot


class CampaignKeywordTests(unittest.TestCase):
    def test_keyword_is_case_insensitive(self):
        self.assertEqual(bot.matching_keyword("Please send AI tools", ["ai"]), "ai")

    def test_keyword_matches_whole_word_not_inside_other_word(self):
        self.assertIsNone(bot.matching_keyword("Send me an email", ["ai"]))

    def test_multi_word_keyword(self):
        self.assertEqual(
            bot.matching_keyword("I need the AI TOOLS please", ["AI tools"]),
            "AI tools",
        )

    def test_post_campaign_sends_public_and_private_replies(self):
        campaign = {
            "post_id": "page_123",
            "keywords": ["AI", "tools"],
            "dm_text": "Here is the AI tools guide.",
            "public_reply": "Check your Messenger inbox.",
            "active": True,
        }
        change = {
            "field": "feed",
            "value": {
                "item": "comment",
                "verb": "add",
                "post_id": "page_123",
                "comment_id": "comment_456",
                "message": "AI please",
                "from": {"id": "person_789"},
            },
        }
        with (
            patch.object(bot, "get_campaign", return_value=campaign),
            patch.object(bot, "claim_event", return_value=True),
            patch.object(bot, "complete_event"),
            patch.object(bot, "send_public_comment_reply", return_value={"id": "public_1"}) as public,
            patch.object(bot, "send_private_reply", return_value={"id": "private_1"}) as private,
        ):
            result = bot.handle_feed_change(change)

        self.assertIn("public", result)
        self.assertIn("private", result)
        public.assert_called_once_with("comment_456", "Check your Messenger inbox.")
        private.assert_called_once_with("comment_456", "Here is the AI tools guide.")

    def test_unregistered_post_does_not_trigger_any_reply(self):
        change = {
            "field": "feed",
            "value": {
                "item": "comment",
                "verb": "add",
                "post_id": "unknown_post",
                "comment_id": "comment_999",
                "message": "AI",
                "from": {"id": "person_789"},
            },
        }
        with patch.object(bot, "get_campaign", return_value=None), \
             patch.object(bot, "send_private_reply") as private, \
             patch.object(bot, "send_public_comment_reply") as public:
            self.assertIsNone(bot.handle_feed_change(change))
        private.assert_not_called()
        public.assert_not_called()


if __name__ == "__main__":
    unittest.main()
