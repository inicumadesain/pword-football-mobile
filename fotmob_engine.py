import json
import math
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from market_intelligence import fetch_and_evaluate_market
from prediction_ledger import save_prediction
from prediction_validator import (
    MODEL_VERSION,
    largest_remainder_round_100,
    select_consistent_markets,
    validate_prediction,
)

try:
    from sports_skills import betting as ss_betting
    from sports_skills import news as ss_news
    HAS_SPORTS_SKILLS = True
except Exception:
    HAS_SPORTS_SKILLS = False

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept-Language': 'id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7'
}

# League strength multipliers (used to normalize domestic goal inflation across tiers)
LEAGUE_TIER_WEIGHT = {
    47: 1.15,   # Premier League
    87: 1.13,   # La Liga
    54: 1.11,   # Bundesliga
    55: 1.10,   # Serie A
    53: 1.06,   # Ligue 1
    61: 1.00,   # Primeira Liga
    57: 0.99,   # Eredivisie
    71: 0.97,   # Super Lig
    48: 0.96,   # Championship
    59: 0.90,   # Eliteserien
    38: 0.90,   # Austrian Bundesliga
    135: 0.89,  # Super League Greece
    176: 0.86,  # Slovakia Nike Liga
}


def fetch_json(url, timeout=10):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8'))


def search_suggest(term):
    clean = re.sub(r'[^\w\s/\-]', ' ', term).strip()
    url = f"https://www.fotmob.com/api/data/search/suggest?term={urllib.parse.quote(clean)}"
    try:
        data = fetch_json(url)
        teams, matches = [], []
        for group in data:
            for item in group.get('suggestions', []):
                if item.get('type') == 'team':
                    teams.append(item)
                elif item.get('type') == 'match':
                    matches.append(item)
        return {'teams': teams, 'matches': matches}
    except Exception as e:
        print(f"Error suggest {term}: {e}")
        return {'teams': [], 'matches': []}


def find_match_id_from_team_data(team_data, opponent_name):
    if not team_data:
        return None
    fixtures = team_data.get('fixtures', {}).get('allFixtures', {}).get('fixtures', [])
    opp_clean = opponent_name.lower().replace('/', ' ')
    opp_words = [w for w in opp_clean.split() if len(w) > 2]
    # Prefer most recent or upcoming match between the two
    candidates = []
    for f in fixtures:
        h = f.get('home', {}).get('name', '').lower()
        a = f.get('away', {}).get('name', '').lower()
        if any(w in h or w in a for w in opp_words):
            candidates.append(f)
    if candidates:
        # Prefer upcoming or latest match
        upcoming = [c for c in candidates if not c.get('status', {}).get('finished')]
        chosen = upcoming[0] if upcoming else candidates[-1]
        return chosen.get('id')
    return None


def get_match_full_details(match_id):
    if not match_id:
        return None
    url = f"https://www.fotmob.com/api/data/matchDetails?matchId={match_id}"
    try:
        return fetch_json(url)
    except Exception:
        return None


def get_team_overview(team_id):
    if not team_id:
        return None
    url = f"https://www.fotmob.com/api/data/teams?id={team_id}"
    try:
        return fetch_json(url)
    except Exception:
        return None


def fetch_google_news_for_match(home_name, away_name):
    """Use installed sports_skills.news module to pull latest news for both teams."""
    if not HAS_SPORTS_SKILLS:
        return []
    articles = []
    try:
        res_id = ss_news.fetch_feed(
            google_news=True,
            query=f"{home_name} {away_name}",
            language="id",
            country="ID",
            sort_by_date=True
        )
        items = res_id.get('data', {}).get('items', []) or res_id.get('items', [])
        if not items:
            res_en = ss_news.fetch_feed(
                google_news=True,
                query=f"{home_name} vs {away_name}",
                language="en-US",
                country="US",
                sort_by_date=True
            )
            items = res_en.get('data', {}).get('items', []) or res_en.get('items', [])
        for it in (items or [])[:4]:
            title = it.get('title', '').strip()
            link = it.get('link', '')
            pub = it.get('published', '')
            if title:
                articles.append({'title': title, 'link': link, 'published': pub, 'source': 'Google News'})
    except Exception:
        pass
    return articles


def _parse_utc(utc_str: str | None):
    if not utc_str:
        return None
    try:
        return datetime.fromisoformat(utc_str.replace('Z', '+00:00'))
    except Exception:
        return None


def extract_team_metrics(team_data, team_id, before_utc=None):
    """Extract time-decayed form, home/away splits, season xG, rest days, and streaks from FotMob."""
    if not team_data:
        return {
            'name': '', 'league_id': 0, 'league_name': '', 'tier': 1.0,
            'rank': 10, 'gd_per_game': 0.0, 'rest_days': None,
            'season_xg_pg': None, 'season_xga_pg': None,
            'all': {'n': 0, 'w': 0, 'd': 0, 'l': 0, 'gf': 1.2, 'ga': 1.2, 'cs': 0.25, 'o25': 0.5, 'form_str': []},
            'home': {'n': 0, 'w': 0, 'd': 0, 'l': 0, 'gf': 1.35, 'ga': 1.0, 'cs': 0.3, 'o15_team': 0.45},
            'away': {'n': 0, 'w': 0, 'd': 0, 'l': 0, 'gf': 1.05, 'ga': 1.35, 'cs': 0.2, 'o15_team': 0.35},
            'unbeaten_streak': 0, 'win_streak': 0, 'winless_streak': 0, 'lose_streak': 0,
            'recent_matches': []
        }

    details = team_data.get('details', {})
    overview = team_data.get('overview', {})
    tid_str = str(team_id)

    # Extract league rank, tier, and season xG / xGA per game (if available)
    league_id = 0
    league_name = ''
    rank = 8
    gd_per_game = 0.0
    season_xg_pg = None
    season_xga_pg = None
    tables = overview.get('table', []) or []
    if tables and isinstance(tables, list):
        first_tbl = tables[0].get('data', {})
        league_id = first_tbl.get('leagueId', 0) or 0
        league_name = first_tbl.get('leagueName', '') or ''
        tbl_dict = first_tbl.get('table', {}) or {}
        for row in tbl_dict.get('all', []) or []:
            if str(row.get('id')) == tid_str:
                rank = row.get('idx', 8) or 8
                played = max(1, row.get('played', 1) or 1)
                gd_per_game = (row.get('goalConDiff', 0) or 0) / played
                break
        for xrow in tbl_dict.get('xg', []) or []:
            if str(xrow.get('id')) == tid_str:
                x_played = xrow.get('played') or 0
                if x_played > 0 and xrow.get('xg') is not None and xrow.get('xgConceded') is not None:
                    season_xg_pg = round(float(xrow['xg']) / x_played, 2)
                    season_xga_pg = round(float(xrow['xgConceded']) / x_played, 2)
                break

    tier = LEAGUE_TIER_WEIGHT.get(league_id, 0.95)

    all_fix = team_data.get('fixtures', {}).get('allFixtures', {}).get('fixtures', []) or []
    finished = []
    for f in all_fix:
        st = f.get('status', {})
        if not st.get('finished'):
            continue
        utc = st.get('utcTime', '')
        if before_utc and utc and utc >= before_utc:
            continue
        finished.append(f)

    # Sort chronologically ascending
    finished.sort(key=lambda x: x.get('status', {}).get('utcTime', ''))

    # Rest days since last finished match before target kickoff
    rest_days = None
    if finished:
        last_dt = _parse_utc(finished[-1].get('status', {}).get('utcTime'))
        ref_dt = _parse_utc(before_utc) or datetime.now(timezone.utc)
        if last_dt and ref_dt and ref_dt >= last_dt:
            rest_days = round((ref_dt - last_dt).total_seconds() / 86400.0, 1)

    def summarize(games):
        if not games:
            return {'n': 0, 'w': 0, 'd': 0, 'l': 0, 'gf': 1.2, 'ga': 1.2, 'cs': 0.25, 'o25': 0.5, 'o15_team': 0.4, 'btts': 0.5, 'form_str': []}
        w = d = l = cs = o25 = o15_t = btts = 0
        w_gf = w_ga = w_sum = 0.0
        form_chars = []
        n = len(games)
        for idx, g in enumerate(games):
            # Exponential time-decay: newest game (idx == n-1) gets weight 1.0
            age = (n - 1) - idx
            wt = math.exp(-0.18 * age)
            hs = g.get('home', {}).get('score', 0) or 0
            aws = g.get('away', {}).get('score', 0) or 0
            is_h = str(g.get('home', {}).get('id')) == tid_str
            my_g, opp_g = (hs, aws) if is_h else (aws, hs)
            w_gf += my_g * wt
            w_ga += opp_g * wt
            w_sum += wt
            if my_g > opp_g:
                w += 1
                form_chars.append('W')
            elif my_g == opp_g:
                d += 1
                form_chars.append('D')
            else:
                l += 1
                form_chars.append('L')
            if opp_g == 0:
                cs += 1
            if my_g + opp_g >= 3:
                o25 += 1
            if my_g >= 2:
                o15_t += 1
            if my_g >= 1 and opp_g >= 1:
                btts += 1
        return {
            'n': n, 'w': w, 'd': d, 'l': l,
            'gf': round(w_gf / max(1e-6, w_sum), 2), 'ga': round(w_ga / max(1e-6, w_sum), 2),
            'cs': round(cs / n, 2), 'o25': round(o25 / n, 2),
            'o15_team': round(o15_t / n, 2), 'btts': round(btts / n, 2),
            'form_str': form_chars
        }

    last_8 = finished[-8:]
    home_games = [g for g in finished if str(g.get('home', {}).get('id')) == tid_str][-6:]
    away_games = [g for g in finished if str(g.get('away', {}).get('id')) == tid_str][-6:]

    # Streaks (from most recent backwards)
    unbeaten = win_st = winless = lose_st = 0
    for g in reversed(finished):
        hs = g.get('home', {}).get('score', 0) or 0
        aws = g.get('away', {}).get('score', 0) or 0
        is_h = str(g.get('home', {}).get('id')) == tid_str
        my_g, opp_g = (hs, aws) if is_h else (aws, hs)
        if my_g >= opp_g:
            if winless == 0 and lose_st == 0:
                unbeaten += 1
            else:
                break
        else:
            break
    for g in reversed(finished):
        hs = g.get('home', {}).get('score', 0) or 0
        aws = g.get('away', {}).get('score', 0) or 0
        is_h = str(g.get('home', {}).get('id')) == tid_str
        my_g, opp_g = (hs, aws) if is_h else (aws, hs)
        if my_g > opp_g:
            win_st += 1
        else:
            break
    for g in reversed(finished):
        hs = g.get('home', {}).get('score', 0) or 0
        aws = g.get('away', {}).get('score', 0) or 0
        is_h = str(g.get('home', {}).get('id')) == tid_str
        my_g, opp_g = (hs, aws) if is_h else (aws, hs)
        if my_g <= opp_g:
            winless += 1
        else:
            break
    for g in reversed(finished):
        hs = g.get('home', {}).get('score', 0) or 0
        aws = g.get('away', {}).get('score', 0) or 0
        is_h = str(g.get('home', {}).get('id')) == tid_str
        my_g, opp_g = (hs, aws) if is_h else (aws, hs)
        if my_g < opp_g:
            lose_st += 1
        else:
            break

    recent_list = []
    for g in reversed(finished[-5:]):
        recent_list.append(
            f"{g.get('home', {}).get('name')} {g.get('home', {}).get('score', 0)}-{g.get('away', {}).get('score', 0)} {g.get('away', {}).get('name')} ({g.get('tournament', {}).get('name', '')})"
        )

    return {
        'name': details.get('name', ''),
        'league_id': league_id,
        'league_name': league_name,
        'tier': tier,
        'rank': rank,
        'gd_per_game': round(gd_per_game, 2),
        'rest_days': rest_days,
        'season_xg_pg': season_xg_pg,
        'season_xga_pg': season_xga_pg,
        'all': summarize(last_8),
        'home': summarize(home_games),
        'away': summarize(away_games),
        'unbeaten_streak': unbeaten,
        'win_streak': win_st,
        'winless_streak': winless,
        'lose_streak': lose_st,
        'recent_matches': recent_list
    }


def poisson_pmf(lam, k):
    return (lam ** k * math.exp(-lam)) / math.factorial(k)


def dixon_coles_tau(x, y, lam_h, lam_a, rho=-0.07):
    if x == 0 and y == 0:
        return max(0.01, 1.0 - lam_h * lam_a * rho)
    if x == 0 and y == 1:
        return max(0.01, 1.0 + lam_h * rho)
    if x == 1 and y == 0:
        return max(0.01, 1.0 + lam_a * rho)
    if x == 1 and y == 1:
        return max(0.01, 1.0 - rho)
    return 1.0


def compute_quantitative_model(hm, am, h2h_summary=None):
    """Compute Dixon-Coles Bivariate Poisson probabilities using Home/Away splits, Tier, Rank, and H2H."""
    # Phase 2: Blend venue-specific stats (60%), time-decayed overall (40%), and verified season xG (30%)
    h_gf_raw = 0.60 * hm['home']['gf'] + 0.40 * hm['all']['gf']
    a_ga_raw = 0.60 * am['away']['ga'] + 0.40 * am['all']['ga']
    a_gf_raw = 0.60 * am['away']['gf'] + 0.40 * am['all']['gf']
    h_ga_raw = 0.60 * hm['home']['ga'] + 0.40 * hm['all']['ga']

    if hm.get('season_xg_pg') is not None and hm.get('season_xga_pg') is not None:
        h_gf_raw = 0.70 * h_gf_raw + 0.30 * hm['season_xg_pg']
        h_ga_raw = 0.70 * h_ga_raw + 0.30 * hm['season_xga_pg']
    if am.get('season_xg_pg') is not None and am.get('season_xga_pg') is not None:
        a_gf_raw = 0.70 * a_gf_raw + 0.30 * am['season_xg_pg']
        a_ga_raw = 0.70 * a_ga_raw + 0.30 * am['season_xga_pg']

    h_att = h_gf_raw * hm['tier']
    a_def = a_ga_raw / max(0.85, am['tier'])

    a_att = a_gf_raw * am['tier']
    h_def = h_ga_raw / max(0.85, hm['tier'])

    # Base expected goals with home pitch advantage
    lam_h = ((h_att + a_def) / 2.0) * 1.07
    lam_a = ((a_att + h_def) / 2.0) * 0.93

    # Tier gap & GD dominance adjustment
    tier_diff = hm['tier'] - am['tier']
    gd_diff = hm['gd_per_game'] - am['gd_per_game']
    lam_h *= (1.0 + 0.35 * tier_diff + 0.08 * max(-1.5, min(1.5, gd_diff)))
    lam_a *= (1.0 - 0.30 * tier_diff - 0.06 * max(-1.5, min(1.5, gd_diff)))

    # Phase 2: Rest days / fixture congestion adjustment
    hr, ar = hm.get('rest_days'), am.get('rest_days')
    if hr is not None and ar is not None:
        if hr <= 3.2 and ar >= 5.5:
            lam_h *= 0.96
            lam_a *= 1.03
        elif ar <= 3.2 and hr >= 5.5:
            lam_a *= 0.96
            lam_h *= 1.03

    # Unbeaten / Winless momentum nudge
    if hm['win_streak'] >= 4:
        lam_h *= 1.06
    if am['winless_streak'] >= 4:
        lam_h *= 1.08
        lam_a *= 0.90
    if am['unbeaten_streak'] >= 6 and am['away']['l'] == 0:
        # Solid away team like Dortmund
        lam_h *= 0.92
        lam_a *= 1.05
    if hm['winless_streak'] >= 4:
        lam_h *= 0.88
        lam_a *= 1.08

    # Clamp realistic football bounds
    lam_h = max(0.45, min(3.40, lam_h))
    lam_a = max(0.35, min(2.80, lam_a))

    # Build 7x7 score matrix with Dixon-Coles adjustment & normalize
    matrix = [[0.0] * 7 for _ in range(7)]
    total_mass = 0.0
    for i in range(7):
        for j in range(7):
            p = poisson_pmf(lam_h, i) * poisson_pmf(lam_a, j) * dixon_coles_tau(i, j, lam_h, lam_a)
            matrix[i][j] = p
            total_mass += p

    pw = pd = pl = p_o15 = p_o25 = p_o35 = p_btts = p_h_o15 = p_a_o15 = p_h_hc15 = p_a_hc15 = 0.0
    top_scores = []

    for i in range(7):
        for j in range(7):
            p = matrix[i][j] / total_mass
            matrix[i][j] = p
            top_scores.append((p, f"{i} - {j}"))
            if i > j:
                pw += p
            elif i == j:
                pd += p
            else:
                pl += p
            if i + j >= 2:
                p_o15 += p
            if i + j >= 3:
                p_o25 += p
            if i + j >= 4:
                p_o35 += p
            if i >= 1 and j >= 1:
                p_btts += p
            if i >= 2:
                p_h_o15 += p
            if j >= 2:
                p_a_o15 += p
            if i - j >= 2:
                p_h_hc15 += p
            if j - i >= 2:
                p_a_hc15 += p

    top_scores.sort(reverse=True)

    # Exact 100.0% normalization for 1X2 and O/U 2.5
    p1x2 = largest_remainder_round_100([pw * 100.0, pd * 100.0, pl * 100.0])
    po25_pair = largest_remainder_round_100([p_o25 * 100.0, (1.0 - p_o25) * 100.0])

    # Fair decimal odds via sports_skills.betting if available
    fair_odds = {
        'home': round(1.0 / max(0.05, pw), 2),
        'draw': round(1.0 / max(0.05, pd), 2),
        'away': round(1.0 / max(0.05, pl), 2),
        'over25': round(1.0 / max(0.05, p_o25), 2)
    }
    if HAS_SPORTS_SKILLS:
        try:
            res_o = ss_betting.convert_odds(odds=round(pw, 4), from_format="probability")
            dec = res_o.get('data', {}).get('decimal') or res_o.get('decimal')
            if dec:
                fair_odds['home'] = round(float(dec), 2)
        except Exception:
            pass

    return {
        '_matrix': matrix,
        'xg_home': round(lam_h, 2),
        'xg_away': round(lam_a, 2),
        'prob_home': p1x2[0],
        'prob_draw': p1x2[1],
        'prob_away': p1x2[2],
        'prob_over15': round(p_o15 * 100, 1),
        'prob_over25': po25_pair[0],
        'prob_under25': po25_pair[1],
        'prob_over35': round(p_o35 * 100, 1),
        'prob_btts': round(p_btts * 100, 1),
        'prob_home_over15': round(p_h_o15 * 100, 1),
        'prob_away_over15': round(p_a_o15 * 100, 1),
        'prob_home_hc15': round(p_h_hc15 * 100, 1),
        'prob_away_hc15': round(p_a_hc15 * 100, 1),
        'top_scores': [s[1] for s in top_scores[:3]],
        'fair_odds': fair_odds
    }


def generate_genz_analysis(home, away, hm, am, model, insights, oddspoll, news, h2h, metadata=None):
    """Build consistent, probability-calibrated picks, run Phase-1 validation, and craft Gen-Z commentary."""
    matrix = model.pop('_matrix')
    pw, pd, pl = model['prob_home'], model['prob_draw'], model['prob_away']
    o25, u25, btts = model['prob_over25'], model['prob_under25'], model['prob_btts']

    selection = select_consistent_markets(home, away, matrix, model, model['top_scores'])
    rekomendasi = selection['rekomendasi_utama']
    handicap = selection['handicap_pick']
    goal_pick = selection['analisis_gol']
    btts_text = selection['btts_label']
    pred_score = selection['prediksi_skor']
    conf = selection['calibrated_confidence']

    # Set primary fair odds corresponding to selected pick probability
    model['fair_odds']['primary'] = round(100.0 / max(5.0, conf), 2)

    meta = metadata or {
        'model_version': MODEL_VERSION,
        'fetched_at': datetime.now(timezone.utc).isoformat(),
        'sources': ['fotmob'],
    }
    validation = validate_prediction(home, away, matrix, model, selection, meta)

    # Build Gen-Z Indonesian Narrative grounded in exact stats
    parts = []

    # Opening hook
    if pw >= 60:
        parts.append(
            f"Jujurly, {home} lagi mode gacor parah dan difavoritkan banget buat ngamanin 3 poin di kandang sendiri (win probability {pw:.0f}%)."
        )
    elif pl >= 45 and pl > pw:
        parts.append(
            f"Plot twist nih bestie: walaupun main tandang, {away} justru lebih diunggulkan secara statistik (win prob {pl:.0f}% vs {pw:.0f}%)."
        )
    else:
        parts.append(
            f"Ini bakal jadi duel sengit yang bikin deg-degan! Peluang {home} ({pw:.0f}%) vs {away} ({pl:.0f}%) sama-sama ketat dengan risiko imbang {pd:.0f}%."
        )

    # Home team real form
    h_form_str = "".join(hm['all']['form_str'][-5:]) or "N/A"
    if hm['win_streak'] >= 3:
        parts.append(
            f"{home} lagi on-fire dengan {hm['win_streak']} kemenangan beruntun (form: {h_form_str}) plus produktivitas kandang rata-rata {hm['home']['gf']} gol per laga."
        )
    elif hm['winless_streak'] >= 3:
        parts.append(
            f"Di kubu tuan rumah, {home} lagi agak ambyar nih karena udah {hm['winless_streak']} laga beruntun belum pernah menang (form: {h_form_str}), kebobolan rata-rata {hm['home']['ga']} gol di kandang."
        )
    else:
        parts.append(
            f"Performa {home} terbilang stabil di angka {hm['all']['w']}W-{hm['all']['d']}D-{hm['all']['l']}L (form: {h_form_str}), dengan rata-rata {hm['home']['gf']} gol dan kebobolan {hm['home']['ga']} gol saat main di markas sendiri."
        )

    # Away team real form
    a_form_str = "".join(am['all']['form_str'][-5:]) or "N/A"
    if am['unbeaten_streak'] >= 5 and am['away']['l'] == 0:
        parts.append(
            f"Tapi hati-hati, {away} nggak bisa diremehin karena mereka bawa rekor anti-kalah {am['unbeaten_streak']} pertandingan dan belum tersentuh kekalahan di laga tandang ({am['away']['w']}W-{am['away']['d']}D-0L, cuma kebobolan {am['away']['ga']} gol/laga). Fix bukan lawan enteng!"
        )
    elif am['winless_streak'] >= 3:
        parts.append(
            f"Sebaliknya, {away} lagi kena mental / paceklik kemenangan dalam {am['winless_streak']} laga terakhir (form: {a_form_str}) dan lini belakangnya rawan kebobolan {am['away']['ga']} gol per laga tandang."
        )
    elif am['win_streak'] >= 4:
        parts.append(
            f"Sementara {away} juga dateng bawa modal sangar: {am['win_streak']} win streak berturut-turut dengan rata-rata {am['away']['gf']} gol tiap away!"
        )
    else:
        parts.append(
            f"Untuk tim tamu, {away} nyatetin {am['all']['w']}W-{am['all']['d']}D-{am['all']['l']}L (form: {a_form_str}) dengan rata-rata cetak {am['away']['gf']} gol dan kebobolan {am['away']['ga']} gol pas tandang."
        )

    # H2H & Goal verdict
    h2h_sum = h2h.get('summary') if isinstance(h2h, dict) else None
    if h2h_sum and len(h2h_sum) == 3:
        parts.append(
            f"Rekam jejak H2H mencatat {home} menang {h2h_sum[0]}x, imbang {h2h_sum[1]}x, dan {away} menang {h2h_sum[2]}x."
        )

    if o25 >= 65:
        parts.append(
            f"Buat urusan gol, proyeksi xG ada di angka {model['xg_home']} - {model['xg_away']} (peluang Over 2.5 tembus {o25:.0f}%), fix cocok buat pecinta laga banjir gol!"
        )
    elif o25 <= 49:
        parts.append(
            f"Proyeksi xG menunjukkan laga bakal rapet ({model['xg_home']} - {model['xg_away']}), peluang tembus Over 2.5 cuma {o25:.0f}% — lebih realistis main di skor tipis atau Under 2.5!"
        )
    else:
        parts.append(
            f"Proyeksi xG seimbang di {model['xg_home']} - {model['xg_away']} dengan skor paling potensial {pred_score} (opsi lain: {', '.join(model['top_scores'][1:3])})."
        )

    if news:
        parts.append(f"Info update skuad & berita terbaru: \"{news[0]}\".")

    narasi_genz = " ".join(parts)

    return {
        'market_type': selection['market_type'],
        'goal_market': selection['goal_market'],
        'handicap_detail': selection['handicap_detail'],
        'rekomendasi_utama': rekomendasi,
        'handicap_pick': handicap,
        'analisis_gol': goal_pick,
        'prediksi_skor': pred_score,
        'skor_alternatif': model['top_scores'][:3],
        'btts': btts_text,
        'confidence': conf,
        'narasi': narasi_genz,
        'model_probs': model,
        'validation': validation,
    }


def analyze_fixture(home_name, away_name, custom_time="", save_to_ledger=True):
    """Search FotMob + sports-skills for BOTH clubs, compute Dixon-Coles Poisson model, and generate Gen-Z analysis."""
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_home = ex.submit(search_suggest, home_name)
        f_away = ex.submit(search_suggest, away_name)
        f_gnews = ex.submit(fetch_google_news_for_match, home_name, away_name)
        home_res = f_home.result()
        away_res = f_away.result()
        gnews_articles = f_gnews.result()

    home_team_info = home_res.get('teams', [{}])[0] if home_res.get('teams') else {}
    away_team_info = away_res.get('teams', [{}])[0] if away_res.get('teams') else {}

    home_id = home_team_info.get('id')
    away_id = away_team_info.get('id')

    # Fetch both team overviews in parallel
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_ht = ex.submit(get_team_overview, home_id)
        f_at = ex.submit(get_team_overview, away_id)
        home_team_data = f_ht.result()
        away_team_data = f_at.result()

    # Locate match_id
    match_id = None
    all_matches = home_res.get('matches', []) + away_res.get('matches', [])
    hc, ac = home_name.lower(), away_name.lower()
    for m in all_matches:
        h = m.get('homeTeamName', '').lower()
        a = m.get('awayTeamName', '').lower()
        if (hc in h or h in hc) and (ac in a or a in ac):
            match_id = m.get('id')
            break
        if any(w in h for w in hc.split() if len(w) > 2) and any(w in a for w in ac.split() if len(w) > 2):
            match_id = m.get('id')
            break

    if not match_id:
        match_id = find_match_id_from_team_data(home_team_data, away_name) or find_match_id_from_team_data(away_team_data, home_name)

    match_details = get_match_full_details(match_id) if match_id else None
    content = match_details.get('content', {}) if match_details else {}
    facts = content.get('matchFacts', {}) if content else {}
    h2h = content.get('h2h', {}) if content else {}
    header = match_details.get('header', {}) if match_details else {}

    # Check match UTC time so we only count pre-match form (no future data leakage)
    match_utc = None
    if isinstance(header, dict) and isinstance(header.get('status'), dict):
        match_utc = header['status'].get('utcTime')

    teams_arr = header.get('teams', []) if isinstance(header, dict) else []
    official_home = teams_arr[0].get('name') if len(teams_arr) > 0 and isinstance(teams_arr[0], dict) else (home_team_info.get('name') or home_name)
    official_away = teams_arr[1].get('name') if len(teams_arr) > 1 and isinstance(teams_arr[1], dict) else (away_team_info.get('name') or away_name)

    tournament_name = facts.get('infoBox', {}).get('Tournament', {}).get('leagueName') or 'Kompetisi Resmi'

    hm = extract_team_metrics(home_team_data, home_id, before_utc=match_utc)
    am = extract_team_metrics(away_team_data, away_id, before_utc=match_utc)

    insights = [i.get('text') for i in (facts.get('insights') or []) if isinstance(i, dict) and i.get('text')]
    opta_news = [n.get('title') for n in (facts.get('preReview') or []) if isinstance(n, dict) and n.get('lang') in ['en', 'id'] and n.get('title')]
    # Combine Opta news + Google News from sports-skills
    combined_news = opta_news + [g['title'] for g in gnews_articles if g.get('title') not in opta_news]

    oddspoll_facts = [p.get('defaultText') for p in (facts.get('poll', {}).get('oddspoll', {}).get('Facts') or []) if isinstance(p, dict) and p.get('defaultText')]

    # Extract verified unavailable / injured players if lineup block provides them
    lineup = content.get('lineup') or {}
    unavailable = {'home': [], 'away': []}
    if isinstance(lineup, dict):
        unavailable['home'] = [p.get('name') for p in ((lineup.get('homeTeam') or {}).get('unavailable') or []) if p.get('name')][:5]
        unavailable['away'] = [p.get('name') for p in ((lineup.get('awayTeam') or {}).get('unavailable') or []) if p.get('name')][:5]

    sources = ['fotmob']
    if gnews_articles:
        sources.append('google_news')
    if HAS_SPORTS_SKILLS:
        sources.append('sports_skills')

    model = compute_quantitative_model(hm, am, h2h.get('summary') if isinstance(h2h, dict) else None)
    # Phase 3: Automatic Market Intelligence (ESPN/DraftKings live odds + de-vig + edge)
    # Run before finalizing metadata so sources include odds provider if found
    temp_probs = {
        'prob_home': model['prob_home'],
        'prob_draw': model['prob_draw'],
        'prob_away': model['prob_away'],
        'prob_over15': model['prob_over15'],
        'prob_over25': model['prob_over25'],
        'prob_under25': model['prob_under25'],
        'prob_over35': model['prob_over35'],
    }
    market_intel = fetch_and_evaluate_market(official_home, official_away, tournament_name, temp_probs, '')
    if market_intel.get('market_status') == 'AVAILABLE' and market_intel.get('provider'):
        sources.append(f"espn:{market_intel['provider'].lower()}")

    metadata = {
        'model_version': MODEL_VERSION,
        'fetched_at': datetime.now(timezone.utc).isoformat(),
        'kickoff_utc': match_utc or '',
        'sources': sources,
        'sample_sizes': {
            'home_all': hm['all']['n'],
            'home_venue': hm['home']['n'],
            'away_all': am['all']['n'],
            'away_venue': am['away']['n'],
        },
        'data_quality': {
            'has_season_xg': hm.get('season_xg_pg') is not None and am.get('season_xg_pg') is not None,
            'has_rest_days': hm.get('rest_days') is not None and am.get('rest_days') is not None,
            'has_h2h': bool(h2h.get('summary') if isinstance(h2h, dict) else False),
            'has_live_odds': market_intel.get('market_status') == 'AVAILABLE',
        },
    }

    analysis = generate_genz_analysis(official_home, official_away, hm, am, model, insights, oddspoll_facts, combined_news, h2h, metadata=metadata)
    analysis['market_intel'] = market_intel
    analysis['unavailable_players'] = unavailable

    result = {
        'home': official_home,
        'away': official_away,
        'matchId': match_id,
        'tournament': tournament_name,
        'time': custom_time or '03.00',
        'homeInfo': home_team_info,
        'awayInfo': away_team_info,
        'homeLogo': f"https://images.fotmob.com/image_resources/logo/teamlogo/{home_id}.png" if home_id else "",
        'awayLogo': f"https://images.fotmob.com/image_resources/logo/teamlogo/{away_id}.png" if away_id else "",
        'homeMetrics': hm,
        'awayMetrics': am,
        'insights': insights,
        'oddspoll_facts': oddspoll_facts,
        'news': combined_news[:5],
        'news_links': gnews_articles[:3],
        'h2h': h2h.get('summary') if isinstance(h2h, dict) else None,
        'metadata': metadata,
        'analysis': analysis
    }
    if save_to_ledger:
        try:
            save_prediction(result)
        except Exception as e:
            print(f"Ledger save warning: {e}")
    return result


if __name__ == '__main__':
    res = analyze_fixture('Arsenal', 'Borussia Dortmund', '03.00')
    print(json.dumps({
        'match': f"{res['home']} vs {res['away']}",
        'analysis': res['analysis'],
        'news': res['news']
    }, indent=2, ensure_ascii=False))
