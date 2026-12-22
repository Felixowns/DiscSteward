"""Read a DVD's VIDEO_TS navigation from a drive or image without mounting it.

DVD-Video discs carry an ISO 9660 bridge filesystem, and their IFO/BUP files are
never encrypted, so a plain read of /dev/sr0 (or an .iso file) is enough. This
avoids mount permissions and works from a background service. Nothing is ever
written to the disc and no VOB contents are read.
"""
from __future__ import annotations
from contextlib import contextmanager
import os
from pathlib import Path
import stat
import tempfile

SECTOR = 2048


class DVDImageError(ValueError): pass


def is_image(path) -> bool:
    """True for an optical drive node or an .iso file."""
    path = Path(path)
    try: mode = path.stat().st_mode
    except OSError: return False
    return stat.S_ISBLK(mode) or (stat.S_ISREG(mode) and path.suffix.lower() == '.iso')


def _open(path):
    """Open for reading, without pulling an open tray shut on an empty drive.

    A normal open of /dev/srN closes the tray. That would snatch the disc away
    from someone loading it while disc watch is polling, so ask the drive first.
    """
    if stat.S_ISBLK(os.stat(path).st_mode):
        import fcntl
        CDROM_DRIVE_STATUS, CURRENT_SLOT, DISC_OK = 0x5326, 0x7fffffff, 4
        handle = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            if fcntl.ioctl(handle, CDROM_DRIVE_STATUS, CURRENT_SLOT) != DISC_OK:
                raise DVDImageError(f'no disc in {path}')
        finally: os.close(handle)
    return open(path, 'rb')


def _read(stream, sector, size):
    stream.seek(sector * SECTOR)
    data = stream.read(size)
    if len(data) != size: raise DVDImageError('short read from disc')
    return data


def _entries(data):
    """Yield (name, first sector, size, is directory) from a directory extent."""
    position = 0
    while position < len(data):
        length = data[position]
        if not length:  # Records never cross a sector; skip the padding.
            position = (position // SECTOR + 1) * SECTOR
            continue
        record = data[position:position + length]
        if length < 34 or len(record) != length: raise DVDImageError('invalid directory record')
        name = record[33:33 + record[32]]
        if name not in (b'\x00', b'\x01'):
            yield (name.decode('ascii', 'replace').split(';')[0].rstrip('.'),
                   int.from_bytes(record[2:6], 'little'), int.from_bytes(record[10:14], 'little'),
                   bool(record[25] & 2))
        position += length


def _volume(stream):
    header = _read(stream, 16, SECTOR)
    if header[:6] != b'\x01CD001': raise DVDImageError('no ISO 9660 volume')
    label = header[40:72].decode('ascii', 'replace').strip(' \x00')
    root = header[156:190]
    return label, int.from_bytes(root[2:6], 'little'), int.from_bytes(root[10:14], 'little')


def _directory(stream, sector, size):
    if size > 4 * 1024 * 1024: raise DVDImageError('directory exceeds size limit')
    return list(_entries(_read(stream, sector, size)))


def volume_label(path) -> str:
    """The disc's volume label, or '' when there is no readable disc."""
    try:
        with _open(path) as stream: return _volume(stream)[0]
    except (OSError, ValueError): return ''


def extract_navigation(path, destination) -> Path:
    """Write destination/VIDEO_TS with real IFO/BUP files and empty-but-sized VOBs.

    The VOBs are sparse placeholders: TheDiscDb's hash and the scanner only need
    their names and sizes.
    """
    target = Path(destination) / 'VIDEO_TS'
    with _open(path) as stream:
        _, sector, size = _volume(stream)
        folder = next((e for e in _directory(stream, sector, size)
                       if e[3] and e[0].upper() == 'VIDEO_TS'), None)
        if not folder: raise DVDImageError('no VIDEO_TS folder on this disc')
        target.mkdir(parents=True)
        for name, first, length, is_directory in _directory(stream, folder[1], folder[2]):
            name = name.upper()
            if is_directory: continue
            if '/' in name or name in ('', '.', '..'): raise DVDImageError('invalid file name on disc')
            with open(target / name, 'xb') as output:
                if name.endswith(('.IFO', '.BUP')):
                    if length > 32 * 1024 * 1024: raise DVDImageError('IFO exceeds size limit')
                    output.write(_read(stream, first, length))
                else: os.truncate(output.fileno(), length)
    return target


@contextmanager
def navigation(source):
    """Yield a folder to scan: a snapshot for a drive or image, else the folder itself."""
    if not is_image(source):
        yield Path(source)
        return
    with tempfile.TemporaryDirectory(prefix='discsteward-') as folder:
        yield extract_navigation(source, folder).parent
