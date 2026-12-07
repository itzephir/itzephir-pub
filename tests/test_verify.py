import contextlib
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from postpub.__main__ import main


class VerifyTests(unittest.TestCase):
    def test_verification_never_creates_state_or_sends_messages(self):
        sender = SimpleNamespace(account_id=123, chat_id=-1001234567890, premium=True, caption_limit=4096)
        context = AsyncMock()
        context.__aenter__.return_value = sender
        output = io.StringIO()
        with patch('sys.argv', ['postpub', 'verify']), \
             patch('postpub.__main__.Telegram', return_value=context), \
             patch('postpub.__main__.GitHub') as github, \
             patch('postpub.__main__.deliver') as deliver, \
             contextlib.redirect_stdout(output):
            main()
        self.assertEqual(json.loads(output.getvalue()), {
            'authorized': True, 'personal_account': True,
            'premium': True, 'caption_limit': 4096,
            'delivery_attempted': False,
        })
        github.assert_not_called()
        deliver.assert_not_called()
        context.__aexit__.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
