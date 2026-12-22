"""discsteward-sort: sort MakeMKV movie rips for Jellyfin, once or as a watcher."""
from __future__ import annotations
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from .automation import optical_devices
from .discdb import lookup
from .dvdimage import navigation, volume_label
from .jellyfin import STATE, apply_plan, describe, make_plan, rip_groups, undo_last

RETRY = 600  # Seconds before asking again after a failed lookup.
SETTLE = 90  # Seconds without any change before a rip counts as finished.


def open_files() -> set[str]:
    """Files and devices held open by this user's processes."""
    found = set()
    for link in Path('/proc').glob('[0-9]*/fd/*'):
        try: found.add(os.readlink(link))
        except OSError: pass
    return found


def loaded_discs() -> list[dict]:
    """TheDiscDb records for discs in drives nothing else is using."""
    records = []; busy = open_files()
    for device in optical_devices():
        if device in busy or not volume_label(device): continue
        try:
            with navigation(device) as folder: record = lookup(folder)
        except (OSError, ValueError): continue
        if record and record.get('titles'): records.append(record)
    return records


def notify(title, text):
    if shutil.which('notify-send'):
        subprocess.run(['notify-send', '--app-name=DiscSteward', title, text], stderr=subprocess.DEVNULL, timeout=10)


def sort_group(folder, files, library, ffprobe, apply, root=None):
    plan = make_plan(folder, files, ffprobe, loaded_discs(), '' if folder == root else folder.name)
    if apply and plan.certain:
        try: apply_plan(plan, library)
        except (OSError, ValueError) as error: plan.problems.append(str(error))
    print(describe(plan), flush=True)
    return plan


def file_state(files):
    return [[f.name, f.stat().st_size, f.stat().st_mtime] for f in files]


def load_handled():
    """Rips the watcher must leave alone until their files change."""
    try: return json.loads((STATE / 'left-for-review.json').read_text())
    except (OSError, ValueError): return {}


def leave_alone(folder, prefix, files):
    handled = {k: v for k, v in load_handled().items() if Path(k.split('|')[0]).exists()}
    handled[f'{folder}|{prefix}'] = file_state(files)
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / 'left-for-review.json').write_text(json.dumps(handled))


def watch(root, library, ffprobe, interval=15, settle=SETTLE):
    """Sort each finished rip once; leave uncertain ones in place and say so."""
    print(f'Watching {root} for finished MakeMKV rips', flush=True)
    seen = {}
    while True:
        try: groups = rip_groups(root)
        except OSError: groups = {}  # The drive may be unplugged for a while.
        held = open_files() if groups else set(); handled = load_handled() if groups else {}
        for key, files in groups.items():
            name = f'{key[0]}|{key[1]}'
            try: state = file_state(files)
            except OSError: continue
            if seen.get(name, (None,))[0] != state or any(str(f) in held for f in files):
                seen[name] = (state, time.monotonic()); continue
            if handled.get(name) == state or time.monotonic() - seen[name][1] < settle: continue
            print(f'[{datetime.now():%Y-%m-%d %H:%M}] Rip finished: {key[0].name}', flush=True)
            plan = sort_group(key[0], files, library, ffprobe, True, root)
            if plan.certain: notify('Movie sorted', f'{plan.folder_name}: {len(plan.rips)} files')
            elif plan.offline: seen[name] = (state, time.monotonic() + RETRY)
            else:
                notify('Rip needs a look', f'{key[0].name}: {plan.problems[0]}')
                leave_alone(*key, files)
        time.sleep(interval)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='discsteward-sort', description=__doc__)
    parser.add_argument('--ffprobe', default='ffprobe')
    commands = parser.add_subparsers(dest='command', required=True)
    for name, text in (('plan', 'show what would happen; moves nothing'), ('sort', 'sort one rip folder if certain')):
        command = commands.add_parser(name, help=text)
        command.add_argument('folder', type=Path); command.add_argument('--library', type=Path)
        command.add_argument('--title', help='correct film title'); command.add_argument('--year', type=int)
    command = commands.add_parser('watch', help='keep sorting new rips as they finish')
    command.add_argument('folder', type=Path); command.add_argument('--library', type=Path)
    commands.add_parser('undo', help='put the last sorted film back')
    options = parser.parse_args(argv)
    if options.command == 'undo':
        try: film, restored = undo_last()
        except (OSError, ValueError) as error: parser.error(str(error))
        # Otherwise a running watcher would simply sort them again.
        for folder in {p.parent for p in restored}:
            groups = rip_groups(folder)
            for (_, prefix), files in groups.items(): leave_alone(folder, prefix, files)  # Loose in the rip root.
            leave_alone(folder, '', sorted(f for files in groups.values() for f in files))
        print(f'Put back {len(restored)} files from {film}'); return 0
    library = options.library or (options.folder if options.command == 'watch' else options.folder.resolve().parent)
    if options.command == 'watch': watch(options.folder, library, options.ffprobe)
    groups = rip_groups(options.folder); code = 0
    if not groups: parser.error('no MakeMKV files (*_t00.mkv) in that folder')
    for (folder, _), files in groups.items():
        if not options.title:
            code |= not sort_group(folder, files, library, options.ffprobe, options.command == 'sort').certain
            continue
        plan = make_plan(folder, files, options.ffprobe, online=False)
        plan.title, plan.year = options.title, options.year; plan.problems = []; plan.evidence = 'given by you'
        if options.command == 'sort':
            try: apply_plan(plan, library)
            except (OSError, ValueError) as error: plan.problems.append(str(error)); code = 1
        print(describe(plan))
    return int(code)


if __name__ == '__main__': sys.exit(main())
