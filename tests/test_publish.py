import copy
from dataclasses import replace
import json
import unittest

from postpub.core import PostError
from postpub.github import GitHub, preview_context
from postpub.publish import deliver, destination_binding
from test_core import post
from test_media import photo


class Store:
    def __init__(self):
        self.data = {'version': 2, 'destinations': {}}
        self.saved = copy.deepcopy(self.data)
        self.saves = 0
        self.fail_on = None

    def save(self):
        self.saves += 1
        if self.saves == self.fail_on:
            raise OSError('Simulated lost state write')
        self.saved = copy.deepcopy(self.data)


class Sender:
    chat_id = -1001234567890
    account_id = 123
    state_key = bytes.fromhex('a' * 64)

    def __init__(self, store):
        self.calls, self.store = [], store

    def validate(self, candidate):
        pass

    async def send(self, candidate, random_id):
        records = self.store.saved['destinations']['release']['posts']
        assert records[candidate.id]['status'] == 'pending'
        self.calls.append(('send', candidate.id, random_id))
        return 100

    async def edit(self, candidate, message_id):
        self.calls.append(('edit', candidate.id, message_id))
        return message_id


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_caption_is_refused_before_an_intent_write(self):
        store = Store()
        sender = Sender(store)
        def validate(candidate):
            raise PostError('Caption exceeds the current account limit')
        sender.validate = validate
        with self.assertRaises(PostError):
            await deliver([replace(post(), photos=(photo(),))], store, sender, 'release')
        self.assertEqual((store.saves, sender.calls), (0, []))
        self.assertEqual(store.saved['destinations'], {})

    async def test_album_saves_all_ids_skips_repeated_send_and_edits_same_messages(self):
        class AlbumSender(Sender):
            async def send(self, candidate, random_id):
                await super().send(candidate, random_id)
                return [100, 101]

            async def edit(self, candidate, message_id, message_ids=None):
                self.calls.append(('edit', candidate.id, message_ids))
                return message_ids

        store = Store()
        sender = AlbumSender(store)
        first = replace(post(), photos=(photo(), photo('blue')))
        await deliver([first], store, sender, 'release')
        saved = store.saved['destinations']['release']['posts'][first.id]
        self.assertEqual(saved['message_ids'], [100, 101])
        self.assertEqual(saved['photo_count'], 2)
        self.assertEqual(len(set(saved['random_ids'])), 2)
        await deliver([first], store, sender, 'release')
        await deliver([replace(first, photos=(photo('green'), photo('blue')))], store, sender, 'release')
        self.assertEqual([call[0] for call in sender.calls], ['send', 'edit'])
        self.assertEqual(sender.calls[1][2], [100, 101])

    async def test_incomplete_album_receipt_stays_pending_without_retry(self):
        store = Store()
        sender = Sender(store)  # Simulates receiving just one ID for a two-photo album.
        candidate = replace(post(), photos=(photo(), photo('blue')))
        with self.assertRaises(PostError):
            await deliver([candidate], store, sender, 'release')
        self.assertEqual(store.saved['destinations']['release']['posts'][candidate.id]['status'], 'pending')
        store.data = copy.deepcopy(store.saved)
        with self.assertRaises(PostError):
            await deliver([candidate], store, sender, 'release')
        self.assertEqual(len(sender.calls), 1)

    async def test_photo_removal_is_refused_before_an_intent_write(self):
        store = Store()
        sender = Sender(store)
        await deliver([replace(post(), photos=(photo(),))], store, sender, 'release')
        saves = store.saves
        with self.assertRaises(PostError):
            await deliver([post()], store, sender, 'release')
        self.assertEqual(store.saves, saves)
        self.assertEqual(len(sender.calls), 1)

    async def test_text_can_become_a_single_photo_with_the_same_message_id(self):
        store = Store()
        sender = Sender(store)
        await deliver([post()], store, sender, 'release')
        await deliver([replace(post(), photos=(photo(),))], store, sender, 'release')
        self.assertEqual([call[0] for call in sender.calls], ['send', 'edit'])
        record = store.saved['destinations']['release']['posts']['hello']
        self.assertEqual((record['message_ids'], record['photo_count']), ([100], 1))

    async def test_repeated_runs_skip_and_edits_reuse_message_id(self):
        store = Store()
        sender = Sender(store)
        first = post(status='published')
        await deliver([first], store, sender, 'release')
        await deliver([first], store, sender, 'release')
        await deliver([post('Changed', status='published')], store, sender, 'release')
        self.assertEqual([c[0] for c in sender.calls], ['send', 'edit'])
        self.assertEqual(sender.calls[1][2], 100)

    async def test_lost_commit_after_send_does_not_cause_duplicate(self):
        store = Store()
        store.fail_on = 2
        sender = Sender(store)
        first = post(status='published')
        with self.assertRaises(OSError):
            await deliver([first], store, sender, 'release')
        store.data = copy.deepcopy(store.saved)  # Simulate the next CI run.
        with self.assertRaises(PostError):
            await deliver([first], store, sender, 'release')
        self.assertEqual(len(sender.calls), 1)

    async def test_failed_intent_save_sends_nothing(self):
        store = Store()
        store.fail_on = 1
        sender = Sender(store)
        with self.assertRaises(OSError):
            await deliver([post()], store, sender, 'release')
        self.assertEqual(sender.calls, [])

    async def test_channel_change_is_not_treated_as_new_destination(self):
        store = Store()
        sender = Sender(store)
        await deliver([post()], store, sender, 'release')
        sender.chat_id -= 1
        with self.assertRaises(PostError):
            await deliver([post()], store, sender, 'release')
        self.assertEqual(len(sender.calls), 1)

    async def test_account_or_key_change_refuses_existing_destination(self):
        for attribute, value in [('account_id', 999), ('state_key', b'b' * 32)]:
            with self.subTest(attribute=attribute):
                store = Store()
                sender = Sender(store)
                await deliver([post()], store, sender, 'release')
                setattr(sender, attribute, value)
                with self.assertRaises(PostError):
                    await deliver([post()], store, sender, 'release')
                self.assertEqual(len(sender.calls), 1)

    async def test_public_state_contains_only_opaque_destination_binding(self):
        store = Store()
        sender = Sender(store)
        await deliver([post()], store, sender, 'release')
        destination = store.saved['destinations']['release']
        self.assertEqual(set(destination), {'binding', 'posts'})
        self.assertEqual(destination['binding'], destination_binding(sender.state_key, sender.account_id, sender.chat_id))
        self.assertNotIn(str(sender.chat_id), json.dumps(store.saved))
        other = Sender(Store())
        other.state_key = b'b' * 32
        await deliver([post()], other.store, other, 'release')
        self.assertNotEqual(sender.calls[0][2], other.calls[0][2])

    async def test_migrated_sent_record_needs_no_random_id_and_is_skipped(self):
        store = Store()
        sender = Sender(store)
        first = post(status='published')
        store.data['destinations']['release'] = {
            'binding': destination_binding(sender.state_key, sender.account_id, sender.chat_id),
            'posts': {first.id: {'status': 'sent', 'sha256': first.digest, 'message_id': 3}}}
        self.assertEqual(await deliver([first], store, sender, 'release'), [(first.id, 'unchanged', 3)])
        self.assertEqual((store.saves, sender.calls), (0, []))

    async def test_stale_guard_stops_before_intent_or_delivery(self):
        store = Store()
        sender = Sender(store)
        def guard():
            raise PostError('Stale PR')
        with self.assertRaises(PostError):
            await deliver([post()], store, sender, 'release', guard)
        self.assertEqual((store.saves, len(sender.calls)), (0, 0))


class PreviewBindingTests(unittest.TestCase):
    def test_run_must_be_successful_pull_request(self):
        with self.assertRaises(PostError):
            preview_context(None, {'workflow_run': {'event': 'push', 'conclusion': 'success'}})

    def test_current_pr_and_same_repository_are_verified(self):
        api = GitHub(repository='itzephir/itzephir-pub', token='test')
        pull = {'state': 'open', 'base': {'ref': 'main'},
                'head': {'sha': 'a' * 40, 'repo': {'full_name': 'itzephir/itzephir-pub'}}}
        api.request = lambda *args: pull
        self.assertEqual(api.verified_pr(1, 'a' * 40), pull)
        with self.assertRaises(PostError):
            api.verified_pr(1, 'b' * 40)
        pull['head']['repo']['full_name'] = 'someone/fork'
        with self.assertRaises(PostError):
            api.verified_pr(1, 'a' * 40)


if __name__ == '__main__':
    unittest.main()
