import difflib
import io
import json
import os
import re
import subprocess
import tempfile
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageEnhance, ImageOps

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OCR_WORKER = os.path.join(BASE_DIR, '_ocr_worker.js')

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept-Language': 'id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7'
}

PURE_GARBAGE_TOKENS = {
    'ii', 'iii', 'fii', 'fr', 'gr', 'jj', 'lj', 'qq', 'gy', 'fi', 'ij',
    'ee', 'oo', 'ssj', 'cc', 'bb', 'ww', 'nn', 'mm', 'rr', 'tt', 'dd', 'war',
    'harl', 'hari', 'besok', 'babak'
}

OCR_FIX_MAP = {
    'bodo/climt': 'Bodø/Glimt',
    'bodo/glimt': 'Bodø/Glimt',
    'bodoglimt': 'Bodø/Glimt',
    'climt': 'Bodø/Glimt',
    'ask': 'LASK',
    'lask': 'LASK',
    'fcporo': 'FC Porto',
    'fc poro': 'FC Porto',
    'poro': 'FC Porto',
    'mancity': 'Manchester City',
    'man city': 'Manchester City',
    'rbleiprig': 'RB Leipzig',
    'rbleipzig': 'RB Leipzig',
    'leiprig': 'RB Leipzig',
    'realmadrid': 'Real Madrid',
    'psveindhoven': 'PSV Eindhoven',
    'real batis': 'Real Betis',
    'batis': 'Real Betis',
    'dortmund': 'Borussia Dortmund',
    'aekathens': 'AEK Athens',
    'astonvilla': 'Aston Villa',
    'slovanbratislava': 'Slovan Bratislava',
    'realbetis': 'Real Betis',
    'feyenoord': 'Feyenoord',
    'psc': 'Paris Saint-Germain',
    'psg': 'Paris Saint-Germain',
    'bayern miinchen': 'Bayern München',
    'bayern munchen': 'Bayern München',
    'fenerbahce': 'Fenerbahçe',
    'atletico madrid': 'Atlético Madrid',
    'rome': 'Roma',
}

IGNORE_LINE_KEYWORDS = [
    'babak', 'besok', 'hari ini', 'kemarin', 'today', 'tomorrow', 'yesterday',
    'matchday', 'round', 'champions league', 'europa', 'premier league', 'la liga',
    'serie a', 'bundesliga', 'ligue 1', 'jadwal', 'pertandingan', 'skor'
]


def preprocess_image_bytes(image_bytes: bytes):
    """Upscale 3x, handle dark-mode inversion, and boost contrast for crisp OCR."""
    img = Image.open(io.BytesIO(image_bytes))
    if img.mode in ('RGBA', 'LA', 'P'):
        bg = Image.new('RGB', img.size, (255, 255, 255))
        if img.mode == 'P':
            img = img.convert('RGBA')
        bg.paste(img, mask=img.split()[-1] if 'A' in img.mode else None)
        img = bg
    else:
        img = img.convert('RGB')

    gray = img.convert('L')
    pixels = list(gray.get_flattened_data()) if hasattr(gray, 'get_flattened_data') else list(gray.getdata())
    avg_brightness = sum(pixels[::20]) / max(1, len(pixels[::20]))
    if avg_brightness < 115:
        gray = ImageOps.invert(gray)

    scale = 3 if gray.width < 950 else (2 if gray.width < 1600 else 1)
    if scale > 1:
        gray = gray.resize((gray.width * scale, gray.height * scale), Image.Resampling.LANCZOS)

    gray = ImageEnhance.Contrast(gray).enhance(1.85)
    gray = ImageEnhance.Sharpness(gray).enhance(1.4)

    fd, temp_path = tempfile.mkstemp(suffix='.png', prefix='ocr_')
    os.close(fd)
    gray.save(temp_path)
    return temp_path, gray.width, gray.height


def run_node_tesseract(image_path: str) -> dict:
    proc = subprocess.run(
        ['node', OCR_WORKER, image_path],
        cwd=BASE_DIR,
        capture_output=True,
        text=True,
        encoding='utf-8',
        timeout=45
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr or proc.stdout or 'Tesseract worker failed')
    data = json.loads(proc.stdout.strip())
    if 'error' in data:
        raise RuntimeError(data['error'])
    return data


def split_camel_case(text: str) -> str:
    s = re.sub(r'([a-z])([A-Z])', r'\1 \2', text)
    s = re.sub(r'([A-Z]{2,})([A-Z][a-z])', r'\1 \2', s)
    return s


def strip_logo_noise(raw: str, side: str = 'left') -> str:
    s = re.sub(r'[^\w\s/\-øØéÉäÄöÖüÜåÅçÇñÑ]', ' ', raw)
    s = split_camel_case(s)
    tokens = [t for t in s.split() if t]

    cleaned = []
    for t in tokens:
        tl = t.lower()
        if len(tl) == 1 and not tl.isdigit():
            continue
        if tl in PURE_GARBAGE_TOKENS:
            continue
        if tl.isdigit() and len(tokens) > 1:
            continue
        cleaned.append(t)

    if side == 'left' and cleaned and len(cleaned) > 1 and len(cleaned[-1]) <= 2 and cleaned[-1].lower() not in ('fc', 'sc', 'ac', 'cf', 'fk', 'cp'):
        if cleaned[-1].lower() in ('fr', 'gr', 'ii', 'it', 'et', 'al'):
            cleaned.pop()
    if side == 'right' and cleaned and len(cleaned) > 1 and len(cleaned[0]) <= 2 and cleaned[0].lower() not in ('fc', 'sc', 'ac', 'cf', 'rb', 'as', 'ac', 'ss'):
        if cleaned[0].lower() in ('fr', 'gr', 'ii', 'it', 'et', 'al', 'fi', 'ci'):
            cleaned.pop(0)

    joined = ' '.join(cleaned).strip()
    low = joined.lower()
    if low in OCR_FIX_MAP:
        return OCR_FIX_MAP[low]
    for k, v in OCR_FIX_MAP.items():
        if len(k) >= 4 and (low == k or difflib.SequenceMatcher(None, low, k).ratio() >= 0.80):
            return v
    return joined


def fotmob_resolve_team(raw_name: str) -> str:
    if not raw_name or len(raw_name) < 2:
        return raw_name
    low = raw_name.lower().strip()
    if low in OCR_FIX_MAP:
        return OCR_FIX_MAP[low]

    candidates_to_try = [raw_name]
    # Also try fixing 'ii' -> 'u' (e.g. Miinchen -> Munchen) and trying every word >= 4 chars
    fixed_ii = re.sub(r'ii', 'u', raw_name)
    if fixed_ii != raw_name:
        candidates_to_try.append(fixed_ii)
    words = [w for w in raw_name.split() if len(w) >= 4]
    for w in sorted(words, key=len, reverse=True):
        if w not in candidates_to_try:
            candidates_to_try.append(w)

    best_name = raw_name
    best_ratio = 0.0

    for query in candidates_to_try[:3]:
        clean_q = re.sub(r'[^\w\s]', ' ', query).strip()
        if not clean_q:
            continue
        url = f"https://www.fotmob.com/api/data/search/suggest?term={urllib.parse.quote(clean_q)}"
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode('utf-8'))
            teams = [
                item for group in data
                for item in group.get('suggestions', [])
                if item.get('type') == 'team'
            ]
            if teams:
                for t in teams[:5]:
                    tname = t.get('name', '')
                    ratio = difflib.SequenceMatcher(None, raw_name.lower(), tname.lower()).ratio()
                    if clean_q.lower() in tname.lower() or tname.lower() in raw_name.lower():
                        ratio += 0.25
                    score_bonus = min(0.18, (t.get('score', 0) or 0) / 2200000.0)
                    total = ratio + score_bonus
                    if total > best_ratio:
                        best_ratio = total
                        best_name = tname
                if best_ratio >= 0.72:
                    return best_name
        except Exception:
            pass
    return best_name


def normalize_time_token(tok: str) -> str:
    tok = tok.strip()
    if tok in ('-', '–', '—') or tok.lower().startswith('vs'):
        return '03.00'
    norm = tok.replace(':', '.').replace(',', '.')
    norm = re.sub(r'[oO]', '0', norm)
    if re.match(r'^0{2}[a-zA-Z0-9][5sS]$', norm):
        return '00.45'
    if re.match(r'^\d{4}$', norm):
        return f"{norm[:2]}.{norm[2:]}"
    if re.match(r'^\d{1,2}\.\d{2}$', norm):
        return norm
    return '03.00'


SEP_REGEX = re.compile(
    r'(?:\s|^|[@#()\[\]|*•])('
    r'[0-2oO][0-9oO]?[:.,][0-5oO][0-9oO]'  # 00.45, 03:00, 03,00, O3.00, 03.0O
    r'|[oO0]{2}[a-zA-Z0-9][5sS]'           # o0n5, o0u5, oous
    r'|[012][0-9oO][0-5oO][0-9oO]'         # 0045, 0300
    r'|\bvs\.?\b'                          # vs / vs.
    r')|(?:\s)([-–—])(?:\s)',
    re.IGNORECASE
)


def parse_tsv_spatial(words: list, img_w: int, img_h: int):
    """
    Spatial geometric extractor for FotMob & two-column match screenshots.
    Uses word (x, y, w, h) coordinates so stacked '+1 hari / 03.00' and club logos never break row extraction.
    """
    if not words or img_w <= 0 or img_h <= 0:
        return []

    # Filter tiny punctuation noise (width & height tiny dots)
    valid_words = [
        w for w in words
        if not (w['w'] < 12 and w['h'] < 12 and len(w['text']) <= 2)
    ]
    if not valid_words:
        return []

    # Step 1: Detect the Center Corridor (logos + time/+1 hari)
    # In two-column fixture cards, Home team words end strictly left of Center Corridor,
    # and Away team words start strictly right of Center Corridor.
    # Let's check candidate center split: look for words that sit near horizontal middle (35%..65%)
    # and look for aligned left-edges on right side (55%..78%) and right-edges on left side (22%..45%).
    right_side_starts = [w['x'] for w in valid_words if 0.56 * img_w <= w['x'] <= 0.78 * img_w and len(w['text']) >= 3 and re.search(r'[A-Za-z]', w['text'])]
    left_side_ends = [w['x'] + w['w'] for w in valid_words if 0.22 * img_w <= (w['x'] + w['w']) <= 0.44 * img_w and len(w['text']) >= 3 and re.search(r'[A-Za-z]', w['text'])]

    if len(right_side_starts) < 2 or len(left_side_ends) < 2:
        return []

    # Find modal cluster of Away start X and Home end X (within ±25px bucket)
    def modal_cluster(vals, bucket=25):
        best_c, best_cnt = None, 0
        for v in vals:
            cnt = sum(1 for x in vals if abs(x - v) <= bucket)
            if cnt > best_cnt:
                best_cnt = cnt
                best_c = v
        return best_c, best_cnt

    away_x_min, away_cnt = modal_cluster(right_side_starts, bucket=30)
    home_x_max, home_cnt = modal_cluster(left_side_ends, bucket=30)

    if away_cnt < 2 or home_cnt < 2 or (away_x_min - home_x_max) < 0.15 * img_w:
        return []

    # Allow slight tolerance for multi-word home/away names
    home_cutoff = home_x_max + int(0.02 * img_w)
    away_cutoff = away_x_min - int(0.02 * img_w)

    # Step 2: Cluster words into horizontal Match Bands by Y-center
    # Notice consecutive matches are spaced further apart vertically than "+1 hari" above "03.00" inside the same match.
    # Use only Team words (strictly left of home_cutoff or right of away_cutoff) to anchor each match Y-row!
    anchor_words = [
        w for w in valid_words
        if ((w['x'] + w['w']) <= home_cutoff or w['x'] >= away_cutoff)
        and re.search(r'[A-Za-z]{2,}', w['text'])
        and w['text'].lower() not in ('babak', 'besok', 'hari', 'ini', 'kemarin', 'today', 'tomorrow')
    ]
    if not anchor_words:
        return []

    anchor_words.sort(key=lambda w: w['y'])
    heights = sorted([w['h'] for w in anchor_words])
    median_h = heights[len(heights) // 2] if heights else 32
    row_tol = max(28, min(95, int(median_h * 2.3)))
    bands = []
    for w in anchor_words:
        yc = w['y'] + w['h'] / 2.0
        if not bands or abs(yc - bands[-1]['yc']) > row_tol:
            bands.append({'yc': yc, 'y_min': w['y'], 'y_max': w['y'] + w['h'], 'words': [w]})
        else:
            bands[-1]['words'].append(w)
            bands[-1]['y_min'] = min(bands[-1]['y_min'], w['y'])
            bands[-1]['y_max'] = max(bands[-1]['y_max'], w['y'] + w['h'])
            bands[-1]['yc'] = sum(x['y'] + x['h'] / 2.0 for x in bands[-1]['words']) / len(bands[-1]['words'])

    fixtures = []
    for b in bands:
        left_words = sorted([w for w in b['words'] if (w['x'] + w['w']) <= home_cutoff], key=lambda w: w['x'])
        right_words = sorted([w for w in b['words'] if w['x'] >= away_cutoff], key=lambda w: w['x'])

        if not left_words or not right_words:
            continue

        home_raw = ' '.join(w['text'] for w in left_words)
        away_raw = ' '.join(w['text'] for w in right_words)

        home = strip_logo_noise(home_raw, 'left')
        away = strip_logo_noise(away_raw, 'right')

        if len(home) < 2 or len(away) < 2:
            continue

        # Extract time from Center Corridor within vertical vicinity of this match band
        mid_pad = max(24, int(median_h * 1.6))
        mid_words = sorted([
            w for w in valid_words
            if w['x'] > home_cutoff and (w['x'] + w['w']) < away_cutoff
            and (b['y_min'] - mid_pad) <= (w['y'] + w['h'] / 2.0) <= (b['y_max'] + mid_pad)
        ], key=lambda w: (w['y'], w['x']))

        mid_text = ' '.join(w['text'] for w in mid_words)
        time_str = '03.00'
        tm = re.search(r'([0-2oO][0-9oO]?[:.,][0-5oO][0-9oO]|[oO0]{2}[a-zA-Z0-9][5sS]|[012]\d[0-5]\d)', mid_text)
        if tm:
            time_str = normalize_time_token(tm.group(1))
        else:
            if re.search(r'\b00\b', mid_text) and re.search(r'(45|oe|u5|n5|as)', mid_text, re.I):
                time_str = '00.45'
            elif re.search(r'\b03\b', mid_text) or re.search(r'\baon\b', mid_text, re.I):
                time_str = '03.00'

        fixtures.append({'home': home, 'time': time_str, 'away': away})

    return fixtures


def parse_fixture_ocr_text(text: str, resolve_with_fotmob: bool = True):
    """Extract [{home, time, away}] from single-line or stacked multi-line OCR text."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    raw_fixtures = []

    i = 0
    while i < len(lines):
        line = lines[i]
        low = line.lower()

        m = SEP_REGEX.search(line)
        if m:
            grp_idx = 1 if m.group(1) is not None else 2
            left_part = line[:m.start(grp_idx)].strip()
            sep_tok = normalize_time_token(m.group(grp_idx))
            right_part = line[m.end(grp_idx):].strip()

            home = strip_logo_noise(left_part, 'left')
            away = strip_logo_noise(right_part, 'right')
            if len(home) >= 2 and len(away) >= 2:
                raw_fixtures.append({'home': home, 'time': sep_tok, 'away': away})
                i += 1
                continue

        if i + 2 < len(lines):
            mid = lines[i + 1].strip()
            if re.match(r'^[@#()\[\]|*\s]*([0-2oO][0-9oO]?[:.,][0-5oO][0-9oO]|[oO0]{2}[a-zA-Z0-9][5sS]|[012]\d[0-5]\d|vs\.?|[-–—])[@#()\[\]|*\s]*$', mid, re.IGNORECASE):
                home = strip_logo_noise(line, 'left')
                away = strip_logo_noise(lines[i + 2], 'right')
                if len(home) >= 2 and len(away) >= 2 and not any(kw in low for kw in IGNORE_LINE_KEYWORDS):
                    raw_fixtures.append({'home': home, 'time': normalize_time_token(mid), 'away': away})
                    i += 3
                    continue

        i += 1

    if resolve_with_fotmob and raw_fixtures:
        raw_fixtures = resolve_fixtures_parallel(raw_fixtures)

    return raw_fixtures


def resolve_fixtures_parallel(fixtures: list) -> list:
    def _resolve_pair(item):
        return {
            'home': fotmob_resolve_team(item['home']),
            'time': item['time'],
            'away': fotmob_resolve_team(item['away'])
        }
    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(_resolve_pair, fixtures))


def ocr_image_bytes(image_bytes: bytes, resolve_with_fotmob: bool = True):
    temp_path = None
    try:
        temp_path, img_w, img_h = preprocess_image_bytes(image_bytes)
        ocr_out = run_node_tesseract(temp_path)
        raw_text = ocr_out.get('text', '')
        words = ocr_out.get('words', [])

        # Primary: Spatial geometric TSV parser (handles FotMob +1 hari, logos, stacked times!)
        spatial_fixtures = parse_tsv_spatial(words, img_w, img_h)
        # Secondary: Text line parser
        line_fixtures = parse_fixture_ocr_text(raw_text, resolve_with_fotmob=False)

        fixtures = spatial_fixtures if len(spatial_fixtures) >= len(line_fixtures) else line_fixtures
        if resolve_with_fotmob and fixtures:
            fixtures = resolve_fixtures_parallel(fixtures)

        return {
            'raw_text': raw_text,
            'fixtures': fixtures,
            'count': len(fixtures)
        }
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except Exception:
                pass
