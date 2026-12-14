#!/usr/bin/env python3
"""Card-layout maintenance for an M8 card laid out as Songs/wol/{covers,mashups,sketches}/NAME/.

    songs.py move   --card CARD --dest BACKUP --from covers --to sketches NAME... [--apply]
    songs.py bundle --card CARD --root FOLDER [--only NAME ...] [--apply]

move   moves song bundles between category folders on the card AND inside the backup mirror
       (BACKUP/current/Songs/wol/...), so the next backup sees no removals. Refuses if a target
       exists, a name exists in another category, or a source is missing. sha256s every file
       before and after.
bundle turns loose projects (FOLDER/NAME.m8s, absolute sample paths) into bundles
       (FOLDER/NAME/NAME.m8s + Samples/ + Backup/NAME/ holding the byte-identical original).
       Projects with a missing sample or a file-name clash are skipped and reported.

Both are dry runs unless --apply is given. The category names are this card owner's convention,
so the tool lives here and not in m8/.
"""
import argparse
import datetime
import hashlib
import os
import shutil
import sys

from m8.api.project import M8Project, INSTRUMENTS_OFFSET

CATEGORIES = ("covers", "mashups", "sketches")
SONGS_SUBPATH = ("Songs", "wol")


def _read(path):
    with open(path, "rb") as f:
        return f.read()


INS_SIZE = 215          # bytes per instrument slot
PATH_OFF = 87           # sample_path offset inside an instrument
PATH_LEN = 128


def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def real_files(d):
    out = []
    for dp, dns, fns in os.walk(d):
        out += [os.path.join(dp, n) for n in fns if not n.startswith('._') and n != '.DS_Store']
    return out


def plan(card, root, name):
    """Return dict describing what would happen for one loose project."""
    src = os.path.join(root, name + '.m8s')
    proj = M8Project.read_from_file(src)
    changes = {}                 # instrument idx -> (old path, resolved file, basename)
    missing, by_lower = [], {}
    for idx, ins in enumerate(proj.instruments):
        p = getattr(ins, 'sample_path', None)
        p = p.strip() if p else ''
        if not p:
            continue
        absp = p if p.startswith('/') else '/' + p
        f = os.path.join(card, absp.lstrip('/'))
        if not os.path.isfile(f):
            missing.append((idx, absp))
            continue
        base = os.path.basename(absp)
        key = base.lower()
        by_lower.setdefault(key, set()).add(os.path.realpath(f).lower())
        changes[idx] = (absp, f, base)
    clashes = sorted(k for k, v in by_lower.items() if len(v) > 1)
    uniq = {}
    for idx, (absp, f, base) in changes.items():
        uniq[base.lower()] = (f, base)
    size = sum(os.path.getsize(f) for f, _ in uniq.values())
    return dict(name=name, src=src, proj=proj, changes=changes, missing=missing,
                clashes=clashes, files=uniq, bytes=size)


def apply_one(card, root, pl):
    name, src, proj = pl['name'], pl['src'], pl['proj']
    tgt = os.path.join(root, name)
    if os.path.exists(tgt):
        return f'REFUSED {name}: {tgt} already exists'
    created = False
    try:
        os.makedirs(os.path.join(tgt, 'Samples'))
        created = True
        bdir = os.path.join(tgt, 'Backup', name)
        os.makedirs(bdir)
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        bk = os.path.join(bdir, f'{name}_{stamp}.m8s')
        shutil.copyfile(src, bk)
        if sha(bk) != sha(src):
            raise RuntimeError('backup copy differs from original')
        for key, (f, base) in pl['files'].items():
            d = os.path.join(tgt, 'Samples', base)
            shutil.copyfile(f, d)
            if sha(d) != sha(f):
                raise RuntimeError(f'sample copy differs: {base}')
        for idx, (absp, f, base) in pl['changes'].items():
            proj.instruments[idx].sample_path = 'Samples/' + base
        tmp = os.path.join(tgt, name + '.m8s.tmp')
        proj.write_to_file(tmp)
        # verify: reparse, only sampler-path bytes differ, every path resolves locally
        a, b = _read(src), _read(tmp)
        if len(a) != len(b):
            raise RuntimeError('length changed')
        ranges = [(INSTRUMENTS_OFFSET + i * INS_SIZE + PATH_OFF,
                   INSTRUMENTS_OFFSET + i * INS_SIZE + PATH_OFF + PATH_LEN) for i in pl['changes']]
        for pos in range(len(a)):
            if a[pos] != b[pos] and not any(lo <= pos < hi for lo, hi in ranges):
                raise RuntimeError(f'unexpected byte change at offset {pos}')
        chk = M8Project.read_from_file(tmp)
        for idx, (absp, f, base) in pl['changes'].items():
            got = chk.instruments[idx].sample_path.strip()
            if got != 'Samples/' + base or not os.path.isfile(os.path.join(tgt, got)):
                raise RuntimeError(f'instrument {idx}: path {got!r} not resolved locally')
        os.replace(tmp, os.path.join(tgt, name + '.m8s'))
    except Exception as e:
        if created:
            shutil.rmtree(tgt, ignore_errors=True)       # only ever our own new folder
        return f'FAILED  {name}: {e}  (nothing changed; original untouched)'
    # move this project's old autosaves along with it
    moved = 0
    old_auto = os.path.join(root, 'Backup', name)
    if os.path.isdir(old_auto):
        for fn in sorted(os.listdir(old_auto)):
            if fn.startswith('._') or fn == '.DS_Store':
                continue
            dst = os.path.join(tgt, 'Backup', name, fn)
            if os.path.exists(dst):
                return f'PARTIAL {name}: bundle built, autosave {fn} not moved (exists); original kept'
            shutil.move(os.path.join(old_auto, fn), dst)
            moved += 1
    # remove the loose original and its stub
    os.remove(src)
    stub = os.path.join(root, '._' + name + '.m8s')
    if os.path.exists(stub):
        os.remove(stub)
    return (f'OK      {name}: {len(pl["changes"])} samplers -> {len(pl["files"])} local files '
            f'({pl["bytes"]/1048576:.1f} MB), {moved} autosaves moved')


def tidy_backup(root):
    b = os.path.join(root, 'Backup')
    if not os.path.isdir(b):
        return
    if real_files(b):
        print(f'note: {b} still holds files (other projects); left alone')
        return
    shutil.rmtree(b)
    print(f'removed empty {b}')



def tree_hashes(root):
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            if f.startswith("._") or f == ".DS_Store":
                continue
            p = os.path.join(d, f)
            out[os.path.relpath(p, root)] = sha(p)
    return out


def _category(base, cat):
    p = os.path.join(base, cat)
    return {n.lower(): n for n in os.listdir(p)} if os.path.isdir(p) else {}


def move(args):
    if args.src not in CATEGORIES or args.dst not in CATEGORIES or args.src == args.dst:
        print("REFUSING: bad --from/--to")
        return 1
    card = os.path.join(args.card, *SONGS_SUBPATH)
    mirror = os.path.join(args.dest, "current", *SONGS_SUBPATH)
    bad, plan_ = [], []
    for n in args.names:
        s, d = os.path.join(card, args.src, n), os.path.join(card, args.dst, n)
        if not os.path.isdir(s):
            bad.append("missing source %s" % s)
        for c in CATEGORIES:
            if c == args.src:
                continue
            if n.lower() in _category(card, c):
                bad.append("%s already exists in %s on card" % (n, c))
            if n.lower() in _category(mirror, c):
                bad.append("%s already exists in %s in mirror" % (n, c))
        plan_.append((s, d, os.path.join(mirror, args.src, n), os.path.join(mirror, args.dst, n)))
    if bad:
        for b in bad:
            print("REFUSING:", b)
        return 1
    before = {}
    for s, d, ms, md in plan_:
        before[s] = tree_hashes(s)
        print("PLAN card  : %s -> %s (%d files)" % (s, d, len(before[s])))
        if os.path.isdir(ms):
            before[ms] = tree_hashes(ms)
            print("PLAN mirror: %s -> %s (%d files)" % (ms, md, len(before[ms])))
        else:
            print("NOTE no mirror copy at", ms)
    if not args.apply:
        print("DRY RUN complete - nothing changed")
        return 0
    errs = 0
    for s, d, ms, md in plan_:
        for x, y in ((s, d), (ms, md)):
            if not os.path.isdir(x):
                continue
            os.makedirs(os.path.dirname(y), exist_ok=True)
            os.rename(x, y)
            ok = tree_hashes(y) == before[x]
            print(("OK   moved %s -> %s (checksums identical)" if ok else
                   "FAIL moved %s -> %s (CHECKSUM MISMATCH)") % (x, y))
            errs += not ok
            if os.path.exists(x):
                print("FAIL source still exists", x)
                errs += 1
    print("CHECKSUMS IDENTICAL" if not errs else "CHECKSUMS DIFFER")
    print("RESULT:", "SUCCESS" if not errs else "FAILED (%d errors)" % errs)
    return 1 if errs else 0


def bundle(args):
    card, root = os.path.expanduser(args.card), os.path.expanduser(args.root)
    if not os.path.isdir(os.path.join(card, "Samples")) or not os.path.isdir(root):
        print("REFUSING: card or etudes folder not found")
        return 1
    names = sorted(f[:-4] for f in os.listdir(root)
                   if f.lower().endswith(".m8s") and not f.startswith("._")
                   and os.path.isfile(os.path.join(root, f)))
    if args.only:
        want = {n.lower() for n in args.only}
        unknown = want - {n.lower() for n in names}
        if unknown:
            print(f"REFUSING: not loose projects here: {sorted(unknown)}")
            return 1
        names = [n for n in names if n.lower() in want]
    print(f'mode: {"APPLY" if args.apply else "DRY RUN"}   projects: {len(names)}')
    plans, total = [], 0
    for n in names:
        try:
            pl = plan(card, root, n)
        except Exception as e:
            print(f"SKIP    {n}: cannot parse ({e})")
            continue
        plans.append(pl)
        flag = "ok"
        if pl["missing"]:
            flag = "SKIP (missing samples)"
        elif pl["clashes"]:
            flag = "SKIP (name clash)"
        elif os.path.exists(os.path.join(root, n)):
            flag = "SKIP (target exists)"
        pl["flag"] = flag
        print(f'{n:14s} samplers {len(pl["changes"]):3d}  local files {len(pl["files"]):3d}  '
              f'{pl["bytes"]/1048576:7.1f} MB  {flag}')
        for idx, p in pl["missing"]:
            print(f"    missing  instrument {idx:02X}: {p}")
        for k in pl["clashes"]:
            print(f"    clash    {k} comes from different files")
        if flag == "ok":
            total += pl["bytes"]
    print(f"total to copy for OK projects: {total/1048576:.1f} MB")
    if not args.apply:
        print("DRY RUN complete - nothing changed")
        return 0
    for pl in plans:
        if pl["flag"] != "ok":
            print(f'SKIPPED {pl["name"]}: {pl["flag"]}')
            continue
        print(apply_one(card, root, pl))
    tidy_backup(root)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("move")
    m.add_argument("--card", required=True)
    m.add_argument("--dest", required=True)
    m.add_argument("--from", dest="src", required=True)
    m.add_argument("--to", dest="dst", required=True)
    m.add_argument("--apply", action="store_true")
    m.add_argument("names", nargs="+")
    b = sub.add_parser("bundle")
    b.add_argument("--card", required=True)
    b.add_argument("--root", required=True)
    b.add_argument("--only", nargs="*", default=None)
    b.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    return move(args) if args.cmd == "move" else bundle(args)


if __name__ == "__main__":
    sys.exit(main())
