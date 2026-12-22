import errno
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from bluray_map import autosort, automation, dvdimage, filmlookup, jellyfin
from bluray_map.jellyfin import Rip


def film(title, year, minutes): return {'title': title, 'year': year, 'minutes': [minutes], 'url': f'wd/{title}{year}'}


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.root = Path(folder.name); self.library = self.root / 'library'; self.library.mkdir()
        self.journal = self.root / 'moves.jsonl'; self.lengths = {}

    def rip(self, lengths, folder='DISC', prefix='SOME FILM-A1'):
        """lengths: seconds per title; the size is proportional to the length."""
        source = self.root / folder; source.mkdir()
        for number, seconds in enumerate(lengths):
            path = source / f'{prefix}_t{number:02}.mkv'
            path.write_bytes(b'x' * int(seconds * 10)); self.lengths[path.name] = seconds
        return source

    def plan(self, source, found=(), editions=(), records=(), tag='SOME FILM'):
        with patch.object(jellyfin, 'duration_details', lambda _, p: {'duration_seconds': self.lengths[p.name]}), \
             patch.object(jellyfin, '_title_tag', return_value=tag), \
             patch.object(filmlookup, 'film_candidates', return_value=list(found)), \
             patch.object(jellyfin, 'edition_titles', return_value=list(editions)):
            return jellyfin.make_plan(source, sorted(source.glob('*.mkv')), records=records)


class PlanTests(Case):
    def test_play_all_is_not_the_film(self):
        source = self.rip([2970, 1516, 1454, 746])
        plan = self.plan(source, [film('Some Film', 1973, 25)])
        self.assertTrue(plan.certain, plan.problems)
        self.assertEqual([r.number for r in plan.rips if not r.folder], [1])
        self.assertTrue(plan.rips[0].name.startswith('Play All'))

    def test_length_alone_does_not_make_a_play_all(self):
        rips = [Rip(Path('a'), 0, 300, 9000), Rip(Path('b'), 1, 200, 2000), Rip(Path('c'), 2, 100, 1000)]
        self.assertEqual(jellyfin.find_joined(rips), {})

    def test_remakes_are_separated_by_running_time_or_left_alone(self):
        source = self.rip([5820, 200])
        both = [film('Some Film', 1960, 80), film('Some Film', 2003, 97)]
        self.assertEqual(self.plan(source, both).year, 2003)
        self.assertFalse(self.plan(source, both + [film('Some Film', 2010, 96)]).certain)
        self.assertFalse(self.plan(source, [film('Some Film', 1960, 80)]).certain)

    def test_tv_disc_and_ambiguous_cut_are_left_alone(self):
        self.assertIn('TV disc', self.plan(self.rip([1300, 1310, 1290, 1305])).problems[0])
        self.assertFalse(self.plan(self.rip([6000, 6300], 'CUTS')).certain)

    def test_extras_named_only_by_unique_running_time(self):
        source = self.rip([5820, 200, 300, 300.5, 77, 240])
        names = [{'seconds': 200, 'title': 'Making: The Film', 'type': 'Extra'},
                 {'seconds': 300, 'title': 'Ambiguous', 'type': 'DeletedScene'},
                 {'seconds': 240, 'title': 'Theatrical Trailer', 'type': 'Trailer'},
                 {'seconds': 77, 'title': 'Too short to trust', 'type': 'Extra'}]
        plan = self.plan(source, [film('Some Film', 2003, 97)], names)
        self.assertEqual([(r.folder, r.name) for r in plan.rips[1:]], [
            ('behind the scenes', 'Making - The Film'), ('extras', 'Extra 1 (5 min)'),
            ('extras', 'Extra 2 (5 min)'), ('extras', 'Extra 3 (1 min)'), ('trailers', 'Theatrical Trailer')])

    def test_lookup_failure_is_not_a_guess(self):
        source = self.rip([5820])
        with patch.object(filmlookup, '_wikidata', side_effect=OSError('offline')), \
             patch.object(jellyfin, 'duration_details', return_value={'duration_seconds': 5820}), \
             patch.object(jellyfin, '_title_tag', return_value=''):
            self.assertFalse(jellyfin.make_plan(source, list(source.glob('*.mkv'))).certain)

    def test_titles(self):
        self.assertEqual(filmlookup.clean_title('DIE_HARD_2_DISC_1'), 'DIE HARD 2')
        self.assertEqual(filmlookup.clean_title('DVD'), '')
        self.assertEqual(filmlookup.title_key("It's the Great Pumpkin, Charlie Brown"),
                         filmlookup.title_key('ITS THE GREAT PUMPKIN CHARLIE BROWN'))
        self.assertEqual(filmlookup.title_key('A Charlie Brown Christmas'), filmlookup.title_key('CHARLIE BROWN CHRISTMAS'))
        self.assertEqual(jellyfin.safe_name('Alien: Director\'s Cut?'), "Alien - Director's Cut")


class MoveTests(Case):
    def ready(self):
        source = self.rip([5820, 200, 200])
        plan = self.plan(source, [film('Some: Film', 2003, 97)], tag='Some Film')
        plan.title, plan.year, plan.problems = 'Some: Film', 2003, []
        for rip in plan.rips[1:]: rip.name = 'Same'
        return source, plan

    def test_layout_and_undo(self):
        source, plan = self.ready(); before = sorted(p.name for p in source.iterdir())
        jellyfin.apply_plan(plan, self.library, self.journal)
        self.assertEqual(sorted(str(p.relative_to(self.library)) for p in self.library.rglob('*.mkv')), [
            'Some - Film (2003)/Some - Film (2003).mkv', 'Some - Film (2003)/extras/Same (2).mkv',
            'Some - Film (2003)/extras/Same.mkv'])
        self.assertFalse(source.exists())
        jellyfin.undo_last(self.journal)
        self.assertEqual(sorted(p.name for p in source.iterdir()), before)
        self.assertEqual(list(self.library.iterdir()), [])

    def test_existing_film_is_never_touched(self):
        source, plan = self.ready(); home = self.library / 'Some - Film (2003)'; home.mkdir()
        with self.assertRaises(ValueError): jellyfin.apply_plan(plan, self.library, self.journal)
        self.assertEqual(len(list(source.iterdir())), 3); self.assertEqual(list(home.iterdir()), [])

    def test_failed_move_puts_everything_back(self):
        source, plan = self.ready(); real = jellyfin.move_file_no_replace; calls = []
        def flaky(a, b):
            calls.append(a)
            if len(calls) == 2: raise OSError(errno.EIO, 'bad disk')
            real(a, b)
        with patch.object(jellyfin, 'move_file_no_replace', flaky), self.assertRaises(OSError):
            jellyfin.apply_plan(plan, self.library, self.journal)
        self.assertEqual(len(list(source.iterdir())), 3); self.assertEqual(list(self.library.iterdir()), [])

    def test_other_files_keep_the_rip_folder(self):
        source, plan = self.ready(); (source / 'notes.txt').write_text('mine')
        jellyfin.apply_plan(plan, self.library, self.journal)
        self.assertEqual([p.name for p in source.iterdir()], ['notes.txt'])

    def test_finished_library_is_not_a_rip(self):
        home = self.library / 'Elf (2003)'; home.mkdir(); (home / 'Elf (2003).mkv').write_bytes(b'x')
        (self.library / 'Elf-KB1_t00.mkv').write_bytes(b'x'); (self.library / 'Jaws_t00.mkv').write_bytes(b'x')
        self.assertEqual({key[1] for key in jellyfin.rip_groups(self.library)}, {'Elf', 'Jaws'})


class WatchTests(Case):
    def run_watch(self, held, ticks, offline=False):
        """Run the loop with a fake clock; return the folders it sorted."""
        self.rip([5820]); clock = [0]; sorted_ = []
        def sleep(seconds):
            clock[0] += seconds
            if clock[0] > ticks: raise KeyboardInterrupt
        plan = type('P', (), {'certain': False, 'problems': ['unsure'], 'offline': offline, 'rips': []})()
        with patch.object(autosort.time, 'monotonic', lambda: clock[0]), patch.object(autosort.time, 'sleep', sleep), \
             patch.object(autosort, 'open_files', return_value=held), patch.object(autosort, 'notify'), \
             patch.object(autosort, 'STATE', self.root / 'state'), patch('sys.stdout', io.StringIO()), \
             patch.object(autosort, 'sort_group', side_effect=lambda f, *a: sorted_.append(f.name) or plan):
            with self.assertRaises(KeyboardInterrupt): autosort.watch(self.root, self.root, 'ffprobe')
        return sorted_

    def test_waits_then_reports_once(self):
        self.assertEqual(self.run_watch(set(), 60), [])

    def test_unsure_rip_is_reported_only_once(self):
        self.assertEqual(self.run_watch(set(), 600), ['DISC'])

    def test_failed_lookup_is_retried_later(self):
        self.assertEqual(self.run_watch(set(), 1000, offline=True), ['DISC', 'DISC'])

    def test_rate_limit_is_retried_not_read_as_no_match(self):
        replies = [{'error': {'code': 'ratelimited'}}, {'query': {'search': []}}]
        with patch.object(filmlookup, '_json', side_effect=replies), patch.object(filmlookup.time, 'sleep') as sleep:
            self.assertEqual(filmlookup.film_candidates('Elf'), []); sleep.assert_called_once()
        with patch.object(filmlookup, '_json', return_value=replies[0]), patch.object(filmlookup.time, 'sleep'), \
             self.assertRaises(OSError): filmlookup.film_candidates('Elf')

    def test_undone_film_is_not_sorted_again(self):
        source = self.rip([5820]); state = self.root / 'state'
        with patch.object(autosort, 'STATE', state), patch('sys.stdout', io.StringIO()), \
             patch.object(autosort, 'undo_last', return_value=('Film', list(source.iterdir()))):
            autosort.main(['undo'])
        with patch.object(Case, 'rip', return_value=source): self.assertEqual(self.run_watch(set(), 600), [])

    def test_file_still_being_written_is_left_alone(self):
        self.assertEqual(self.run_watch({str(self.root / 'DISC/SOME FILM-A1_t00.mkv')}, 600), [])


def image(files):
    """A minimal ISO 9660 image holding VIDEO_TS."""
    def entry(name, sector, size, folder=False):
        body = bytearray(33 + len(name) + (len(name) + 1) % 2)
        body[0] = len(body); body[2:6] = struct.pack('<I', sector); body[10:14] = struct.pack('<I', size)
        body[25] = 2 if folder else 0; body[32] = len(name); body[33:33 + len(name)] = name
        return bytes(body)
    data = bytearray(2048 * 21); listing = b''
    for name, content in files.items():
        listing += entry(name.encode() + b';1', len(data) // 2048, len(content))
        data += content.ljust((len(content) + 2047) // 2048 * 2048, b'\0')
    data[2048 * 20:2048 * 20 + len(listing)] = listing
    root = entry(b'VIDEO_TS', 20, 2048, True); data[2048 * 19:2048 * 19 + len(root)] = root
    head = bytearray(2048); head[:6] = b'\x01CD001'; head[40:72] = b'SOME_FILM'.ljust(32)
    head[156:190] = entry(b'\0', 19, 2048, True)[:34]; data[2048 * 16:2048 * 17] = head
    return bytes(data)


class LinuxDiscTests(Case):
    def test_reads_navigation_without_mounting(self):
        path = self.root / 'disc.iso'; path.write_bytes(image({'VIDEO_TS.IFO': b'menu', 'VTS_01_1.VOB': b'v' * 5000}))
        self.assertEqual(dvdimage.volume_label(path), 'SOME_FILM')
        with dvdimage.navigation(path) as folder:
            self.assertEqual((folder / 'VIDEO_TS/VIDEO_TS.IFO').read_bytes(), b'menu')
            self.assertEqual((folder / 'VIDEO_TS/VTS_01_1.VOB').stat().st_size, 5000)
        self.assertFalse(folder.exists())
        path.write_bytes(b'junk'); self.assertEqual(dvdimage.volume_label(path), '')

    @unittest.skipIf(os.name == 'nt', 'Linux device names')
    def test_binds_second_drive_by_device_and_ejects_it(self):
        output = 'DRV:0,2,999,1,"A","ONE","/dev/sr0"\nDRV:1,2,999,1,"B","TWO","/dev/sr1"\n'
        done = type('R', (), {'stdout': output, 'returncode': 0, 'stderr': ''})()
        with patch.object(automation.subprocess, 'run', return_value=done) as run:
            self.assertEqual(automation.resolve_rip_drive('makemkvcon', '/dev/sr1'), 1)
            self.assertEqual(automation.eject_disc('/dev/sr1'), '/dev/sr1')
            self.assertEqual(run.call_args.args[0], ['eject', '/dev/sr1'])
            with self.assertRaises(ValueError): automation.eject_disc('/dev/sda')


if __name__ == '__main__': unittest.main()
