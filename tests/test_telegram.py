from datetime import datetime, timezone
from dataclasses import replace
import os
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from telethon import errors, functions, types

from postpub.core import PostError
from postpub.publish import Telegram
from test_core import post
from test_media import photo


class PersonalAccountTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.me = SimpleNamespace(id=123, bot=False)
        self.channel = types.Channel(id=456, title='test', photo=types.ChatPhotoEmpty(),
                                     date=datetime.now(timezone.utc), broadcast=True,
                                     signatures=True, signature_profiles=True)
        self.client = AsyncMock()
        self.client.is_user_authorized.return_value = True
        self.client.get_me.return_value = self.me
        self.client.get_entity.return_value = self.channel
        self.client.get_permissions.return_value = SimpleNamespace(is_creator=True, is_admin=True)
        self.client.return_value = SimpleNamespace(peers=[SimpleNamespace(peer=types.PeerUser(123))])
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


if __name__ == '__main__':
    unittest.main()
