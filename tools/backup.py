#!/usr/bin/env python3
"""Mirror backup of an M8 card's own work (needs only Python 3; no pym8 import).

<dest>/current/ is made to equal the card's:
    /Songs/wol            (projects, bundles with their own Samples/, loose files; minus Backup/)
    /Samples/Packs/wol    (own sample packs)
Nothing else is backed up (/Samples/lalalai, other packs are deliberately excluded).

SCOPES: --scope songs | packs | all (default all). The user usually works on one or the other:
    songs  = /Songs/wol only        (quick, the one to run before and after a song refactor)
    packs  = /Samples/Packs/wol only
    all    = both (before taking the card out, after a mixed batch)
Only the chosen scope is hashed, copied, verified and removed; the other half of current/ is left
exactly as it was. The reference check (a song using a .wav outside the backed-up set) always
knows about both folders, so a song that uses a pack sample is not falsely flagged by a songs run.

Files in current/ that are no longer on the card (inside the chosen scope) are MOVED to
<dest>/_removed/ (same relative path), never deleted. Empty _removed/ yourself when you like.

History: after every run that changes something (and on the first run) a dated snapshot
<dest>/snapshots/YYYYMMDD-HHMMSS-<scope>/ is made of hard links to current/, so unchanged files
cost no extra space and every earlier state stays browsable (the snapshot is the whole of
current/ at that moment; the suffix says which run made it). Files in current/ are only ever
replaced (temp file + rename), never rewritten in place, which keeps old snapshots intact.
Delete old snapshot folders yourself when you want the space back.

Manifests: current/MANIFEST-songs.json and current/MANIFEST-packs.json (sha256 of every file in
that scope as of its last run). A legacy current/MANIFEST.json is removed on the first run.

Dry run by default; add --apply to change anything.

    python3 tools/backup.py --card /Volumes/M8 --dest ~/Music/m8-backups [--scope songs|packs|all] [--apply] [--allow-removals]
"""
import argparse, hashlib, json, os, posixpath, re, shutil, sys, time

SCOPES = {'songs': ['/Songs/wol'], 'packs': ['/Samples/Packs/wol']}
SCOPES['all'] = SCOPES['songs'] + SCOPES['packs']
FOLDERS = SCOPES['all']
WAV_RE = re.compile(rb'[\x20-\x7e]{1,127}?\.wav', re.I)
SKIP_FILES = {'.DS_Store'}
META = ('MANIFEST.json', 'MANIFEST-songs.json', 'MANIFEST-packs.json', 'RESTORE.md')

RESTORE = """# Restoring the M8 backup

This folder is a plain copy of /Songs/wol and /Samples/Packs/wol, laid out like the card root.
With the card mounted at /Volumes/M8:

    rsync -av --progress "<this-folder>/" /Volumes/M8/

It merges back without deleting anything already on the card. Files that later disappeared
from the card are in ../_removed/ (same relative paths), and dated snapshots are in ../snapshots/.
"""


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for b in iter(lambda: fh.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def walk_files(base):
    """Relative posix paths under base; skips ._ stubs, .DS_Store, dot-dirs, Backup/ dirs."""
    out = []
    for dp, dns, fns in os.walk(base):
        dns[:] = sorted(d for d in dns if not d.startswith('.') and d.lower() != 'backup')
        for n in sorted(fns):
            if n.startswith('._') or n in SKIP_FILES:
                continue
            out.append(os.path.relpath(os.path.join(dp, n), base).replace(os.sep, '/'))
    return out


def inscope(rel, folders):
    return any(rel.startswith(f + '/') for f in folders)


def is_bundle(rel):
    p = rel.rsplit('/', 2)
    return len(p) == 3 and p[2].lower() == p[1].lower() + '.m8s'


def write_atomic(path, text):
    tmp = os.path.join(os.path.dirname(path), '.tmp-' + os.path.basename(path))
    with open(tmp, 'w') as fh:
        fh.write(text)
    os.replace(tmp, path)


def make_snapshot(cur, dest, label):
    """Hard-link clone of current/ into snapshots/<timestamp>-<label>/ (copy if linking fails)."""
    base = os.path.join(dest, 'snapshots', time.strftime('%Y%m%d-%H%M%S') + '-' + label)
    target, n = base, 1
    while os.path.exists(target):          # two runs in the same second: never reuse a folder
        n += 1
        target = f'{base}-{n}'
    linked = copied = 0
    for dp, dns, fns in os.walk(cur):
        out = os.path.join(target, os.path.relpath(dp, cur))
        os.makedirs(out, exist_ok=True)
        for n in fns:
            if n.startswith('.tmp-'):
                continue
            s_, d_ = os.path.join(dp, n), os.path.join(out, n)
            try:
                os.link(s_, d_)
                linked += 1
            except OSError:
                shutil.copy2(s_, d_)
                copied += 1
    return target, linked, copied


def refs_outside(card, rel, wanted_l):
    """.wav paths in a project that exist on the card but are not in the backup set."""
    with open(os.path.join(card, rel.lstrip('/')), 'rb') as fh:
        data = fh.read()
    out = set()
    for m in WAV_RE.finditer(data):
        t = m.group(0).decode().strip()
        if not t.startswith('/'):
            t = (posixpath.normpath(posixpath.join(posixpath.dirname(rel), t))
                 if is_bundle(rel) else '/' + t)
        if os.path.isfile(os.path.join(card, t.lstrip('/'))) and t.lower() not in wanted_l:
            out.add(t)
    return sorted(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--card', required=True)
    ap.add_argument('--dest', required=True)
    ap.add_argument('--scope', choices=['all', 'songs', 'packs'], default='all',
                    help='what to back up this run (default all)')
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--allow-removals', action='store_true',
                    help='permit moving more than 25%% of the scope to _removed/')
    a = ap.parse_args(argv)

    card, dest = os.path.expanduser(a.card), os.path.expanduser(a.dest)
    cur, removed = os.path.join(dest, 'current'), os.path.join(dest, '_removed')
    folders = SCOPES[a.scope]
    if not os.path.isdir(os.path.join(card, 'Songs')):
        sys.exit(f'REFUSING: no Songs/ on {card} - card not mounted properly')

    refuse, wanted_all = [], {}
    for f in FOLDERS:
        base = os.path.join(card, f.strip('/'))
        in_scope = f in folders
        if not os.path.isdir(base):
            if in_scope:
                refuse.append(f'folder missing on card: {f}')
            continue
        files = walk_files(base)
        if not files and in_scope:
            refuse.append(f'folder is empty on card: {f}')
        for r in files:
            wanted_all[f + '/' + r] = True
    wanted = {w: True for w in wanted_all if inscope(w, folders)}

    have = {}
    if os.path.isdir(cur):
        for r in walk_files(cur):
            if r not in META and inscope('/' + r, folders):
                have['/' + r] = True
    wanted_l = {w.lower() for w in wanted_all}      # both folders: used for the reference check
    gone = sorted(h for h in have if h.lower() not in wanted_l)
    if gone and len(gone) > max(10, len(have) // 4) and not a.allow_removals:
        refuse.append(f'{len(gone)} of {len(have)} mirrored files in scope "{a.scope}" would move to '
                      f'_removed/ (over 25%) - check the card, then use --allow-removals')
    if refuse:
        print('REFUSING - nothing touched:')
        for r in refuse:
            print('   ' + r)
        sys.exit(1)

    projects = sorted(w for w in wanted if w.lower().endswith('.m8s') and w.startswith('/Songs/'))
    warns = []
    for p in projects:
        for o in refs_outside(card, p, wanted_l):
            warns.append(f'{p} uses {o} (NOT backed up)')

    to_copy, same = [], 0
    for rel in sorted(wanted):
        src, dst = os.path.join(card, rel.lstrip('/')), os.path.join(cur, rel.lstrip('/'))
        if os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(src) \
                and sha256(dst) == sha256(src):
            same += 1
        else:
            to_copy.append(rel)
    size = lambda rels: sum(os.path.getsize(os.path.join(card, r.lstrip('/'))) for r in rels)

    print(f'mode       : {"APPLY" if a.apply else "DRY RUN"}')
    print(f'scope      : {a.scope} ({", ".join(folders)})')
    print(f'wanted     : {len(wanted)} files, {size(wanted)/1048576:.1f} MB ({len(projects)} projects)')
    print(f'unchanged  : {same}')
    print(f'to copy    : {len(to_copy)} files, {size(to_copy)/1048576:.1f} MB')
    print(f'to _removed: {len(gone)}')
    snaps_dir = os.path.join(dest, 'snapshots')
    need_snap = bool(to_copy or gone) or not (os.path.isdir(snaps_dir) and os.listdir(snaps_dir))
    print(f'snapshot   : {"will be created" if need_snap else "not needed (no changes)"}')
    for w in warns[:20]:
        print('WARNING    : ' + w)
    if not a.apply:
        for r in to_copy[:15]:
            print('   copy    ' + r)
        for r in gone[:15]:
            print('   remove  ' + r)
        print('DRY RUN complete - nothing changed')
        return

    os.makedirs(cur, exist_ok=True)
    for rel in to_copy:
        src, dst = os.path.join(card, rel.lstrip('/')), os.path.join(cur, rel.lstrip('/'))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = os.path.join(os.path.dirname(dst), '.tmp-' + os.path.basename(dst))
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
    for rel in gone:
        src, dst = os.path.join(cur, rel.lstrip('/')), os.path.join(removed, rel.lstrip('/'))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)
    for dp, dns, fns in os.walk(cur, topdown=False):
        if dp != cur and not os.listdir(dp):
            try:
                os.rmdir(dp)
            except OSError:
                pass

    problems, entries = [], []
    for rel in sorted(wanted):
        src, dst = os.path.join(card, rel.lstrip('/')), os.path.join(cur, rel.lstrip('/'))
        if not os.path.isfile(dst):
            problems.append(f'absent: {rel}'); continue
        d = sha256(dst)
        if d != sha256(src):
            problems.append(f'differs from card: {rel}')
        entries.append({'path': rel, 'bytes': os.path.getsize(dst), 'sha256': d})
    for h in walk_files(cur):
        if inscope('/' + h, folders) and '/' + h not in wanted and h not in META:
            problems.append(f'unexpected file in mirror: {h}')

    for nm in ('songs', 'packs'):
        if a.scope in ('all', nm):
            write_atomic(os.path.join(cur, f'MANIFEST-{nm}.json'), json.dumps({
                'scope': nm, 'folders': SCOPES[nm],
                'projects': [p for p in projects if inscope(p, SCOPES[nm])],
                'files': [e for e in entries if inscope(e['path'], SCOPES[nm])],
                'outside_scope_refs': warns if nm == 'songs' else [],
                'problems': problems}, indent=1))
    write_atomic(os.path.join(cur, 'RESTORE.md'), RESTORE)
    legacy = os.path.join(cur, 'MANIFEST.json')
    if not problems and os.path.exists(legacy):
        os.remove(legacy)
        print('removed    : legacy current/MANIFEST.json (replaced by MANIFEST-songs/-packs.json)')
    if need_snap and not problems:
        snap, linked, copied = make_snapshot(cur, dest, a.scope)
        print(f'SNAPSHOT   : {snap} ({linked} linked, {copied} copied)')
    print(f'copied     : {len(to_copy)}   moved to _removed: {len(gone)}')
    if problems:
        print(f'PROBLEMS   : {len(problems)}')
        for p in problems[:20]:
            print('   ' + p)
    print('VERIFY     : ' + ('FAILED' if problems else 'OK'))
    sys.exit(1 if problems else 0)


if __name__ == '__main__':
    main()
