from datetime import datetime, timezone
from dataclasses import replace
import os
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from telethon import errors, functions, types

from postpub.core import PostError
from postpub.publish import Telegram, caption_limit, deliver
from test_core import post
from test_media import photo
from test_publish import Store


def app_config(default=1024, premium=4096):
    return types.help.AppConfig(hash=0, config=types.JsonObject(value=[
        types.JsonObjectValue(key='caption_length_limit_default', value=types.JsonNumber(default)),
        types.JsonObjectValue(key='caption_length_limit_premium', value=types.JsonNumber(premium)),
    ]))


class PersonalAccountTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.me = SimpleNamespace(id=123, bot=False, premium=False)
        self.app_config = app_config()
        self.channel = types.Channel(id=456, title='test', photo=types.ChatPhotoEmpty(),
                                     date=datetime.now(timezone.utc), broadcast=True,
                                     signatures=True, signature_profiles=True)
        self.client = AsyncMock()
        self.client.is_user_authorized.return_value = True
        self.client.get_me.return_value = self.me
        self.client.get_entity.return_value = self.channel
        self.client.get_permissions.return_value = SimpleNamespace(is_creator=True, is_admin=True)
        self.client.return_value = SimpleNamespace(peers=[SimpleNamespace(peer=types.PeerUser(123))])
        async def rpc(request):
            if isinstance(request, functions.help.GetAppConfigRequest):
                return self.app_config
            return self.client.return_value
        self.client.side_effect = rpc
        self.environment = patch.dict(os.environ, {
            'TELEGRAM_API_ID': '1', 'TELEGRAM_API_HASH': 'test', 'TELEGRAM_SESSION_STRING': 'test',
            'TELEGRAM_CHAT_ID': '@test', 'TELEGRAM_EXPECTED_USER_ID': '123',
            'TELEGRAM_STATE_KEY': 'a' * 64,
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.session_patch = patch('postpub.publish.StringSession', return_value=None)
        self.session_patch.start()
        self.addCleanup(self.session_patch.stop)
        self.client_patch = patch('postpub.publish.TelegramClient', return_value=self.client)
        self.client_patch.start()
        self.addCleanup(self.client_patch.stop)

    async def test_bot_session_is_rejected_without_resolving_destination(self):
        self.me.bot = True
        with self.assertRaises(PostError):
            async with Telegram():
                self.fail('Bot session accepted')
        self.client.get_entity.assert_not_awaited()
        self.client.disconnect.assert_awaited_once()

    async def test_wrong_personal_account_is_rejected(self):
        self.me.id = 999
        with self.assertRaises(PostError):
            async with Telegram():
                self.fail('Wrong account accepted')

    async def test_invisible_personal_author_is_rejected(self):
        self.channel.signature_profiles = False
        with self.assertRaises(PostError):
            async with Telegram():
                self.fail('Missing personal profile visibility accepted')

    async def test_channel_identity_is_not_used_as_fallback(self):
        self.client.return_value = SimpleNamespace(peers=[SimpleNamespace(peer=types.PeerChannel(456))])
        with self.assertRaises(PostError):
            async with Telegram():
                self.fail('Channel sender used as fallback')

    async def test_raw_send_explicitly_selects_personal_account(self):
        async with Telegram() as sender:
            self.client.return_value = SimpleNamespace(updates=[types.UpdateMessageID(id=55, random_id=42)])
            self.assertEqual(await sender.send(post(), 42), 55)
            request = self.client.await_args.args[0]
            self.assertIsInstance(request.send_as, types.InputPeerSelf)
            self.assertEqual(request.random_id, 42)

    async def test_premium_caption_can_be_sent_and_edited_at_the_live_limit(self):
        self.me.premium = True
        async with Telegram() as sender:
            self.assertEqual(sender.caption_limit, 4096)
            candidate = replace(post('я' * 4096), photos=(photo(),))
            self.client.upload_file.return_value = types.InputFile(id=1, parts=1, name='photo.png', md5_checksum='0' * 32)
            self.client.return_value = SimpleNamespace(updates=[types.UpdateMessageID(id=55, random_id=42)])
            self.assertEqual(await sender.send(candidate, 42), 55)
            self.assertEqual(self.client.await_args.args[0].message, candidate.text)
            self.client.get_messages.return_value = SimpleNamespace(from_id=types.PeerUser(123), photo=True)
            self.assertEqual(await sender.edit(candidate, 55), 55)
            self.assertIsInstance(self.client.await_args.args[0], functions.messages.EditMessageRequest)
            self.assertEqual(self.client.await_args.args[0].message, candidate.text)

    async def test_account_tier_and_live_limit_are_checked_before_state_or_uploads(self):
        for premium, server_limit in ((False, 4096), (True, 2048)):
            with self.subTest(premium=premium, server_limit=server_limit):
                self.me.premium = premium
                self.app_config = app_config(premium=server_limit)
                async with Telegram() as sender:
                    expected_limit = server_limit if premium else 1024
                    self.assertEqual(sender.caption_limit, expected_limit)
                    store = Store()
                    candidate = replace(post('x' * (expected_limit + 1)), photos=(photo(),))
                    with self.assertRaisesRegex(PostError, str(expected_limit)):
                        await deliver([candidate], store, sender, 'release')
                    self.assertEqual(store.saves, 0)
                    self.assertEqual(store.saved['destinations'], {})
                    with self.assertRaises(PostError):
                        await sender.send(candidate, 42)
                    with self.assertRaises(PostError):
                        await sender.edit(candidate, 55)
                    self.client.upload_file.assert_not_awaited()
                    self.client.get_messages.assert_not_awaited()

    async def test_another_authors_message_is_not_edited(self):
        async with Telegram() as sender:
            self.client.get_messages.return_value = SimpleNamespace(from_id=types.PeerUser(999))
            with self.assertRaises(PostError):
                await sender.edit(post(), 55)
            self.client.edit_message.assert_not_awaited()

    async def test_photo_send_explicitly_selects_personal_account(self):
        async with Telegram() as sender:
            self.client.upload_file.return_value = types.InputFile(id=1, parts=1, name='photo.png', md5_checksum='0' * 32)
            self.client.return_value = SimpleNamespace(updates=[types.UpdateMessageID(id=55, random_id=42)])
            candidate = replace(post('++Подпись++ ||секрет||'), photos=(photo(),))
            self.assertEqual(await sender.send(candidate, 42), 55)
            request = self.client.await_args.args[0]
            self.assertIsInstance(request, functions.messages.SendMediaRequest)
            self.assertIsInstance(request.send_as, types.InputPeerSelf)
            self.assertIsInstance(request.media, types.InputMediaUploadedPhoto)
            self.assertEqual(request.message, candidate.text)
            self.assertEqual(request.entities, list(candidate.entities))

    async def test_album_uploads_media_before_sending_with_personal_author(self):
        async with Telegram() as sender:
            self.client.upload_file.return_value = types.InputFile(id=1, parts=1, name='photo.png', md5_checksum='0' * 32)
            async def rpc(request):
                if isinstance(request, functions.messages.UploadMediaRequest):
                    return SimpleNamespace(photo=types.Photo(id=17, access_hash=24, file_reference=b'ref',
                        date=datetime.now(timezone.utc), sizes=[], dc_id=2))
                self.assertIsInstance(request, functions.messages.SendMultiMediaRequest)
                self.assertIsInstance(request.send_as, types.InputPeerSelf)
                self.assertTrue(all(isinstance(item.media, types.InputMediaPhoto) for item in request.multi_media))
                self.assertEqual([item.message for item in request.multi_media], ['Caption', ''])
                return SimpleNamespace(updates=[types.UpdateMessageID(id=100 + i, random_id=item.random_id)
                    for i, item in reversed(list(enumerate(request.multi_media)))])
            self.client.side_effect = rpc
            self.assertEqual(await sender.send(replace(post('Caption'), photos=(photo(), photo('blue'))), 42), [100, 101])
            self.assertEqual(self.client.upload_file.await_count, 2)

    async def test_album_verifies_every_author_before_editing_any_message(self):
        async with Telegram() as sender:
            self.client.get_messages.side_effect = [SimpleNamespace(from_id=types.PeerUser(123)),
                SimpleNamespace(from_id=types.PeerUser(999))]
            before = self.client.await_count
            with self.assertRaises(PostError):
                await sender.edit(replace(post(), photos=(photo(), photo('blue'))), 100, message_ids=[100, 101])
            self.client.upload_file.assert_not_awaited()
            self.assertEqual(self.client.await_count, before)

    async def test_photo_edit_reuses_message_and_accepts_not_modified(self):
        async with Telegram() as sender:
            self.client.get_messages.return_value = SimpleNamespace(from_id=types.PeerUser(123), photo=True)
            self.client.upload_file.return_value = types.InputFile(id=1, parts=1, name='photo.png', md5_checksum='0' * 32)
            self.client.side_effect = errors.MessageNotModifiedError(request=None)
            candidate = replace(post('Caption'), photos=(photo(),))
            self.assertEqual(await sender.edit(candidate, 55), 55)
            request = self.client.await_args.args[0]
            self.assertIsInstance(request, functions.messages.EditMessageRequest)
            self.assertEqual(request.id, 55)
            self.assertIsInstance(request.media, types.InputMediaUploadedPhoto)
            self.assertEqual(request.message, 'Caption')

    async def test_webpage_preview_is_not_mistaken_for_an_attached_photo(self):
        async with Telegram() as sender:
            self.client.get_messages.return_value = SimpleNamespace(from_id=types.PeerUser(123), photo=True,
                media=types.MessageMediaWebPage(webpage=types.WebPageEmpty(id=7)))
            self.client.return_value = SimpleNamespace(updates=[])
            self.assertEqual(await sender.edit(post('Updated link'), 55), 55)
            request = self.client.await_args.args[0]
            self.assertEqual(request.message, 'Updated link')
            self.assertIsNone(request.media)


class CaptionLimitTests(unittest.TestCase):
    def test_missing_or_invalid_premium_limits_keep_the_basic_cap(self):
        for config in (None, types.help.AppConfig(hash=0, config=types.JsonObject(value=[])),
                       app_config(premium=0), app_config(premium=-1), app_config(premium=2048.5),
                       app_config(premium=float('nan')), app_config(premium=float('inf')),
                       types.help.AppConfig(hash=0, config=types.JsonObject(value=[
                           types.JsonObjectValue(key='caption_length_limit_premium', value=types.JsonString('4096'))]))):
            with self.subTest(config=config):
                self.assertEqual(caption_limit(config, True), 1024)


if __name__ == '__main__':
    unittest.main()
