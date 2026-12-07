import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from PIL import Image

from postpub.core import PostError, build_bundle, load_posts, parse_post, select_posts
from postpub.media import Photo, photo_path
from test_core import post


def photo(color='red'):
    stream = io.BytesIO()
    Image.new('RGB', (16, 16), color=color).save(stream, format='PNG')
    return Photo('media/photo.png', 'Photo', stream.getvalue(), 'png')


class FormattingTests(unittest.TestCase):
    def test_underlining_and_spoilers_with_nested_styles_and_utf16_offsets(self):
        value = post('😀 ++важно++ и ||**секрет**||')
        self.assertEqual(value.text, '😀 важно и секрет')
        entities = {type(e).__name__: e for e in value.entities}
        self.assertEqual((entities['MessageEntityUnderline'].offset, entities['MessageEntityUnderline'].length), (3, 5))
        self.assertEqual((entities['MessageEntitySpoiler'].offset, entities['MessageEntitySpoiler'].length), (11, 6))
        self.assertEqual((entities['MessageEntityBold'].offset, entities['MessageEntityBold'].length), (11, 6))

    def test_markers_in_code_escaped_and_unmatched_markers_stay_literal(self):
        value = post(r'`++код++ ||тайна||` и \+\+текст\+\+ и \|\|текст\|\| и ||незакрыто')
        self.assertEqual([type(e).__name__ for e in value.entities], ['MessageEntityCode'])
        self.assertIn('++текст++', value.text)
        self.assertIn('||текст||', value.text)
        self.assertIn('||незакрыто', value.text)
        self.assertEqual(type(post('__жирный__').entities[0]).__name__, 'MessageEntityBold')

    def test_collapsed_quote_marker_is_not_published(self):
        value = post('Ввод\n\n> [!COLLAPSE]\n> 😀 ++Цитата++\n> ||Продолжение||\n\nКонец')
        self.assertNotIn('[!COLLAPSE]', value.text)
        quote = next(e for e in value.entities if type(e).__name__ == 'MessageEntityBlockquote')
        self.assertTrue(quote.collapsed)
        self.assertEqual(quote.offset, 6)
        self.assertIn('Продолжение\n\nКонец', value.text)
        ordinary = post('> Обычная цитата')
        self.assertFalse(ordinary.entities[0].collapsed)
        self.assertIn('[!COLLAPSE]', post('`[!COLLAPSE]`').text)

    def test_collapsed_quote_with_separate_paragraph_or_code(self):
        value = post('> [!COLLAPSE]\n>\n> ```python\n> print(1)\n> ```')
        self.assertEqual(value.text, 'print(1)')
        self.assertTrue(next(e for e in value.entities if type(e).__name__ == 'MessageEntityBlockquote').collapsed)


class PhotoSourceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / 'posts').mkdir()
        (self.root / 'media').mkdir()
        (self.root / 'publisher.toml').write_text('posts_dir = "posts"\nstate_branch = "telegram-state"\n')
        self.source = '---\nid: photos\nstatus: draft\n---\n![Описание](../media/photo.png)\n\n++Подпись++'
        (self.root / 'posts/photos.md').write_text(self.source)
        (self.root / 'media/photo.png').write_bytes(photo().data)

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.root), *args], stderr=subprocess.DEVNULL)

    def test_photo_caption_and_bundle_contain_exact_image_bytes(self):
        value = load_posts(self.root)['photos']
        self.assertEqual(value.text, 'Подпись')
        self.assertEqual(len(value.photos), 1)
        self.assertEqual(value.photos[0].alt, 'Описание')
        output = self.root / 'bundle'
        build_bundle({'photos': value}, output, 'preview')
        manifest = json.loads((output / 'manifest.json').read_text())
        asset = manifest['posts'][0]['photos'][0]
        self.assertEqual((output / asset['path']).read_bytes(), photo().data)
        self.assertIn(asset['path'], (output / 'preview.md').read_text())

    def test_image_only_posts_and_reference_style_images(self):
        value = parse_post('posts/photos.md', '---\nid: photos\nstatus: draft\n---\n![Описание][p]\n\n[p]: ../media/photo.png', self.root)
        self.assertEqual(value.text, '')
        self.assertEqual(len(value.photos), 1)

    def test_leading_slash_uses_media_and_relative_path_uses_post_directory(self):
        (self.root / 'posts/photo.png').write_bytes(photo('blue').data)
        for reference, expected_path, expected_data in (
                ('/photo.png', 'media/photo.png', photo().data),
                ('photo.png', 'posts/photo.png', photo('blue').data),
                ('../media/photo.png', 'media/photo.png', photo().data)):
            with self.subTest(reference=reference):
                value = parse_post('posts/photos.md', self.source.replace('../media/photo.png', reference), self.root)
                self.assertEqual(value.photos[0].path, expected_path)
                self.assertEqual(value.photos[0].data, expected_data)

    def test_nested_post_resolves_each_photo_path_from_its_own_base(self):
        folder = self.root / 'posts/series/images'
        folder.mkdir(parents=True)
        (folder / 'photo.png').write_bytes(photo('blue').data)
        source = self.source.replace('../media/photo.png', 'images/photo.png') + '\n\n![Общее фото](/photo.png)'
        (self.root / 'posts/series/entry.md').write_text(source.replace('id: photos', 'id: nested'))
        self.git('init', '-b', 'main')
        self.git('add', '.')
        self.git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-m', 'nested photos')
        (folder / 'photo.png').write_bytes(b'not an image')
        (self.root / 'media/photo.png').write_bytes(b'not an image')
        value = load_posts(self.root, 'HEAD')['nested']
        self.assertEqual([item.path for item in value.photos], ['posts/series/images/photo.png', 'media/photo.png'])
        self.assertEqual([item.data for item in value.photos], [photo('blue').data, photo().data])

    def test_changing_only_image_bytes_selects_preview_and_changes_delivery_digest(self):
        before = load_posts(self.root)
        (self.root / 'media/photo.png').write_bytes(photo('blue').data)
        after = load_posts(self.root)
        self.assertEqual(len(select_posts(after, 'preview', before)), 1)
        self.assertNotEqual(before['photos'].digest, after['photos'].digest)
        self.assertEqual(before['photos'].text, after['photos'].text)

    def test_pr_images_are_read_from_git_not_the_trusted_worktree(self):
        self.git('init', '-b', 'main')
        self.git('add', '.')
        self.git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-m', 'source')
        (self.root / 'media/photo.png').write_bytes(b'not an image')
        self.assertEqual(load_posts(self.root, 'HEAD')['photos'].photos[0].data, photo().data)

    def test_symlinked_assets_are_rejected_in_worktree_and_git(self):
        asset = self.root / 'media/photo.png'
        asset.unlink()
        asset.symlink_to(self.root / 'publisher.toml')
        with self.assertRaises(PostError):
            load_posts(self.root)
        self.git('init', '-b', 'main')
        self.git('add', '.')
        self.git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-m', 'symlink')
        with self.assertRaises(PostError):
            load_posts(self.root, 'HEAD')

    def test_external_and_escaping_photo_paths_are_rejected(self):
        for reference in ('https://example.com/photo.png', '../../secret.png', '../.env',
                          '../.git/photo.png', '/../secret.png', '/%2e%2e/secret.png',
                          '%2e%2e/%2e%2e/secret.png', '//example.com/photo.png', '../media/photo.png?x=1'):
            with self.subTest(reference=reference), self.assertRaises(PostError):
                photo_path('posts/photos.md', reference)

    def test_inline_images_corrupt_files_and_long_captions_are_rejected(self):
        for body in ('Текст ![x](../media/photo.png)', '> ![x](../media/photo.png)', '# ![x](../media/photo.png)',
                     '![x](../media/photo.png)\n\n' + 'x' * 4097,
                     '\n\n'.join(['![x](../media/photo.png)'] * 11)):
            with self.subTest(body=body[:40]), self.assertRaises(PostError):
                parse_post('posts/photos.md', '---\nid: photos\nstatus: draft\n---\n' + body, self.root)
        (self.root / 'media/photo.png').write_bytes(b'not an image')
        with self.assertRaises(PostError):
            load_posts(self.root)


    def test_premium_caption_limit_counts_rendered_unicode_characters(self):
        for caption in ('x' * 1025, 'я' * 4096, '😀' * 4096):
            with self.subTest(length=len(caption)):
                source = self.source.replace('++Подпись++', '**' + caption + '**')
                value = parse_post('posts/photos.md', source, self.root)
                self.assertEqual(value.text, caption)
                output = self.root / 'bundle'
                build_bundle({value.id: value}, output, 'preview')
                self.assertEqual((output / 'photos.txt').read_text(), caption + '\n')
        with self.assertRaises(PostError):
            parse_post('posts/photos.md', self.source.replace('++Подпись++', '😀' * 4097), self.root)


if __name__ == '__main__':
    unittest.main()
