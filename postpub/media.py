"""Read photo data from the same Git tree as the Markdown, never from the network."""
from dataclasses import dataclass
import hashlib
import io
from pathlib import PurePosixPath
import posixpath
import subprocess
from urllib.parse import unquote, urlsplit

from PIL import Image, UnidentifiedImageError

from .errors import PostError

MAX_PHOTO_BYTES = 10_000_000


@dataclass(frozen=True)
class Photo:
    path: str
    alt: str
    data: bytes
    extension: str

    @property
    def digest(self):
        return hashlib.sha256(self.data).hexdigest()


def photo_path(post_path, reference):
    url = urlsplit(reference)
    if url.scheme or url.netloc or url.query or url.fragment or '\\' in reference:
        raise PostError('Photos must use repository file paths, not URLs.')
    decoded = unquote(reference)
    if '\\' in decoded or '\x00' in decoded:
        raise PostError('Invalid photo path.')
    if decoded.startswith('/'):
        path = posixpath.normpath(posixpath.join('media', decoded.lstrip('/')))
        if not path.startswith('media/'):
            raise PostError('A photo path starting with / must stay inside media/.')
    else:
        path = posixpath.normpath(posixpath.join(posixpath.dirname(post_path), decoded))
    if path.startswith(('/', '../')) or path == '..' or '.git' in PurePosixPath(path).parts:
        raise PostError('Photo paths must stay inside the repository, outside Git metadata.')
    if PurePosixPath(path).suffix.lower() not in {'.jpg', '.jpeg', '.png'}:
        raise PostError('Photos must be JPEG or PNG files.')
    return path


def load_photo(root, ref, post_path, reference, alt):
    path = photo_path(post_path, reference)
    if root is None:
        raise PostError('Loading photos requires the repository root.')
    if ref:
        def git(*args):
            return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.DEVNULL)
        entry = git('ls-tree', '-z', ref, '--', path).split(b'\0')[0]
        if not entry:
            raise PostError('A referenced photo is missing from the source commit.')
        metadata, name = entry.split(b'\t', 1)
        mode, kind, oid = metadata.split()
        if mode != b'100644' or kind != b'blob' or name.decode() != path:
            raise PostError('Photos in Git must be regular, non-executable files, never symlinks.')
        if int(git('cat-file', '-s', oid.decode())) > MAX_PHOTO_BYTES:
            raise PostError('A photo exceeds the 10 MB limit.')
        data = git('cat-file', 'blob', oid.decode())
    else:
        file = root / path
        current = root
        for part in PurePosixPath(path).parts:
            current /= part
            if current.is_symlink():
                raise PostError('Photo paths must not contain symlinks.')
        if not file.is_file() or not file.resolve().is_relative_to(root.resolve()):
            raise PostError('A referenced photo is missing or outside the repository.')
        with file.open('rb') as stream:
            data = stream.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise PostError('A photo exceeds the 10 MB limit.')
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in {'JPEG', 'PNG'} or getattr(image, 'is_animated', False):
                raise PostError('Only static JPEG and PNG photos are supported.')
            width, height = image.size
            if width + height > 10000 or max(width, height) > 20 * min(width, height):
                raise PostError('Photo dimensions must total at most 10000 pixels, with aspect ratio at most 20:1.')
            extension = 'jpg' if image.format == 'JPEG' else 'png'
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
    except PostError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise PostError('A photo is corrupt or unsupported.') from None
    return Photo(path, alt, data, extension)
