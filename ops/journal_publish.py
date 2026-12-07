#!/usr/bin/env python3
"""Publish the first copy-reviewed journal post: ~/.ipe/queue/patchland/*.md (filename order).

Only posts whose front matter has `copy_review: iris YYYY-MM-DD` are published; others are logged as SKIP.
Moves it to content/journal/YYYY-MM-DD-<slug>.md in the publish clone with front matter `date:` set to
today (KST). Its copy-reviewed translations (content/journal_i18n/<lang>/<queue name>) move the same way;
unreviewed ones are logged as SKIP and stay put. Then builds, runs scripts/check.sh, then commit "journal: <slug>" -> pull --rebase -> push.
Clone: ~/ipe/patchland-publish (cloned from origin if missing; dirty tree -> SKIP, exit 1).
Kit: vendor/ipe_web_kit is synced into the clone from $IPE_WEB_KIT (default ~/Developer/ipe_web_kit) when missing/stale.
No copy-reviewed post -> log + ALERT file, exit 1. <= 2 reviewed posts after publishing -> ALERT file too.
"""
import os, re, shutil, subprocess, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
QUEUE = Path(os.environ.get("PATCHLAND_QUEUE", Path.home() / ".ipe/queue/patchland"))
CLONE = Path(os.environ.get("PATCHLAND_CLONE", Path.home() / "ipe/patchland-publish"))
REMOTE = os.environ.get("PATCHLAND_REMOTE", "https://github.com/blessu76/patchland-rest.git")
KIT = os.environ.get("IPE_WEB_KIT", str(Path.home() / "Developer/ipe_web_kit"))  # private kit clone (vendor/ipe_web_kit is gitignored)
LOW_WATER = 2
COPY_REVIEW = re.compile(r"^iris \d{4}-\d{2}-\d{2}$")
DRY_RUN = False  # set by main(dry_run=True): no ALERT file, no commit, no push, no queue change


def log(msg):
    print(datetime.now(KST).strftime("%F %T KST"), msg, flush=True)


def copy_reviewed(text):
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    v = re.search(r"^copy_review:(.*)$", m.group(1), re.M) if m else None
    return bool(v) and COPY_REVIEW.match(v.group(1).strip().strip("\"'")) is not None


def queued():
    out = []
    for p in sorted(p for p in QUEUE.glob("*.md") if p.is_file()):
        if copy_reviewed(p.read_text()):
            out.append(p)
        else:
            log("SKIP unreviewed: %s" % p.name)
    return out


def translations(name):
    """Copy-reviewed content/journal_i18n/<lang>/<name> files in the publish clone; unreviewed ones stay put."""
    out = []
    for p in sorted((CLONE / "content/journal_i18n").glob("*/" + name)):
        if copy_reviewed(p.read_text()):
            out.append(p)
        else:
            log("SKIP unreviewed translation: %s/%s" % (p.parent.name, name))
    return out


def alert(msg):
    if DRY_RUN:
        log("DRY-RUN ALERT (not written): " + msg)
        return
    QUEUE.mkdir(parents=True, exist_ok=True)
    (QUEUE / "ALERT").write_text("%s %s\n" % (datetime.now(KST).strftime("%F %T KST"), msg))
    log("ALERT: " + msg)


def slugify(name):
    s = Path(name).stem
    s = re.sub(r"^(\d{4}-\d{2}-\d{2}-|\d+[-_])", "", s)
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "post"


def set_key(text, key, value):
    """Set/insert `key:` in the YAML front matter (adds a front matter block if none)."""
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        return "---\n%s: %s\n---\n%s" % (key, value, text)
    fm = m.group(1)
    if re.search(r"^%s:.*$" % re.escape(key), fm, re.M):
        fm = re.sub(r"^%s:.*$" % re.escape(key), lambda _: "%s: %s" % (key, value), fm, flags=re.M)
    else:
        fm += "\n%s: %s" % (key, value)
    return "---\n%s\n---\n%s" % (fm, text[m.end():])


def set_date(text, date):
    return set_key(text, "date", date)


def published_stamp(now=None):
    """Publish time as ISO 8601 with KST offset, e.g. 2026-11-19T19:24:57+09:00 (the source of JSON-LD datePublished)."""
    return (now or datetime.now(KST)).isoformat(timespec="seconds")


def git(*a, check=True):
    return subprocess.run(["git", "-C", str(CLONE), *a], check=check, capture_output=True, text=True)


def ensure_kit():
    """The publish clone has no vendor/ipe_web_kit (private, gitignored): sync the locked tag from the local kit clone when missing/stale."""
    if not (CLONE / "scripts/kit_lock.py").is_file():
        return True  # repo without a kit pin: nothing to sync
    if subprocess.run(["python3", "scripts/kit_lock.py", "check"], cwd=CLONE, capture_output=True).returncode == 0:
        return True
    r = subprocess.run(["python3", "scripts/kit_lock.py", "sync", "--kit", KIT], cwd=CLONE, capture_output=True, text=True)
    if r.returncode:
        log("FAIL kit sync (%s):\n%s" % (KIT, (r.stdout + r.stderr)[-800:]))
    return r.returncode == 0


def main(dry_run=False):
    """dry_run: runs the whole publish (move, build, check.sh) in a throwaway clone under a temp dir,
    then stops before commit/push. The queue, the real publish clone and the ALERT file are never touched."""
    global CLONE, DRY_RUN
    if not dry_run:
        return publish()
    real_clone, DRY_RUN = CLONE, True
    work = Path(tempfile.mkdtemp(prefix="journal-dry-run-"))
    try:
        # clone from the real publish clone when present (local, no network), else from REMOTE; both are read-only sources
        src = real_clone if (real_clone / ".git").is_dir() else REMOTE
        subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", str(src), str(work / "clone")], check=True)
        CLONE = work / "clone"
        log("DRY-RUN: work clone %s (queue %s is read only)" % (CLONE, QUEUE))
        return publish()
    finally:
        CLONE, DRY_RUN = real_clone, False
        shutil.rmtree(work, ignore_errors=True)


def publish():
    posts = queued()
    if not posts:
        alert("no copy-reviewed post in queue")
        return 1
    if not (CLONE / ".git").is_dir():
        CLONE.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--quiet", REMOTE, str(CLONE)], check=True)
    if git("status", "--porcelain").stdout.strip():
        log("SKIP: publish clone has uncommitted changes")
        return 1
    if not DRY_RUN:
        git("pull", "--rebase", "--quiet")
    if not ensure_kit():
        return 1
    src = posts[0]
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    slug = slugify(src.name)
    dest = CLONE / "content/journal" / ("%s-%s.md" % (today, slug))
    dest.parent.mkdir(parents=True, exist_ok=True)

    def rollback():
        git("reset", "--hard", "--quiet", "HEAD")
        # The tree was clean before this run (checked above), so every untracked path is ours: clean all of it.
        # The old hardcoded path list missed build output (ar, hi, th, tr, pt-BR, zh-Hant) and left the clone dirty forever.
        git("clean", "-fdq", check=False)

    stamp = published_stamp(now)
    dest.write_text(set_key(set_date(src.read_text(), today), "published_at", stamp))
    try:
        for t in translations(src.name):
            target = t.parent / dest.name
            git("mv", str(t.relative_to(CLONE)), str(target.relative_to(CLONE)))
            target.write_text(set_key(set_date(target.read_text(), today), "published_at", stamp))
            log("translation %s -> %s" % (t.parent.name, target.name))
    except subprocess.CalledProcessError as e:
        log("FAIL translation move: %s" % (e.stderr or e))
        rollback()
        return 1
    for cmd in (["python3", "scripts/build_site.py"], ["bash", "scripts/check.sh"]):
        r = subprocess.run(cmd, cwd=CLONE, capture_output=True, text=True)
        if r.returncode:
            log("FAIL %s:\n%s" % (" ".join(cmd), (r.stdout + r.stderr)[-1500:]))
            rollback()
            return 1
    if DRY_RUN:
        log("DRY-RUN OK: would commit 'journal: %s' and push to %s (not done); changed files:" % (slug, REMOTE))
        git("add", "-A")
        print(git("diff", "--cached", "--stat").stdout, end="")
        log("DRY-RUN: queue %s left as is, no ALERT written" % src.name)
        return 0
    try:
        git("add", "-A")
        git("commit", "-q", "-m", "journal: %s" % slug)
        git("pull", "--rebase", "--quiet")
        git("push", "--quiet")
    except subprocess.CalledProcessError as e:
        log("FAIL git: %s" % (e.stderr or e))
        return 1
    src.unlink()  # only after the push succeeded: a failure leaves the post queued for retry
    log("published %s" % dest.name)
    # The post is already pushed and dequeued: the low-water notice below is advisory bookkeeping.
    # A real I/O/encoding failure here (queue read race, ALERT write) must not flip this success back
    # to a failure — the caller would otherwise retry and publish a second post the same day.
    try:
        left = len(queued())
        if left <= LOW_WATER:
            alert("queue low: %d post(s) left" % left)
    except (OSError, UnicodeError) as e:
        log("low-water notice skipped (advisory): %r" % e)
    return 0


if __name__ == "__main__":
    sys.exit(main(dry_run="--dry-run" in sys.argv[1:]))
