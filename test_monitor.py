import argparse
import os
import unittest
from unittest.mock import patch

import monitor


class TelegramTargetsTest(unittest.TestCase):
    def test_parse_chat_ids_trims_deduplicates_and_drops_empty_values(self) -> None:
        self.assertEqual(monitor.parse_chat_ids(" 1,2,,1 "), ["1", "2"])

    def test_parse_args_prefers_plural_env_and_supports_legacy_env(self) -> None:
        with patch.dict(os.environ, {"TELEGRAM_CHAT_IDS": "1,2", "TELEGRAM_CHAT_ID": "legacy"}, clear=True):
            self.assertEqual(monitor.parse_args([]).chat_ids, ["1", "2"])
        with patch.dict(os.environ, {"TELEGRAM_CHAT_ID": "legacy"}, clear=True):
            self.assertEqual(monitor.parse_args([]).chat_ids, ["legacy"])

    @patch("monitor.telegram_send")
    def test_send_many_attempts_every_chat_when_one_fails(self, send) -> None:
        send.side_effect = [RuntimeError("first failed"), {"ok": True}]

        with self.assertRaisesRegex(RuntimeError, "first failed"):
            monitor.telegram_send_many("token", ["1", "2"], "message")

        self.assertEqual([call.args[1] for call in send.call_args_list], ["1", "2"])

    @patch("monitor.telegram_send_many")
    @patch("monitor.fetch_market_pairs")
    def test_run_once_sends_to_all_configured_chats(self, fetch, send_many) -> None:
        fetch.return_value = []
        args = argparse.Namespace(
            pairs="C/USDT",
            crypto_slug="chainbase",
            category="spot",
            exchange_slug="binance",
            threshold_usd=30000,
            alert_only=True,
            confirm_alert_seconds=0,
            chat_ids=["1", "2"],
            bot_token="token",
            dry_run=False,
            message_thread_id=None,
        )

        sent, message = monitor.run_once(args)

        self.assertTrue(sent)
        send_many.assert_called_once_with("token", ["1", "2"], message, message_thread_id=None)


if __name__ == "__main__":
    unittest.main()
