"""Personal-account delivery with durable in-flight records."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import math
import os

from telethon import TelegramClient, errors, functions, types, utils
from telethon.sessions import StringSession

from .core import PostError


def state_digest(key, *parts):
    payload = json.dumps(parts, separators=(',', ':'), ensure_ascii=False).encode()
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def destination_binding(key, account_id, chat_id):
    return state_digest(key, 'destination-v2', account_id, chat_id)


def request_ids(key, first, count):
    return [first] + [int(state_digest(key, 'album-v1', first, index)[:16], 16) & ((1 << 63) - 1)
                      for index in range(1, max(1, count))]


def caption_limit(app_config, premium):
    """Use the account tier's server limit; unknown values keep the basic cap."""
    key = 'caption_length_limit_premium' if premium else 'caption_length_limit_default'
    if isinstance(app_config, types.help.AppConfig) and isinstance(app_config.config, types.JsonObject):
        for item in app_config.config.value:
            value = item.value
            if (item.key == key and isinstance(value, types.JsonNumber)
                    and math.isfinite(value.value) and value.value > 0
                    and value.value == int(value.value)):
                return min(int(value.value), 4096)
    return 1024


class Telegram:
    def __init__(self):
        required = ('TELEGRAM_API_ID', 'TELEGRAM_API_HASH', 'TELEGRAM_SESSION_STRING',
                    'TELEGRAM_CHAT_ID', 'TELEGRAM_EXPECTED_USER_ID', 'TELEGRAM_STATE_KEY')
        if any(not os.environ.get(key) for key in required):
            raise PostError('Telegram delivery is enabled but its environment is incomplete. See docs/telegram-setup.md.')
        try:
            self.expected_user_id = int(os.environ['TELEGRAM_EXPECTED_USER_ID'])
            api_id = int(os.environ['TELEGRAM_API_ID'])
        except ValueError:
            raise PostError('Telegram API ID and expected user ID must be integers.') from None
        try:
            self.state_key = bytes.fromhex(os.environ['TELEGRAM_STATE_KEY'])
            if len(self.state_key) != 32:
                raise ValueError
        except ValueError:
            raise PostError('TELEGRAM_STATE_KEY must contain 32 random bytes encoded as hex.') from None
        self.reference = os.environ['TELEGRAM_CHAT_ID']
        self.client = TelegramClient(StringSession(os.environ['TELEGRAM_SESSION_STRING']), api_id,
                                     os.environ['TELEGRAM_API_HASH'],
                                     device_model='itzephir-pub GitHub Actions',
                                     flood_sleep_threshold=0, request_retries=0, connection_retries=1)

    async def __aenter__(self):
        await self.client.connect()
        try:
            if not await self.client.is_user_authorized():
                raise PostError('Telegram session is not authorized; interactive login is disabled in CI.')
            me = await self.client.get_me()
            if me.bot or me.id != self.expected_user_id:
                raise PostError('The session must belong to the configured personal Telegram account.')
            self.account_id = me.id
            self.premium = bool(getattr(me, 'premium', False))
            reference = int(self.reference) if self.reference.lstrip('-').isdigit() else self.reference
            try:
                channel = await self.client.get_entity(reference)
            except ValueError:
                # StringSession has no persisted entity cache. Warm only enough of
                # the account's dialogs to find the configured private destination.
                channel = None
                if isinstance(reference, int):
                    async for dialog in self.client.iter_dialogs():
                        if dialog.id == reference:
                            channel = dialog.entity
                            break
                if channel is None:
                    raise PostError('The configured Telegram channel could not be resolved.') from None
            if not isinstance(channel, types.Channel) or not channel.broadcast:
                raise PostError('The destination must be a broadcast channel.')
            self.channel, self.chat_id = channel, utils.get_peer_id(channel)
            if not channel.signatures or not getattr(channel, 'signature_profiles', False):
                raise PostError('Enable channel signatures and author profiles before publishing as your personal account.')
            senders = await self.client(functions.channels.GetSendAsRequest(peer=channel))
            if not any(utils.get_peer_id(sender.peer) == me.id for sender in senders.peers):
                raise PostError('Telegram does not allow this personal account as the channel sender.')
            permissions = await self.client.get_permissions(channel, me)
            if not (permissions.is_creator or permissions.is_admin):
                raise PostError('The personal account must be an administrator of the destination.')
            app_config = await self.client(functions.help.GetAppConfigRequest(hash=0))
            self.caption_limit = caption_limit(app_config, self.premium)
            return self
        except BaseException:
            await self.client.disconnect()
            raise

    async def __aexit__(self, *args):
        await self.client.disconnect()

    def validate(self, post):
        if post.photos and len(post.text) > self.caption_limit:
            raise PostError(f'{post.id}: the photo caption exceeds this account\'s current '
                            f'{self.caption_limit}-character limit. Shorten it or verify Telegram Premium.')

    async def upload_photo(self, photo):
        stream = io.BytesIO(photo.data)
        stream.name = f'{photo.digest}.{photo.extension}'
        uploaded = await self.client.upload_file(stream)
        return types.InputMediaUploadedPhoto(file=uploaded)

    async def send(self, post, random_id):
        self.validate(post)
        ids = request_ids(self.state_key, random_id, len(post.photos))
        if len(post.photos) > 1:
            media = []
            for index, photo in enumerate(post.photos):
                uploaded = await self.upload_photo(photo)
                stored = await self.client(functions.messages.UploadMediaRequest(peer=self.channel, media=uploaded))
                media.append(types.InputSingleMedia(media=types.InputMediaPhoto(id=utils.get_input_photo(stored.photo)),
                    message=post.text if index == 0 else '', random_id=ids[index],
                    entities=list(post.entities) if index == 0 else []))
            request = functions.messages.SendMultiMediaRequest(peer=self.channel,
                multi_media=media, send_as=types.InputPeerSelf())
        elif post.photos:
            request = functions.messages.SendMediaRequest(peer=self.channel, message=post.text,
                entities=list(post.entities), media=await self.upload_photo(post.photos[0]),
                random_id=random_id, send_as=types.InputPeerSelf())
        else:
            request = functions.messages.SendMessageRequest(peer=self.channel, message=post.text,
                entities=list(post.entities), random_id=random_id, send_as=types.InputPeerSelf())
        result = await self.client(request)
        updates = getattr(result, 'updates', [])
        mapping = {update.random_id: update.id for update in updates if isinstance(update, types.UpdateMessageID)}
        if all(value in mapping for value in ids):
            return [mapping[value] for value in ids] if len(ids) > 1 else mapping[random_id]
        if len(ids) > 1:
            raise PostError('Telegram accepted an album without returning every message ID; inspect it before recovery.')
        candidates = [update.message for update in updates
                      if isinstance(update, types.UpdateNewChannelMessage)
                      and utils.get_peer_id(update.message.peer_id) == self.chat_id
                      and update.message.from_id
                      and utils.get_peer_id(update.message.from_id) == self.account_id
                      and update.message.message == post.text]
        if len(candidates) == 1:
            return candidates[0].id
        raise PostError('Telegram accepted a send without returning its message ID; inspect the channel before recovery.')

    async def edit(self, post, message_id, message_ids=None):
        self.validate(post)
        ids = message_ids or [message_id]
        if len(ids) != max(1, len(post.photos)):
            raise PostError('Changing an album size requires a separate publication; existing messages were kept.')
        previous_messages = []
        for current in ids:
            previous = await self.client.get_messages(self.channel, ids=current)
            if previous is None or not previous.from_id or utils.get_peer_id(previous.from_id) != self.account_id:
                raise PostError('An existing message is missing or was not authored by the configured personal account.')
            previous_messages.append(previous)
        if not post.photos and any(isinstance(getattr(previous, 'media', None), types.MessageMediaPhoto)
                                   for previous in previous_messages):
            raise PostError('Removing a published photo requires a separate publication; the existing photo was kept.')
        for index, current in enumerate(ids):
            media = await self.upload_photo(post.photos[index]) if post.photos else None
            request = functions.messages.EditMessageRequest(peer=self.channel, id=current,
                message=post.text if index == 0 else '', media=media,
                entities=list(post.entities) if index == 0 else [])
            try:
                await self.client(request)
            except errors.MessageNotModifiedError:
                pass
        return ids if len(ids) > 1 else message_id


async def deliver(posts, store, sender, namespace, guard=None):
    if not posts:
        return []
    binding = destination_binding(sender.state_key, sender.account_id, sender.chat_id)
    destination = store.data['destinations'].setdefault(namespace, {'binding': binding, 'posts': {}})
    if (set(destination) != {'binding', 'posts'} or
            not isinstance(destination.get('binding'), str) or
            not hmac.compare_digest(destination['binding'], binding)):
        raise PostError('The channel/account differs from recorded publication state; refusing to republish.')
    records = destination['posts']
    result = []
    for post in sorted(posts, key=lambda p: p.path):
        old = records.get(post.id)
        if old and old.get('status') == 'pending':
            raise PostError(f'{post.id}: a previous delivery has an unknown outcome. See docs/recovery.md.')
        if old and (old.get('status') != 'sent' or not isinstance(old.get('message_id'), int)
                    or old['message_id'] < 1 or not isinstance(old.get('sha256'), str)):
            raise PostError(f'{post.id}: the stored publication record is corrupt.')
        old_ids = old.get('message_ids', [old['message_id']]) if old else []
        old_count = old.get('photo_count', 0) if old else 0
        if old and (not isinstance(old_count, int) or not 0 <= old_count <= 10
                    or not isinstance(old_ids, list) or len(old_ids) != max(1, old_count)
                    or any(not isinstance(value, int) or value < 1 for value in old_ids)
                    or len(set(old_ids)) != len(old_ids) or old_ids[0] != old['message_id']):
            raise PostError(f'{post.id}: the stored photo/message bindings are corrupt.')
        if old and old['sha256'] == post.digest:
            result.append((post.id, 'unchanged', old['message_id']))
            continue
        if old and old_count != len(post.photos) and not (old_count == 0 and len(post.photos) == 1):
            raise PostError(f'{post.id}: removing photos or changing album size requires a separate publication; existing messages were kept.')
        sender.validate(post)
        if guard:
            guard()
        random_id = int(state_digest(sender.state_key, 'send-v2', binding, namespace, post.id)[:16], 16) & ((1 << 63) - 1)
        records[post.id] = {'status': 'pending', 'sha256': post.digest,
                            'message_id': old['message_id'] if old else None, 'message_ids': old_ids,
                            'photo_count': len(post.photos), 'random_id': random_id,
                            'random_ids': request_ids(sender.state_key, random_id, len(post.photos))}
        store.save()  # Persist intent before contacting Telegram.
        if old:
            options = {'message_ids': old_ids} if len(old_ids) > 1 else {}
            delivered = await sender.edit(post, old['message_id'], **options)
            action = 'edited'
        else:
            delivered = await sender.send(post, random_id)
            action = 'published'
        message_ids = [delivered] if isinstance(delivered, int) else delivered
        if (not isinstance(message_ids, list) or len(message_ids) != max(1, len(post.photos))
                or any(not isinstance(value, int) or value < 1 for value in message_ids)
                or len(set(message_ids)) != len(message_ids)):
            raise PostError('Telegram did not return a complete, valid message binding; inspect the destination before recovery.')
        message_id = message_ids[0]
        records[post.id].update(status='sent', message_id=message_id, message_ids=message_ids)
        store.save()
        result.append((post.id, action, message_id))
    return result
