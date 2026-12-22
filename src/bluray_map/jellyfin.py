"""Sort one ripped film and its extras into Jellyfin's movie folder layout.

    Movie (Year)/Movie (Year).mkv
    Movie (Year)/deleted scenes/Some Scene.mkv

Works from the MKV files alone, so it also handles rips made in MakeMKV's own
window. Files are only moved, never overwritten or deleted, and every move is
logged so it can be undone. A plan that is not certain is not applied.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
from .filmlookup import clean_title, edition_titles, identify_film, named_rows
from .manual import move_file_no_replace
from .ripmatch import duration_details

# MakeMKV names: title_t00.mkv, Elf-KB1_t00.mkv, Elf_t00.mkv
RIP_NAME = re.compile(r'^(?P<prefix>.*?)(?:-[A-Z]{1,2}\d{1,3})?_t(?P<number>\d{2,3})\.mkv$')
FOLDERS = ['extras', 'behind the scenes', 'deleted scenes', 'featurettes', 'interviews', 'scenes',
           'shorts', 'trailers', 'clips', 'other']
OWN_FILES = {'prepared-disc.json', 'DiscSteward-MakeMKV.log'}  # Written by an automated rip.
STATE = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'discsteward'


@dataclass
class Rip:
    path: Path
    number: int
    seconds: float
    size: int
    folder: str = 'extras'   # '' means the film itself
    name: str = ''
    why: str = ''
    joined: bool = False


@dataclass
class Plan:
    source: Path
    rips: list[Rip]
    title: str = ''
    year: int | None = None
    evidence: str = ''
    offline: bool = False    # The lookup failed, so trying again later may work.
    problems: list[str] = field(default_factory=list)

    @property
    def certain(self): return not self.problems

    @property
    def folder_name(self): return f'{safe_name(self.title)} ({self.year})'


def safe_name(value) -> str:
    """Keep names valid on NTFS drives too; 'A: B' reads best as 'A - B'."""
    text = re.sub(r'\s*:\s*', ' - ', str(value))
    text = re.sub(r'[<>"/\\|?*\x00-\x1f]+', ' ', text)
    return re.sub(r'\s+', ' ', text).strip().rstrip('. ')


def length(seconds) -> str:
    return f'{round(seconds / 60)} min' if seconds >= 60 else f'{round(seconds)} sec'


def rip_groups(root) -> dict[tuple[Path, str], list[Path]]:
    """MakeMKV output in the root (grouped by disc) or in its direct subfolders.

    Finished library folders contain no *_tNN.mkv names, so they never match.
    """
    root = Path(root); groups = {}
    for folder in [root] + sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith('.')):
        try: files = sorted(p for p in folder.iterdir() if p.is_file() and RIP_NAME.match(p.name))
        except OSError: continue
        for file in files:
            key = RIP_NAME.match(file.name)['prefix'] if folder == root else ''
            groups.setdefault((folder, key), []).append(file)
    return groups


def _title_tag(ffprobe, path) -> str:
    """MakeMKV stores the disc's own title in each MKV."""
    try:
        result = subprocess.run([ffprobe, '-v', 'error', '-show_entries', 'format_tags=title', '-of', 'json',
                                 str(path)], capture_output=True, text=True, timeout=90)
        return json.loads(result.stdout).get('format', {}).get('tags', {}).get('title', '')
    except (OSError, ValueError, subprocess.TimeoutExpired): return ''


def find_joined(rips) -> dict[int, list[Rip]]:
    """Find "play all" titles: a neighbouring run of other titles, end to end.

    Both the running time and the byte size must add up, so a film is not mistaken
    for a collection of its extras.
    """
    ordered = sorted(rips, key=lambda r: r.number); joined = {}
    for whole in ordered:
        others = [r for r in ordered if r is not whole]
        for start in range(len(others)):
            seconds = size = 0
            for end in range(start, len(others)):
                seconds += others[end].seconds; size += others[end].size
                parts = end - start + 1
                if seconds > whole.seconds + parts: break
                if (parts > 1 and abs(seconds - whole.seconds) <= 0.5 * parts
                        and abs(size - whole.size) <= whole.size * 0.001):
                    joined[whole.number] = others[start:end + 1]
    return joined


def folder_for(kind, title) -> str:
    kind = str(kind).replace(' ', '').casefold(); text = title.casefold()
    if kind == 'deletedscene' or 'deleted scene' in text: return 'deleted scenes'
    if kind == 'trailer' or re.search(r'\b(trailer|teaser|tv spot)', text): return 'trailers'
    if kind == 'short': return 'shorts'
    if 'interview' in text: return 'interviews'
    if re.search(r'behind the scenes|\bmaking\b|\bmade\b|featurette', text): return 'behind the scenes'
    return 'extras'


def name_from_database(rips, rows, source, tolerance, shortest=0) -> int:
    """Name extras whose running time matches exactly one database title, both ways."""
    count = 0
    unique = {(r['title'], r['type'], r['seconds']): r for r in rows if r['type'] != 'Episode'}.values()
    for rip in rips:
        if rip.name or not rip.folder or rip.joined or rip.seconds < shortest: continue
        near = [r for r in unique if abs(r['seconds'] - rip.seconds) <= tolerance]
        if len({r['title'] for r in near}) != 1 or near[0]['type'] == 'MainMovie': continue
        rivals = [r for r in rips if r is not rip and abs(r.seconds - rip.seconds) <= 2 * tolerance]
        if rivals: continue
        rip.name = safe_name(near[0]['title']); rip.folder = folder_for(near[0]['type'], near[0]['title'])
        rip.why = f'{source}, same running time'; count += 1
    return count


def exact_record(record, rips) -> bool:
    """Is this exact-disc record really about these files? Most lengths must agree."""
    rows = named_rows((record or {}).get('titles'))
    if not rows: return False
    main = max(rips, key=lambda r: r.seconds)
    hits = sum(any(abs(r['seconds'] - rip.seconds) <= 1.5 for r in rows) for rip in rips)
    return hits * 2 >= min(len(rips), len(rows)) and any(abs(r['seconds'] - main.seconds) <= 1.5 for r in rows)


def make_plan(source, files, ffprobe='ffprobe', records=(), label='', online=True) -> Plan:
    """Decide what each file is. records: exact TheDiscDb matches; label: folder or disc name."""
    source = Path(source); rips = []; unreadable = []
    for number, path in enumerate(sorted(files)):
        seconds = duration_details(ffprobe, path)['duration_seconds']
        match = RIP_NAME.match(path.name)
        if seconds is None: unreadable.append(path.name); continue
        rips.append(Rip(path, int(match['number']) if match else number, seconds, path.stat().st_size))
    plan = Plan(source, rips)
    if unreadable: plan.problems.append('Could not read: ' + ', '.join(unreadable))
    if not rips:
        plan.problems.append('No readable MKV files.'); return plan

    joined = find_joined(rips)
    for rip in rips:
        if rip.number in joined:
            rip.joined = True; rip.name = f'Play All ({length(rip.seconds)})'
            rip.why = 'joined copy of ' + ' + '.join(p.path.name for p in joined[rip.number])
    singles = [r for r in rips if not r.joined]
    main = max(singles, key=lambda r: r.seconds)
    close = [r for r in singles if r.seconds >= main.seconds * 0.9]
    main.folder = ''; main.why = 'longest title that is not a joined copy'
    if len(close) > 2:
        plan.problems.append(f'{len(close)} titles are about the same length, so this looks like a TV disc. '
                             'Use the episode tools instead.')
    elif len(close) == 2 and main.number != min(r.number for r in close):
        plan.problems.append('Two titles are about as long as each other: '
                             + ' and '.join(r.path.name for r in close) + '. Choose which one is the film.')

    record = next((r for r in records if exact_record(r, rips)), None)
    tag = _title_tag(ffprobe, main.path)
    prefix = (RIP_NAME.match(main.path.name) or {'prefix': ''})['prefix']
    titles = list(dict.fromkeys(filter(None, map(clean_title, (
        (record or {}).get('series'), tag, prefix, label)))))
    plan.title = titles[0].title() if titles and titles[0].isupper() else (titles[0] if titles else '')
    film = None; candidates = []
    if online and not plan.problems:
        try: film, candidates = identify_film(titles, main.seconds)
        except (OSError, ValueError, KeyError) as error:
            plan.offline = True; plan.problems.append(f'Film lookup failed: {error}')
    if film:
        plan.title, plan.year = film['title'], film['year']
        plan.evidence = f"title and running time match {film['url']}"
    elif not plan.problems:
        options = '; '.join(f"{c['title']} ({c['year']}, {c['minutes'][0]:.0f} min)" for c in candidates[:5])
        plan.problems.append(f'Could not be sure which film "{plan.title or source.name}" is '
                             f'({length(main.seconds)}).' + (f' Possible: {options}.' if options else ''))
    if record: name_from_database(rips, named_rows(record['titles']), 'TheDiscDb, this exact disc', 1.5)
    if film and online:
        try: name_from_database(rips, edition_titles(film), 'TheDiscDb, another edition', 1, 180)  # Short clips match by chance.
        except (OSError, ValueError, KeyError): pass  # Names are a bonus; numbering still works.
    number = 0
    for rip in sorted(rips, key=lambda r: r.number):
        if rip.folder and not rip.name:
            number += 1; rip.name = f'Extra {number} ({length(rip.seconds)})'; rip.why = 'no name on the disc'
    return plan


def targets(plan, library) -> list[tuple[Path, Path]]:
    """Every move, or ValueError if the plan cannot be applied safely."""
    if not safe_name(plan.title) or not plan.year: raise ValueError('A title and year are needed first.')
    if sum(not r.folder for r in plan.rips) != 1: raise ValueError('Exactly one file must be the film.')
    home = Path(library) / plan.folder_name
    if home.exists(): raise ValueError(f'"{plan.folder_name}" is already in the library, so nothing was moved.')
    moves = []; used = set()
    for rip in plan.rips:
        if rip.folder and rip.folder not in FOLDERS: raise ValueError(f'Unknown folder: {rip.folder}')
        name = safe_name(rip.name) if rip.folder else plan.folder_name
        if not name: raise ValueError(f'{rip.path.name} needs a name.')
        target = home / rip.folder / f'{name}.mkv'; copy = 2
        while str(target).casefold() in used:
            target = home / rip.folder / f'{name} ({copy}).mkv'; copy += 1
        used.add(str(target).casefold()); moves.append((rip.path, target))
    return moves


def apply_plan(plan, library, journal=None) -> list[tuple[Path, Path]]:
    """Move the files, undoing everything if any single move fails."""
    moves = targets(plan, library); done = []
    journal = Path(journal or STATE / 'moves.jsonl'); journal.parent.mkdir(parents=True, exist_ok=True)
    record = {'time': datetime.now().isoformat(timespec='seconds'), 'film': plan.folder_name,
              'moves': [[str(a), str(b)] for a, b in moves]}
    # Written before moving, so an interrupted run can still be undone.
    with journal.open('a', encoding='utf-8') as stream: stream.write(json.dumps(record, ensure_ascii=False) + '\n')
    try:
        for source, target in moves:
            move_file_no_replace(source, target); done.append((source, target))
    except (OSError, ValueError):
        for source, target in reversed(done): move_file_no_replace(target, source)
        _remove_empty(Path(library) / plan.folder_name)
        raise
    if plan.source.resolve() != Path(library).resolve():
        left = list(plan.source.iterdir())
        if left and all(p.name in OWN_FILES for p in left):
            for path in left: path.unlink()
        _remove_empty(plan.source)
    return moves


def _remove_empty(folder):
    """Remove a folder tree only where it holds nothing at all."""
    for path, _, _ in os.walk(folder, topdown=False):
        try: os.rmdir(path)
        except OSError: pass


def undo_last(journal=None) -> tuple[str, list[Path]]:
    """Put the most recently sorted film's files back where MakeMKV left them."""
    journal = Path(journal or STATE / 'moves.jsonl')
    lines = journal.read_text(encoding='utf-8').splitlines() if journal.exists() else []
    if not lines: raise ValueError('Nothing to undo.')
    record = json.loads(lines[-1]); restored = []
    for source, target in reversed(record['moves']):
        if Path(target).is_file() and not Path(source).exists():
            move_file_no_replace(target, source); restored.append(Path(source))
    home = Path(record['moves'][0][1])
    _remove_empty(next(p for p in home.parents if p.name == record['film']))
    journal.write_text(''.join(line + '\n' for line in lines[:-1]), encoding='utf-8')
    return record['film'], restored


def describe(plan) -> str:
    head = plan.folder_name if plan.year else (plan.title or plan.source.name)
    lines = [head + (f' - {plan.evidence}' if plan.evidence else '')]
    for rip in sorted(plan.rips, key=lambda r: (bool(r.folder), r.folder, r.number)):
        where = f'{rip.folder}/{rip.name}' if rip.folder else 'THE FILM'
        lines.append(f'  {rip.path.name} ({length(rip.seconds)}) -> {where}  [{rip.why}]')
    return '\n'.join(lines + [f'  ! {p}' for p in plan.problems])
