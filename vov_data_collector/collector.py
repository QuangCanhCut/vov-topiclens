"""Read-only, sequential VOV UI downloader. Run on an authorized local machine."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / 'selectors.json'
LABELS = {'original': 'File docx g\u1ed1c', 'edited': 'File docx \u0111\u00e3 s\u1eeda', 'audio': 'File \u00e2m thanh (mp3)'}
DOWNLOAD = 'T\u1ea3i xu\u1ed1ng'
MODES = {'docs': ('original', 'edited'), 'original': ('original',), 'audio': ('audio',), 'all': ('original', 'audio', 'edited')}

# The picker records only CSS structure of the selected UI element. It never reads
# cookies, tokens, network traffic or credentials, and suppresses the picked click.
PICK_JS = r'''(mode) => new Promise((resolve) => {
  const esc = CSS.escape;
  function segment(e) {
    const tag = esc(e.localName);
    const same = [...e.parentElement.children].filter(x => x.localName === e.localName);
    return tag + (same.length > 1 ? ':nth-of-type(' + (same.indexOf(e)+1) + ')' : '');
  }
  function path(e, root) {
    let a = [];
    while (e && e !== root) {
      if (root === document.documentElement && e.id && document.querySelectorAll('#'+esc(e.id)).length === 1) {
        a.unshift('#'+esc(e.id)); break;
      }
      if (!e.parentElement) break;
      a.unshift(segment(e)); e = e.parentElement;
    }
    return a.join(' > ');
  }
  function unique(e) {
    for (const attr of ['data-testid','aria-label','title']) {
      const val=e.getAttribute(attr);
      if (!val) continue;
      const s = e.localName + '[' + attr + '="' + val.replaceAll('\\','\\\\').replaceAll('"','\\"') + '"]';
      try { if (document.querySelectorAll(s).length === 1) return s; } catch (_) {}
    }
    return path(e,document.documentElement);
  }
  function clicked(ev) {
    ev.preventDefault(); ev.stopImmediatePropagation();
    document.removeEventListener('click', clicked, true);
    document.documentElement.style.cursor = oldCursor;
    let e = ev.composedPath().find(x => x instanceof Element);
    let row = e.closest('tr,[role="row"]');
    let clickable = e.closest('button,a,[role="button"], [tabindex="0"]');
    if (clickable && (!row || row.contains(clickable))) e=clickable;
    else if (e.closest('svg')) e=e.closest('svg');
    if (mode === 'row') {
      if (!row || !row.contains(e) || row===e) return resolve({error:'Select an eye/detail control inside a table row.'});
      const parent = row.parentElement;
      const tag = row.localName === 'tr' ? 'tr' : '[role="row"]';
      const rows = unique(parent) + ' > ' + tag;
      return resolve({row_selector:rows, open_selector:path(e,row)});
    }
    resolve({selector:unique(e)});
  }
  const oldCursor = document.documentElement.style.cursor;
  document.documentElement.style.cursor='crosshair';
  document.addEventListener('click',clicked,true);
})'''


def unique_visible(locator, description, optional=False, timeout=12000):
    end = time.monotonic() + timeout/1000
    while True:
        matches = [locator.nth(i) for i in range(locator.count()) if locator.nth(i).is_visible()]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise RuntimeError(f'Ambiguous {description}: {len(matches)} visible matches. Reconfigure.')
        if time.monotonic() >= end:
            if optional:
                return None
            raise RuntimeError(f'Cannot find {description}. Check the page or rerun --setup.')
        time.sleep(0.2)


def disabled(locator):
    return locator.is_disabled() or locator.evaluate("e => !!e.closest('[disabled],[aria-disabled=true],.disabled,.ant-pagination-disabled,.Mui-disabled')")


def pick(page, message, mode):
    print('\n' + message, flush=True)
    result = page.evaluate(PICK_JS, mode)
    if 'error' in result:
        raise RuntimeError(result['error'])
    return result


def setup(page):
    cfg = pick(page, 'In browser: CLICK the eye/detail icon in the FIRST data row (not the header).', 'row')
    cfg['next_selector'] = None
    if input('Does the list have a Next page button? [Y/n]: ').strip().lower() not in {'n','no'}:
        cfg['next_selector'] = pick(page, 'In browser: CLICK the Next page button/arrow (the picker will not navigate).', 'element')['selector']
    rows = page.locator(cfg['row_selector']).filter(visible=True)
    if not rows.count():
        raise RuntimeError('No data rows found.')
    first = unique_visible(rows.first.locator(cfg['open_selector']), 'first detail icon')
    first.click()
    unique_visible(page.get_by_text(DOWNLOAD, exact=True), 'download menu')
    cfg['close_selector'] = pick(page, 'In browser: CLICK the X that closes the record detail popup.', 'element')['selector']
    unique_visible(page.locator(cfg['close_selector']), 'detail close icon').click()
    cfg['identity_cells'] = [1,2,3]  # title, creator, creation time in the observed UI; adjust if needed
    cfg['title_cell'] = 1
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Saved selectors.json. Check identity_cells against your table columns. No files downloaded.')
    print('Next: python collector.py --mode docs --limit 3')


def row_info(row, cfg):
    cells = row.locator('td,[role="cell"],[role="gridcell"]').all_inner_texts()
    cells = [x.strip() for x in cells]
    indices = cfg['identity_cells']
    if not indices or max(indices + [cfg['title_cell']]) >= len(cells):
        raise RuntimeError('Table columns differ from selectors.json. Adjust identity_cells and title_cell (zero-based).')
    title = cells[cfg['title_cell']].splitlines()[0].strip() if cells[cfg['title_cell']] else ''
    # Ignore the displayed serial number and the mutable category line under title.
    identity = [title if i == cfg['title_cell'] else cells[i] for i in indices]
    if not title or not any(identity):
        raise RuntimeError('Empty record identity. Check the selected rows.')
    key = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode('utf-8')).hexdigest()[:24]
    return key, title, cells


def snapshot(page, cfg):
    rows = page.locator(cfg['row_selector']).filter(visible=True)
    n = rows.count()
    if not n:
        return []
    return [row_info(rows.nth(i), cfg) for i in range(n)]


def stable_snapshot(page, cfg, previous=None, timeout=30):
    end = time.monotonic() + timeout
    last = None
    last_err = None
    while time.monotonic() < end:
        try:
            now = snapshot(page, cfg)
            last_err = None
        except (PWTimeout, RuntimeError) as e:
            now = []
            last_err = e
        keys = [r[0] for r in now]
        if len(keys) > 1 and len(set(keys)) == 1:
            raise RuntimeError('All rows on page produced the same fingerprint. Check selectors.json/identity_cells.')
        if keys and keys != previous and keys == last:
            dup_count = len(keys) - len(set(keys))
            if dup_count:
                print(f'  [warn-duplicate-on-page] {dup_count} duplicate fingerprint(s) on this page; keeping first occurrence and skipping duplicates.', flush=True)
            return now
        last = keys
        page.wait_for_timeout(500)
    detail = f' Last error: {last_err}' if last_err else ''
    raise RuntimeError(f'List did not load or pagination did not change. Check login/selectors; stopping safely.{detail}')


def open_db(dest):
    dest.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(dest / 'state.sqlite3')
    db.executescript('''CREATE TABLE IF NOT EXISTS records (
        key TEXT PRIMARY KEY, title TEXT, cells TEXT);
        CREATE TABLE IF NOT EXISTS downloads (
        key TEXT, kind TEXT, path TEXT, bytes INTEGER, sha256 TEXT, status TEXT, note TEXT,
        PRIMARY KEY(key,kind));''')
    return db


def record(db, key, title, cells):
    db.execute('INSERT INTO records VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET title=excluded.title,cells=excluded.cells',
               (key,title,json.dumps(cells,ensure_ascii=False)))
    db.commit()


def mark(db, key, kind, status, path=None, size=None, sha=None, note=None):
    db.execute('INSERT OR REPLACE INTO downloads VALUES(?,?,?,?,?,?,?)',(key,kind,path,size,sha,status,note))
    db.commit()


def complete(db, dest, key, kind, skip_errors=False):
    r = db.execute('SELECT path,bytes,status FROM downloads WHERE key=? AND kind=?',(key,kind)).fetchone()
    if not r:
        return False
    if skip_errors and r[2] in ('error', 'unavailable'):
        return True
    if r[2] != 'ok' or not r[0]:
        return False
    f = dest / r[0]
    return f.is_file() and f.stat().st_size == r[1] and r[1] > 0


def hash_file(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):
            h.update(block)
    return h.hexdigest()


def detect_audio_ext(path):
    with path.open('rb') as f:
        head = f.read(65536)
    probe = head.lstrip(b'\xef\xbb\xbf \t\r\n').lower()
    if probe.startswith((b'<!doctype', b'<html', b'<?xml', b'{', b'[')):
        raise RuntimeError(f'Downloaded error page instead of audio (head={probe[:40]!r}).')
    if head.startswith(b'ID3'):
        return '.mp3'
    if len(head) >= 12 and head[4:8] == b'ftyp':
        return '.m4a'
    if len(head) >= 12 and head[:4] == b'RIFF' and head[8:12] == b'WAVE':
        return '.wav'
    if head.startswith(b'OggS'):
        return '.ogg'
    if head.startswith(b'fLaC'):
        return '.flac'
    if head.startswith(b'\x1a\x45\xdf\xa3'):
        return '.webm'
    if head.startswith(b'\x30\x26\xb2\x75\x8e\x66\xcf\x11'):
        return '.wma'
    if head.startswith(b'#!AMR'):
        return '.amr'
    if len(head) >= 12 and head[:4] == b'FORM' and head[8:12] in (b'AIFF', b'AIFC'):
        return '.aiff'
    if any(head[i] == 255 and (head[i + 1] & 224) == 224 for i in range(len(head) - 1)):
        return '.mp3'
    raise RuntimeError(f'Unrecognized audio format (size={path.stat().st_size}, head={head[:16].hex()}).')


def validate(path, kind, suggested_name=''):
    if path.stat().st_size == 0:
        raise RuntimeError('Empty downloaded file.')
    if kind != 'audio':
        with zipfile.ZipFile(path) as z:
            if 'word/document.xml' not in z.namelist():
                raise RuntimeError('Not a DOCX file.')
            if z.testzip() is not None:
                raise RuntimeError('Corrupt DOCX archive.')
        return '.docx'
    try:
        return detect_audio_ext(path)
    except RuntimeError as e:
        raise RuntimeError(f'{e} suggested={suggested_name!r}') from None


def open_menu_item(page, kind):
    menu = page.get_by_text(LABELS[kind], exact=True)
    visible = unique_visible(menu, LABELS[kind], optional=True, timeout=0)
    if visible is not None:
        page.wait_for_timeout(250)
        visible = unique_visible(menu, LABELS[kind], optional=True, timeout=0)
    if visible is None:
        unique_visible(page.get_by_text(DOWNLOAD, exact=True), 'download menu').click()
        visible = unique_visible(menu, LABELS[kind], optional=True, timeout=3500)
        if visible is not None:
            page.wait_for_timeout(200)
    return visible


def get_file(page, db, dest, key, kind, delay):
    visible = open_menu_item(page, kind)
    if visible is None and not any(unique_visible(page.get_by_text(label,exact=True), label, optional=True,timeout=0) is not None for label in LABELS.values()):
        raise RuntimeError('Download menu did not show any known option; check the UI before continuing.')
    if visible is None or disabled(visible):
        mark(db,key,kind,'unavailable',note='Menu option missing/disabled; check record manually.')
        print(f'  {kind}: unavailable; review manually.')
        return False
    kind_dir = dest / kind
    kind_dir.mkdir(parents=True, exist_ok=True)
    temp = kind_dir / (key + '.part')
    try:
        dl_timeout = 180000 if kind == 'audio' else (12000 if kind == 'edited' else 30000)
        use_force = False
        for attempt in range(2):
            clicked = False
            try:
                with page.expect_download(timeout=dl_timeout) as info:
                    visible.click(timeout=8000, force=use_force)
                    clicked = True
                break
            except PWTimeout:
                if attempt == 1 and kind == 'edited' and clicked:
                    if 'login' in page.url.lower():
                        raise RuntimeError(f'Session expired (url={page.url}). Log in again and resume.') from None
                    temp.unlink(missing_ok=True)
                    mark(db, key, kind, 'unavailable', note='No download event after clicking edited DOCX; likely no edited file on server.')
                    print('  edited: unavailable (no download started).', flush=True)
                    return False
                if attempt == 1 or (kind == 'audio' and clicked):
                    raise
                use_force = not clicked
                page.wait_for_timeout(300)
                visible = open_menu_item(page, kind)
                if visible is None or disabled(visible):
                    raise
        suggested = info.value.suggested_filename or ''
        info.value.save_as(str(temp))
        suffix = validate(temp, kind, suggested)
        rel = Path(kind) / (key + suffix)
        final = dest / rel
        digest = hash_file(temp)
        size = temp.stat().st_size
        temp.replace(final)
        mark(db,key,kind,'ok',rel.as_posix(),size,digest)
        print(f'  {kind}: {size/1024:,.1f} KiB ({suffix})', flush=True)
        return True
    except Exception as e:
        temp.unlink(missing_ok=True)
        err_msg = f'{type(e).__name__}: {e}' if str(e) else type(e).__name__
        mark(db,key,kind,'error',note=err_msg)
        raise RuntimeError(f'{kind} download failed ({err_msg})') from None
    finally:
        page.wait_for_timeout(int(delay*1000))


def export_manifest(db, dest):
    tmp = dest / 'manifest.jsonl.tmp'
    with tmp.open('w',encoding='utf-8') as f:
        for key,title,cells in db.execute('SELECT key,title,cells FROM records ORDER BY rowid'):
            items = {}
            for kind,path,size,sha,status,note in db.execute('SELECT kind,path,bytes,sha256,status,note FROM downloads WHERE key=?',(key,)):
                items[kind] = dict(path=path, bytes=size, sha256=sha, status=status, note=note)
            f.write(json.dumps(dict(local_key=key,title=title,visible_cells=json.loads(cells),files=items),ensure_ascii=False)+'\n')
    tmp.replace(dest / 'manifest.jsonl')


def is_loading(page):
    loc = page.locator('.ModalRecordDetail-loading')
    return any(loc.nth(j).is_visible() for j in range(loc.count()))


def close_detail(page, cfg, strict=True):
    btn = unique_visible(
        page.locator(cfg['close_selector']),
        'detail close icon',
        optional=not strict,
        timeout=2000 if not strict else 12000,
    )
    if btn is not None:
        btn.click()
    elif not strict:
        page.keyboard.press('Escape')
    dl_loc = page.get_by_text(DOWNLOAD, exact=True)
    close_end = time.monotonic() + 15
    while any(dl_loc.nth(j).is_visible() for j in range(dl_loc.count())) or is_loading(page):
        if time.monotonic() >= close_end:
            if strict:
                raise RuntimeError('Detail popup did not close within 15s. Check close_selector.')
            return False
        page.wait_for_timeout(200)
    page.wait_for_timeout(300)
    return True


def open_detail(page, row, cfg):
    dl_loc = page.get_by_text(DOWNLOAD, exact=True)
    for attempt in range(2):
        if not is_loading(page):
            eye = unique_visible(row.locator(cfg['open_selector']), 'record detail icon', optional=True, timeout=5000)
            if eye is not None:
                eye.click()
        end = time.monotonic() + 60
        while time.monotonic() < end:
            if unique_visible(dl_loc, 'download menu', optional=True, timeout=0) is not None:
                return
            page.wait_for_timeout(300)
        if 'login' in page.url.lower():
            raise RuntimeError(f'Session expired (url={page.url}). Log in again and resume.')
        if not close_detail(page, cfg, strict=False):
            raise RuntimeError(f'Modal loading overlay stuck and could not be closed (url={page.url}).')
    raise RuntimeError(f'Detail popup failed to load after 2 attempts (url={page.url}).')


def advance_page(page, cfg, prior, manual_pages):
    if manual_pages or not cfg.get('next_selector'):
        if input('Navigate manually to the NEXT page, then press Enter. Type q if finished: ').strip().lower() == 'q':
            return None
        page.wait_for_timeout(1000)
        return stable_snapshot(page, cfg, previous=prior, timeout=45)
    for attempt in range(2):
        if attempt == 1:
            try:
                now = snapshot(page, cfg)
            except (PWTimeout, RuntimeError):
                now = []
            if now and [r[0] for r in now] != prior:
                return stable_snapshot(page, cfg, previous=prior, timeout=20)
        next_button = unique_visible(page.locator(cfg['next_selector']), 'next page', optional=True, timeout=3000)
        if next_button is None:
            print('Next button not found. Could be the last page or changed UI; verify record count.')
            return None
        if disabled(next_button):
            print('Next page disabled. Reached apparent last page; verify record count.')
            return None
        try:
            next_button.click(timeout=8000, force=(attempt == 1))
        except PWTimeout:
            if attempt == 1:
                raise
            print('  [retry-page] Next click timed out; checking and retrying Next once...', flush=True)
            continue
        page.wait_for_timeout(1200)
        try:
            return stable_snapshot(page, cfg, previous=prior, timeout=25 if attempt == 0 else 45)
        except RuntimeError as e:
            msg = str(e)
            if 'login' in page.url.lower():
                raise RuntimeError(f'Session expired (url={page.url}). Log in again and resume.') from None
            if 'Duplicate record fingerprints' in msg or 'All rows on page produced the same fingerprint' in msg or attempt == 1:
                raise
            print('  [retry-page] Page did not advance yet; checking and retrying Next once...', flush=True)
    return None


def collect(page, cfg, args):
    dest = Path(args.output).resolve()
    db = open_db(dest)
    kinds = MODES[args.mode]
    attempted = 0
    successes = 0
    consecutive_errors = 0
    max_consecutive_errors = 3
    seen = set()
    start = time.monotonic()
    page_no = 1
    try:
        current = stable_snapshot(page,cfg)
        while True:
            print(f'\nPage {page_no}: {len(current)} rows',flush=True)
            if all(r[0] in seen for r in current):
                raise RuntimeError(f'Entire page {page_no} repeated previously seen rows. Check pagination; stopping.')
            page_seen = set()
            for i,(key,title,cells) in enumerate(current):
                if key in seen:
                    stt = cells[0] if cells else '?'
                    tag = 'skip-duplicate-on-page' if key in page_seen else 'skip-overlap'
                    print(f'  [{tag}] {title} (STT {stt})', flush=True)
                    continue
                seen.add(key)
                page_seen.add(key)
                status_cell = cfg.get('status_cell', 4)
                required_status = cfg.get('required_status', 'HOÀN THÀNH')
                if required_status and status_cell < len(cells):
                    row_status = cells[status_cell].strip()
                    if row_status.upper() != required_status.upper():
                        print(f'  [skip] {title} (status: {row_status})', flush=True)
                        continue
                record(db,key,title,cells)
                missing = [k for k in kinds if not complete(db,dest,key,k,skip_errors=args.skip_errors)]
                if not missing:
                    continue
                if not args.all and attempted >= args.limit:
                    print('Trial limit reached.')
                    return
                rows = page.locator(cfg['row_selector']).filter(visible=True)
                row = rows.nth(i)
                if row_info(row,cfg)[0] != key:
                    raise RuntimeError('List changed during collection. Restart from page one.')
                attempted += 1
                print(f'[{attempted}] {title}',flush=True)
                try:
                    open_detail(page, row, cfg)
                except RuntimeError as e:
                    msg = str(e)
                    if 'Session expired' in msg or 'could not be closed' in msg:
                        raise
                    consecutive_errors += 1
                    for kind in missing:
                        mark(db, key, kind, 'error', note=msg)
                    print(f'  [error] {title}: {msg} (consecutive={consecutive_errors}/{max_consecutive_errors})', flush=True)
                    if consecutive_errors >= max_consecutive_errors:
                        raise
                    if attempted % 25 == 0:
                        export_manifest(db, dest)
                    continue
                record_failed = False
                for kind in missing:
                    try:
                        successes += int(get_file(page,db,dest,key,kind,args.delay))
                    except RuntimeError as e:
                        record_failed = True
                        consecutive_errors += 1
                        print(f'  [error] {title} ({kind}): {e} (consecutive={consecutive_errors}/{max_consecutive_errors})', flush=True)
                        if 'login' in page.url.lower():
                            raise RuntimeError(f'Session expired (url={page.url}). Log in again and resume.') from None
                        if consecutive_errors >= max_consecutive_errors:
                            raise
                        break
                if record_failed:
                    if not close_detail(page, cfg, strict=False):
                        raise RuntimeError(f'Detail popup could not be closed after download error (url={page.url}).')
                else:
                    close_detail(page, cfg, strict=True)
                    consecutive_errors = 0
                if attempted % 25 == 0:
                    export_manifest(db,dest)
                if not args.all and attempted >= args.limit:
                    print('Trial limit reached.')
                    return
            prior = [r[0] for r in current]
            next_rows = advance_page(page, cfg, prior, args.manual_pages)
            if next_rows is None:
                return
            current = next_rows
            page_no += 1
    finally:
        export_manifest(db,dest)
        total = db.execute('SELECT COUNT(*) FROM records').fetchone()[0]
        print(f'\nVisited this run: {len(seen)}; recorded total: {total}; attempted: {attempted}; new files OK: {successes}; elapsed: {time.monotonic()-start:.1f}s')
        print(f'Manifest: {dest / "manifest.jsonl"}')
        db.close()


def main():
    ap = argparse.ArgumentParser(description='VOV UI downloader, authorized read-only use.')
    ap.add_argument('--setup',action='store_true',help='Calibrate UI selectors by clicking three controls.')
    ap.add_argument('--mode',choices=MODES,default='docs')
    group=ap.add_mutually_exclusive_group()
    group.add_argument('--limit',type=int,default=3,help='Max new records per run (default 3).')
    group.add_argument('--all',action='store_true',help='Process all accessible records, sequentially.')
    ap.add_argument('--delay',type=float,default=1.5,help='Pause after each file; minimum 1 second.')
    ap.add_argument('--output',default=str(ROOT/'data'))
    ap.add_argument('--manual-pages',action='store_true')
    ap.add_argument('--skip-errors',action='store_true',help='Skip files previously marked error or unavailable instead of retrying them.')
    ap.add_argument('--url',help='Optional internal URL, entered locally only.')
    args=ap.parse_args()
    if args.delay < 1 or args.limit < 1:
        ap.error('Use --delay >= 1 and --limit >= 1.')
    cfg = None
    if not args.setup:
        if not CONFIG.exists():
            ap.error('Run python collector.py --setup first.')
        try:
            cfg = json.loads(CONFIG.read_text(encoding='utf-8'))
        except Exception as e:
            ap.error(f'Invalid selectors.json ({e}). Run python collector.py --setup first.')
        required = ('row_selector', 'open_selector', 'close_selector', 'identity_cells', 'title_cell')
        missing_keys = [k for k in required if k not in cfg]
        if missing_keys:
            ap.error(f'selectors.json is incomplete (missing {", ".join(missing_keys)}). Run python collector.py --setup first.')
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=False, args=['--start-maximized'])
        context=browser.new_context(accept_downloads=True, no_viewport=True)
        page=context.new_page()
        if args.url:
            page.goto(args.url,wait_until='domcontentloaded')
        input('Open the VOV website in this browser, log in manually, open the FIRST page of the authorized list, then press Enter here. ')
        try:
            if args.setup:
                setup(page)
            else:
                collect(page, cfg, args)
        finally:
            context.close()
            browser.close()

if __name__=='__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\nStopped by user. Completed downloads remain saved.')
    except Exception as e:
        print(f'\nStopped: {e}',file=sys.stderr)
        sys.exit(1)
