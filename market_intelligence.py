"""
Phase 3: Automatic Market Intelligence Engine.

Fetches public live bookmaker odds (DraftKings via ESPN Soccer Scoreboards),
de-vigs bookmaker margin using sports_skills.betting, compares model vs market
fair probabilities, flags +EV Value Bets, and tracks opening vs closing odds (CLV).
"""

import difflib
import json
import re
import threading
import time
import urllib.request

from sports_skills import betting as ss_betting

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

VALUE_EDGE_THRESHOLD_PCT = 3.0  # Flag +EV Value Bet when edge >= +3.0%

ESPN_LEAGUE_SLUGS = [
    "uefa.champions",
    "uefa.europa",
    "uefa.europa.conf",
    "eng.1",
    "esp.1",
    "ger.1",
    "ita.1",
    "fra.1",
    "ned.1",
    "por.1",
    "tur.1",
    "eng.2",
    "usa.1",
    "bra.1",
    "arg.1",
]

TOURNAMENT_TO_ESPN = {
    "champions league": ["uefa.champions"],
    "europa league": ["uefa.europa"],
    "conference league": ["uefa.europa.conf"],
    "premier league": ["eng.1"],
    "championship": ["eng.2"],
    "la liga": ["esp.1"],
    "bundesliga": ["ger.1"],
    "serie a": ["ita.1"],
    "ligue 1": ["fra.1"],
    "eredivisie": ["ned.1"],
    "primeira liga": ["por.1"],
    "süper lig": ["tur.1"],
    "super lig": ["tur.1"],
    "mls": ["usa.1"],
}

_CACHE_LOCK = threading.Lock()
_SCOREBOARD_CACHE: dict[str, tuple[float, list]] = {}
_CACHE_TTL_SEC = 300


def _norm_team(name: str) -> str:
    s = (name or "").lower()
    for rep in ("fc ", " fc", "cf ", " cf", "sc ", " sc", "ac ", "as ", "fk ", "sk ", "bk ", "rb "):
        s = s.replace(rep, " ")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return " ".join(s.split())


def _team_similarity(a: str, b: str) -> float:
    na, nb = _norm_team(a), _norm_team(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return 0.90
    return difflib.SequenceMatcher(None, na, nb).ratio()


def _fetch_espn_scoreboard(slug: str) -> list:
    now = time.time()
    with _CACHE_LOCK:
        cached = _SCOREBOARD_CACHE.get(slug)
        if cached and (now - cached[0]) < _CACHE_TTL_SEC:
            return cached[1]

    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard"
    events = []
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        events = data.get("events") or []
    except Exception:
        events = []

    with _CACHE_LOCK:
        _SCOREBOARD_CACHE[slug] = (now, events)
    return events


def _american_to_decimal(odds_val) -> float | None:
    if odds_val is None:
        return None
    try:
        o = int(str(odds_val).replace("+", "").strip())
        res = ss_betting.convert_odds(odds=o, from_format="american")
        dec = (res.get("data") or {}).get("decimal")
        return round(float(dec), 3) if dec else None
    except Exception:
        return None


def _extract_american_int(odds_val) -> int | None:
    if odds_val is None:
        return None
    try:
        s = str(odds_val).replace("+", "").strip()
        if s.upper() == "EVEN":
            return 100
        return int(float(s))
    except Exception:
        return None


def _parse_espn_odds_block(odds_obj: dict) -> dict | None:
    if not isinstance(odds_obj, dict):
        return None

    provider = (odds_obj.get("provider") or {}).get("displayName") or (odds_obj.get("provider") or {}).get("name") or "ESPN Book"

    ml = odds_obj.get("moneyline") or {}
    h_ml = ml.get("home") or {}
    a_ml = ml.get("away") or {}
    d_ml = ml.get("draw") or {}

    h_close_am = _extract_american_int((h_ml.get("close") or {}).get("odds"))
    a_close_am = _extract_american_int((a_ml.get("close") or {}).get("odds"))
    d_close_am = _extract_american_int((d_ml.get("close") or {}).get("odds")) or _extract_american_int((odds_obj.get("drawOdds") or {}).get("moneyLine"))

    h_open_am = _extract_american_int((h_ml.get("open") or {}).get("odds"))
    a_open_am = _extract_american_int((a_ml.get("open") or {}).get("odds"))
    d_open_am = _extract_american_int((d_ml.get("open") or {}).get("odds"))

    moneyline = None
    if h_close_am is not None and d_close_am is not None and a_close_am is not None:
        dev = ss_betting.devig(odds=f"{h_close_am},{d_close_am},{a_close_am}", format="american")
        ddata = dev.get("data") or {}
        outcomes = ddata.get("outcomes") or []
        if len(outcomes) == 3:
            moneyline = {
                "open_american": {"home": h_open_am, "draw": d_open_am, "away": a_open_am},
                "close_american": {"home": h_close_am, "draw": d_close_am, "away": a_close_am},
                "decimal": {
                    "home": _american_to_decimal(h_close_am),
                    "draw": _american_to_decimal(d_close_am),
                    "away": _american_to_decimal(a_close_am),
                },
                "open_decimal": {
                    "home": _american_to_decimal(h_open_am),
                    "draw": _american_to_decimal(d_open_am),
                    "away": _american_to_decimal(a_open_am),
                },
                "implied_prob": {
                    "home": round(outcomes[0]["implied_prob"] * 100.0, 1),
                    "draw": round(outcomes[1]["implied_prob"] * 100.0, 1),
                    "away": round(outcomes[2]["implied_prob"] * 100.0, 1),
                },
                "fair_prob": {
                    "home": round(outcomes[0]["fair_prob"] * 100.0, 1),
                    "draw": round(outcomes[1]["fair_prob"] * 100.0, 1),
                    "away": round(outcomes[2]["fair_prob"] * 100.0, 1),
                },
                "vig_pct": round(float(ddata.get("vig_pct") or 0.0), 2),
                "overround": round(float(ddata.get("overround") or 1.0), 4),
            }

    # Totals
    tot = odds_obj.get("total") or {}
    ov_close_am = _extract_american_int(((tot.get("over") or {}).get("close") or {}).get("odds"))
    un_close_am = _extract_american_int(((tot.get("under") or {}).get("close") or {}).get("odds"))
    ov_open_am = _extract_american_int(((tot.get("over") or {}).get("open") or {}).get("odds"))
    un_open_am = _extract_american_int(((tot.get("under") or {}).get("open") or {}).get("odds"))
    tot_line = odds_obj.get("overUnder")

    totals = None
    if tot_line is not None and ov_close_am is not None and un_close_am is not None:
        dev_t = ss_betting.devig(odds=f"{ov_close_am},{un_close_am}", format="american")
        tdata = dev_t.get("data") or {}
        tout = tdata.get("outcomes") or []
        if len(tout) == 2:
            totals = {
                "line": float(tot_line),
                "over_decimal": _american_to_decimal(ov_close_am),
                "under_decimal": _american_to_decimal(un_close_am),
                "open_over_decimal": _american_to_decimal(ov_open_am),
                "open_under_decimal": _american_to_decimal(un_open_am),
                "fair_over_prob": round(tout[0]["fair_prob"] * 100.0, 1),
                "fair_under_prob": round(tout[1]["fair_prob"] * 100.0, 1),
                "vig_pct": round(float(tdata.get("vig_pct") or 0.0), 2),
            }

    # Point Spread / Handicap
    sp = odds_obj.get("pointSpread") or {}
    h_sp_close = (sp.get("home") or {}).get("close") or {}
    a_sp_close = (sp.get("away") or {}).get("close") or {}
    spread = None
    if h_sp_close.get("line") and h_sp_close.get("odds"):
        spread = {
            "home_line": h_sp_close.get("line"),
            "home_decimal": _american_to_decimal(_extract_american_int(h_sp_close.get("odds"))),
            "away_line": a_sp_close.get("line"),
            "away_decimal": _american_to_decimal(_extract_american_int(a_sp_close.get("odds"))),
        }

    if not moneyline and not totals and not spread:
        return None

    return {
        "provider": provider,
        "moneyline": moneyline,
        "totals": totals,
        "spread": spread,
    }


def fetch_and_evaluate_market(
    home_name: str,
    away_name: str,
    tournament_name: str,
    model_probs: dict,
    selected_market_type: str,
) -> dict:
    """
    Search ESPN public soccer scoreboards for live odds, de-vig market margin,
    compute Model vs Market Edge/EV/Kelly, flag Value Bets, and evaluate CLV.
    """
    t_low = (tournament_name or "").lower()
    priority_slugs = []
    for key, slugs in TOURNAMENT_TO_ESPN.items():
        if key in t_low:
            priority_slugs.extend(slugs)
    ordered_slugs = priority_slugs + [s for s in ESPN_LEAGUE_SLUGS if s not in priority_slugs]

    matched_odds = None
    matched_slug = None

    for slug in ordered_slugs[:8]:
        events = _fetch_espn_scoreboard(slug)
        for ev in events:
            comps = ev.get("competitions") or []
            if not comps:
                continue
            competitors = comps[0].get("competitors") or []
            h_team = next((c.get("team", {}).get("displayName", "") for c in competitors if c.get("homeAway") == "home"), "")
            a_team = next((c.get("team", {}).get("displayName", "") for c in competitors if c.get("homeAway") == "away"), "")
            if _team_similarity(home_name, h_team) >= 0.65 and _team_similarity(away_name, a_team) >= 0.65:
                odds_list = comps[0].get("odds") or []
                for o in odds_list:
                    parsed = _parse_espn_odds_block(o)
                    if parsed:
                        matched_odds = parsed
                        matched_slug = slug
                        break
            if matched_odds:
                break
        if matched_odds:
            break

    if not matched_odds:
        return {
            "market_status": "UNAVAILABLE",
            "provider": None,
            "espn_league": None,
            "moneyline": None,
            "totals": None,
            "spread": None,
            "value_opportunities": [],
            "best_value": None,
            "clv_summary": None,
            "note": "Odds publik live belum tersedia/sudah ditutup pada sumber ESPN/DraftKings untuk laga ini.",
        }

    # Evaluate Value Bets across 1X2 and Totals (if line == 2.5)
    candidates = []
    ml = matched_odds.get("moneyline")
    if ml:
        mapping = [
            ("1X2 Home", model_probs["prob_home"] / 100.0, ml["fair_prob"]["home"] / 100.0, ml["decimal"]["home"], ml["open_american"]["home"], ml["close_american"]["home"]),
            ("1X2 Draw", model_probs["prob_draw"] / 100.0, ml["fair_prob"]["draw"] / 100.0, ml["decimal"]["draw"], ml["open_american"]["draw"], ml["close_american"]["draw"]),
            ("1X2 Away", model_probs["prob_away"] / 100.0, ml["fair_prob"]["away"] / 100.0, ml["decimal"]["away"], ml["open_american"]["away"], ml["close_american"]["away"]),
        ]
        for label, m_p, mkt_fair_p, dec_odds, open_am, close_am in mapping:
            if not dec_odds:
                continue
            edge_pct = round((m_p - mkt_fair_p) * 100.0, 2)
            ev_pct = round(((m_p * dec_odds) - 1.0) * 100.0, 2)
            # Half-Kelly based on book decimal odds vs model probability
            kelly = 0.0
            try:
                k_res = ss_betting.kelly_criterion(fair_prob=round(m_p, 4), market_prob=round(1.0 / dec_odds, 4))
                kelly = float((k_res.get("data") or {}).get("half_kelly_pct") or 0.0)
            except Exception:
                pass

            clv_pct = None
            move_dir = None
            if open_am is not None and close_am is not None:
                try:
                    lm = ss_betting.line_movement(open_odds=open_am, close_odds=close_am)
                    ldata = lm.get("data") or {}
                    clv_pct = round(float(ldata.get("prob_shift_pct") or 0.0), 2)
                    move_dir = ldata.get("classification") or ldata.get("direction")
                except Exception:
                    pass

            candidates.append({
                "market": label,
                "model_prob_pct": round(m_p * 100.0, 1),
                "market_fair_pct": round(mkt_fair_p * 100.0, 1),
                "book_decimal": dec_odds,
                "edge_pct": edge_pct,
                "ev_pct": ev_pct,
                "half_kelly_pct": round(kelly, 2),
                "is_value": edge_pct >= VALUE_EDGE_THRESHOLD_PCT and ev_pct > 0,
                "clv_shift_pct": clv_pct,
                "line_movement": move_dir,
            })

    tot = matched_odds.get("totals")
    if tot and tot["line"] in (1.5, 2.5, 3.5):
        line_tag = str(tot["line"])
        ov_key = f"prob_over{line_tag.replace('.', '')}"
        ov_model_p = model_probs.get(ov_key)
        if ov_model_p is not None:
            for label, m_p, mkt_fair_p, dec_odds in [
                (f"Over {line_tag}", ov_model_p / 100.0, tot["fair_over_prob"] / 100.0, tot["over_decimal"]),
                (f"Under {line_tag}", (100.0 - ov_model_p) / 100.0, tot["fair_under_prob"] / 100.0, tot["under_decimal"]),
            ]:
                if not dec_odds:
                    continue
                edge_pct = round((m_p - mkt_fair_p) * 100.0, 2)
                ev_pct = round(((m_p * dec_odds) - 1.0) * 100.0, 2)
                candidates.append({
                    "market": label,
                    "model_prob_pct": round(m_p * 100.0, 1),
                    "market_fair_pct": round(mkt_fair_p * 100.0, 1),
                    "book_decimal": dec_odds,
                    "edge_pct": edge_pct,
                    "ev_pct": ev_pct,
                    "half_kelly_pct": 0.0,
                    "is_value": edge_pct >= VALUE_EDGE_THRESHOLD_PCT and ev_pct > 0,
                    "clv_shift_pct": None,
                    "line_movement": None,
                })

    candidates.sort(key=lambda x: x["edge_pct"], reverse=True)
    value_ops = [c for c in candidates if c["is_value"]]
    best_val = candidates[0] if candidates else None

    return {
        "market_status": "AVAILABLE",
        "provider": matched_odds["provider"],
        "espn_league": matched_slug,
        "moneyline": ml,
        "totals": tot,
        "spread": matched_odds.get("spread"),
        "candidates": candidates,
        "value_opportunities": value_ops,
        "best_value": best_val,
        "value_threshold_pct": VALUE_EDGE_THRESHOLD_PCT,
    }
