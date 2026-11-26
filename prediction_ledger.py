"""
Phase 1: Prediction Ledger & Automated Post-Match Evaluation Report.

Stores every prediction using the minimum checklist schema in SQLite,
fetches actual finished scores from FotMob on demand, settles 1X2 / Handicap /
Totals / Exact Score, and computes calibration & accuracy metrics.
"""

import csv
import io
import json
import math
import os
import sqlite3
import threading
import urllib.request
from datetime import datetime, timezone

DB_PATH = os.environ.get(
    "LEDGER_DB_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "predictions_ledger.db"),
)
_DB_LOCK = threading.Lock()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
}


def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=20.0)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS predictions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_key TEXT UNIQUE,
            match_id TEXT,
            kickoff_utc TEXT,
            kickoff_wib TEXT,
            competition TEXT,
            home_team TEXT,
            away_team TEXT,
            sources TEXT,
            fetched_at TEXT,
            model_version TEXT,
            home_xg REAL,
            away_xg REAL,
            prob_home REAL,
            prob_draw REAL,
            prob_away REAL,
            predicted_score TEXT,
            prob_over25 REAL,
            prob_btts REAL,
            market_type TEXT,
            market_pick TEXT,
            handicap_line REAL,
            handicap_side TEXT,
            cover_prob REAL,
            goal_market TEXT,
            odds REAL,
            confidence REAL,
            consistency_passed INTEGER,
            consistency_notes TEXT,
            actual_home_score INTEGER,
            actual_away_score INTEGER,
            settlement TEXT,
            goal_settlement TEXT,
            error_category TEXT,
            settled_at TEXT,
            home_rest_days REAL,
            away_rest_days REAL,
            home_season_xg_pg REAL,
            away_season_xg_pg REAL,
            market_provider TEXT,
            market_vig_pct REAL,
            market_fair_prob REAL,
            edge_pct REAL,
            ev_pct REAL,
            is_value_bet INTEGER,
            open_odds REAL,
            close_odds REAL,
            clv_shift_pct REAL
        )
        """
    )
    # Safe migration for existing databases created in Phase 1
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(predictions)").fetchall()}
    extra_cols = {
        "home_rest_days": "REAL",
        "away_rest_days": "REAL",
        "home_season_xg_pg": "REAL",
        "away_season_xg_pg": "REAL",
        "market_provider": "TEXT",
        "market_vig_pct": "REAL",
        "market_fair_prob": "REAL",
        "edge_pct": "REAL",
        "ev_pct": "REAL",
        "is_value_bet": "INTEGER",
        "open_odds": "REAL",
        "close_odds": "REAL",
        "clv_shift_pct": "REAL",
    }
    for col, ctype in extra_cols.items():
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE predictions ADD COLUMN {col} {ctype}")
    conn.commit()
    return conn


def make_match_key(item: dict) -> str:
    mid = item.get("matchId")
    if mid:
        return f"fotmob:{mid}"
    h = (item.get("home") or "").strip().lower()
    a = (item.get("away") or "").strip().lower()
    t = (item.get("time") or "").strip()
    return f"pair:{h}_vs_{a}_{t}"


def save_prediction(item: dict):
    """Persist a validated prediction snapshot to the SQLite ledger."""
    ana = item.get("analysis") or {}
    probs = ana.get("model_probs") or {}
    val = ana.get("validation") or {}
    meta = item.get("metadata") or {}
    hc = ana.get("handicap_detail") or {}

    hm = item.get("homeMetrics") or {}
    am = item.get("awayMetrics") or {}
    mkt = ana.get("market_intel") or {}
    best_val = mkt.get("best_value") or {}
    ml = mkt.get("moneyline") or {}

    match_key = make_match_key(item)
    sources = json.dumps(meta.get("sources") or ["fotmob"], ensure_ascii=False)
    notes = json.dumps(val.get("warnings") or [], ensure_ascii=False)
    # Prefer live bookmaker odds for selected side if available, else None (never fake ROI on model fair odds)
    book_odds = best_val.get("book_decimal") if mkt.get("market_status") == "AVAILABLE" else None
    vig_pct = ml.get("vig_pct") if ml else ((mkt.get("totals") or {}).get("vig_pct"))
    open_dec = (ml.get("open_decimal") or {}).get("home") if ml else None
    close_dec = (ml.get("decimal") or {}).get("home") if ml else None

    with _DB_LOCK:
        conn = get_conn()
        try:
            conn.execute(
            """
            INSERT INTO predictions (
                match_key, match_id, kickoff_utc, kickoff_wib, competition,
                home_team, away_team, sources, fetched_at, model_version,
                home_xg, away_xg, prob_home, prob_draw, prob_away,
                predicted_score, prob_over25, prob_btts,
                market_type, market_pick, handicap_line, handicap_side, cover_prob,
                goal_market, odds, confidence, consistency_passed, consistency_notes,
                home_rest_days, away_rest_days, home_season_xg_pg, away_season_xg_pg,
                market_provider, market_vig_pct, market_fair_prob, edge_pct, ev_pct,
                is_value_bet, open_odds, close_odds, clv_shift_pct
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(match_key) DO UPDATE SET
                fetched_at = excluded.fetched_at,
                model_version = excluded.model_version,
                home_xg = excluded.home_xg,
                away_xg = excluded.away_xg,
                prob_home = excluded.prob_home,
                prob_draw = excluded.prob_draw,
                prob_away = excluded.prob_away,
                predicted_score = excluded.predicted_score,
                prob_over25 = excluded.prob_over25,
                prob_btts = excluded.prob_btts,
                market_type = excluded.market_type,
                market_pick = excluded.market_pick,
                handicap_line = excluded.handicap_line,
                handicap_side = excluded.handicap_side,
                cover_prob = excluded.cover_prob,
                goal_market = excluded.goal_market,
                odds = excluded.odds,
                confidence = excluded.confidence,
                consistency_passed = excluded.consistency_passed,
                consistency_notes = excluded.consistency_notes,
                home_rest_days = excluded.home_rest_days,
                away_rest_days = excluded.away_rest_days,
                home_season_xg_pg = excluded.home_season_xg_pg,
                away_season_xg_pg = excluded.away_season_xg_pg,
                market_provider = excluded.market_provider,
                market_vig_pct = excluded.market_vig_pct,
                market_fair_prob = excluded.market_fair_prob,
                edge_pct = excluded.edge_pct,
                ev_pct = excluded.ev_pct,
                is_value_bet = excluded.is_value_bet,
                open_odds = excluded.open_odds,
                close_odds = excluded.close_odds,
                clv_shift_pct = excluded.clv_shift_pct
            """,
            (
                match_key,
                str(item.get("matchId") or ""),
                meta.get("kickoff_utc") or "",
                item.get("time") or "",
                item.get("tournament") or "",
                item.get("home") or "",
                item.get("away") or "",
                sources,
                meta.get("fetched_at") or datetime.now(timezone.utc).isoformat(),
                meta.get("model_version") or "",
                probs.get("xg_home"),
                probs.get("xg_away"),
                probs.get("prob_home"),
                probs.get("prob_draw"),
                probs.get("prob_away"),
                ana.get("prediksi_skor"),
                probs.get("prob_over25"),
                probs.get("prob_btts"),
                ana.get("market_type"),
                ana.get("rekomendasi_utama"),
                hc.get("line"),
                hc.get("side"),
                hc.get("cover_prob"),
                ana.get("goal_market"),
                book_odds,
                ana.get("confidence"),
                1 if val.get("consistency_passed") else 0,
                notes,
                hm.get("rest_days"),
                am.get("rest_days"),
                hm.get("season_xg_pg"),
                am.get("season_xg_pg"),
                mkt.get("provider"),
                vig_pct,
                best_val.get("market_fair_pct"),
                best_val.get("edge_pct"),
                best_val.get("ev_pct"),
                1 if best_val.get("is_value") else 0,
                open_dec,
                close_dec,
                best_val.get("clv_shift_pct"),
            ))
            conn.commit()
        finally:
            conn.close()


def _settle_asian_handicap(actual_h: int, actual_a: int, line: float, side: str) -> str:
    diff = (actual_h - actual_a) if side == "home" else (actual_a - actual_h)
    frac = round((line * 4) % 4)
    if frac in (1, 3):
        parts = [line - 0.25, line + 0.25]
        res = []
        for sl in parts:
            net = diff + sl
            res.append(1 if net > 0 else (0 if net == 0 else -1))
        s = sum(res)
        if s == 2:
            return "WIN"
        if s == 1:
            return "HALF_WIN"
        if s == 0:
            return "PUSH"
        if s == -1:
            return "HALF_LOSS"
        return "LOSS"
    net = diff + line
    if net > 0:
        return "WIN"
    if net == 0:
        return "PUSH"
    return "LOSS"


def _settle_goal_market(actual_h: int, actual_a: int, goal_market: str) -> str:
    tot = actual_h + actual_a
    if goal_market == "OVER_2.5":
        return "WIN" if tot >= 3 else "LOSS"
    if goal_market == "UNDER_2.5":
        return "WIN" if tot <= 2 else "LOSS"
    if goal_market == "OVER_1.5":
        return "WIN" if tot >= 2 else "LOSS"
    if goal_market == "LEAN_UNDER_2.5":
        return "WIN" if tot <= 2 else "LOSS"
    if goal_market == "LEAN_OVER_1.5":
        return "WIN" if tot >= 2 else "LOSS"
    return "UNKNOWN"


def _classify_error(row, actual_h: int, actual_a: int, settlement: str, goal_settle: str) -> str:
    pred_score = row["predicted_score"] or "1 - 1"
    try:
        ph, pa = [int(x.strip()) for x in pred_score.split("-")]
    except Exception:
        ph, pa = 1, 1

    if ph == actual_h and pa == actual_a:
        return "exact_score_hit"
    if settlement in ("WIN", "HALF_WIN") and goal_settle == "WIN":
        return "hit_pick_and_goals"
    if settlement in ("WIN", "HALF_WIN"):
        return "hit_pick_goal_miss"
    if settlement == "PUSH":
        return "push_refund"
    if actual_h == actual_a:
        return "draw_trap"
    # Favorite upset vs margin miss
    mtype = row["market_type"] or ""
    if ("HOME" in mtype and actual_h > actual_a) or ("AWAY" in mtype and actual_a > actual_h):
        return "handicap_no_cover"
    return "direction_upset"


def fetch_fotmob_final_score(match_id: str):
    if not match_id:
        return None
    url = f"https://www.fotmob.com/api/data/matchDetails?matchId={match_id}"
    try:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        st = (data.get("header") or {}).get("status") or {}
        if not st.get("finished"):
            return None
        score_str = st.get("scoreStr") or ""
        parts = [p.strip() for p in score_str.split("-")]
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            return int(parts[0]), int(parts[1])
    except Exception:
        pass
    return None


def settle_and_generate_report(match_ids: list[str] | None = None, fetch_live: bool = True) -> dict:
    """
    Fetch finished results from FotMob for stored predictions (when fetch_live=True),
    settle outcomes, and compute Phase 1 + Phase 4 Evaluation & Calibration Analytics.
    """
    conn = get_conn()
    try:
        if match_ids:
            placeholders = ",".join(["?"] * len(match_ids))
            rows = conn.execute(
                f"SELECT * FROM predictions WHERE match_id IN ({placeholders}) ORDER BY id DESC",
                [str(m) for m in match_ids],
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM predictions ORDER BY id DESC LIMIT 200").fetchall()

        now_iso = datetime.now(timezone.utc).isoformat()
        updated_rows = []

        for r in rows:
            mid = r["match_id"]
            ah, aa = r["actual_home_score"], r["actual_away_score"]
            if fetch_live and (ah is None or aa is None) and mid:
                score = fetch_fotmob_final_score(mid)
                if score:
                    ah, aa = score

            if ah is not None and aa is not None:
                line = r["handicap_line"] if r["handicap_line"] is not None else -0.5
                side = r["handicap_side"] or "home"
                settlement = _settle_asian_handicap(ah, aa, float(line), side)
                goal_settle = _settle_goal_market(ah, aa, r["goal_market"] or "OVER_1.5")
                err_cat = _classify_error(r, ah, aa, settlement, goal_settle)
                conn.execute(
                    """
                    UPDATE predictions
                    SET actual_home_score = ?, actual_away_score = ?, settlement = ?,
                        goal_settlement = ?, error_category = ?, settled_at = ?
                    WHERE id = ?
                    """,
                    (ah, aa, settlement, goal_settle, err_cat, now_iso, r["id"]),
                )
            else:
                settlement = "PENDING"
                goal_settle = "PENDING"
                err_cat = "pending_kickoff"

            d = dict(r)
            d["actual_home_score"] = ah
            d["actual_away_score"] = aa
            d["settlement"] = settlement
            d["goal_settlement"] = goal_settle
            d["error_category"] = err_cat
            updated_rows.append(d)

        conn.commit()
    finally:
        conn.close()

    settled = [x for x in updated_rows if x["settlement"] != "PENDING"]
    n_settled = len(settled)

    # Metrics computed strictly on settled matches
    exact_hits = 0
    pick_hits = 0.0
    pick_decided = 0
    goal_hits = 0
    gd_errors = []
    brier_scores = []
    log_losses = []
    error_breakdown = {}

    for x in settled:
        ah, aa = x["actual_home_score"], x["actual_away_score"]
        try:
            ph, pa = [int(s.strip()) for s in (x["predicted_score"] or "1 - 1").split("-")]
        except Exception:
            ph, pa = 1, 1

        if ph == ah and pa == aa:
            exact_hits += 1

        gd_errors.append(abs((ph - pa) - (ah - aa)))

        stl = x["settlement"]
        if stl == "WIN":
            pick_hits += 1.0
            pick_decided += 1
        elif stl == "HALF_WIN":
            pick_hits += 0.75
            pick_decided += 1
        elif stl == "HALF_LOSS":
            pick_hits += 0.25
            pick_decided += 1
        elif stl == "LOSS":
            pick_decided += 1

        if x["goal_settlement"] == "WIN":
            goal_hits += 1

        # Multi-class 1X2 Brier Score & Log Loss
        p_h = max(0.001, min(0.998, (x["prob_home"] or 33.3) / 100.0))
        p_d = max(0.001, min(0.998, (x["prob_draw"] or 33.3) / 100.0))
        p_a = max(0.001, min(0.998, (x["prob_away"] or 33.4) / 100.0))
        s = p_h + p_d + p_a
        p_h, p_d, p_a = p_h / s, p_d / s, p_a / s

        y_h = 1.0 if ah > aa else 0.0
        y_d = 1.0 if ah == aa else 0.0
        y_a = 1.0 if ah < aa else 0.0

        brier = (p_h - y_h) ** 2 + (p_d - y_d) ** 2 + (p_a - y_a) ** 2
        brier_scores.append(brier)

        actual_p = p_h if ah > aa else (p_d if ah == aa else p_a)
        log_losses.append(-math.log(max(1e-6, actual_p)))

        ec = x["error_category"]
        error_breakdown[ec] = error_breakdown.get(ec, 0) + 1

    sample_note = (
        f"Sampel terverifikasi masih kecil (N={n_settled} laga). Belum cukup secara statistik untuk mengklaim performa jangka panjang (target minimal >= 50-100 laga)."
        if n_settled < 50
        else f"Evaluasi berbasis {n_settled} pertandingan terverifikasi."
    )

    calibration = _compute_calibration_curve(settled)
    segmentation = _compute_segmentation(settled)
    market_stats = _compute_market_stats(settled)

    summary = {
        "total_stored": len(updated_rows),
        "total_settled": n_settled,
        "pending_count": len(updated_rows) - n_settled,
        "exact_score_hits": exact_hits,
        "exact_score_accuracy": round((exact_hits / n_settled) * 100.0, 1) if n_settled else None,
        "pick_accuracy": round((pick_hits / pick_decided) * 100.0, 1) if pick_decided else None,
        "goal_accuracy": round((goal_hits / n_settled) * 100.0, 1) if n_settled else None,
        "gd_mae": round(sum(gd_errors) / n_settled, 2) if n_settled else None,
        "brier_score": round(sum(brier_scores) / n_settled, 4) if n_settled else None,
        "log_loss": round(sum(log_losses) / n_settled, 4) if n_settled else None,
        "market_roi_pct": market_stats["roi_pct"],
        "market_bets_count": market_stats["bets_count"],
        "value_bets_count": market_stats["value_bets_count"],
        "avg_clv_shift_pct": market_stats["avg_clv_shift_pct"],
        "error_breakdown": error_breakdown,
        "sample_note": sample_note,
    }
    learning_review = _build_learning_review(settled, summary, calibration, error_breakdown)
    return {
        "summary": summary,
        "calibration": calibration,
        "segmentation": segmentation,
        "learning_review": learning_review,
        "records": updated_rows,
    }


def _compute_market_stats(settled_rows: list[dict]) -> dict:
    """Compute flat-stake ROI (%) and CLV strictly on settled rows with live bookmaker odds."""
    bets = [r for r in settled_rows if r.get("odds") and r.get("settlement") in ("WIN", "HALF_WIN", "PUSH", "HALF_LOSS", "LOSS")]
    clvs = [float(r["clv_shift_pct"]) for r in settled_rows if r.get("clv_shift_pct") is not None]
    val_bets = [r for r in settled_rows if r.get("is_value_bet")]
    if not bets:
        return {
            "roi_pct": None,
            "bets_count": 0,
            "value_bets_count": len(val_bets),
            "avg_clv_shift_pct": round(sum(clvs) / len(clvs), 2) if clvs else None,
        }
    total_profit = 0.0
    for r in bets:
        o = float(r["odds"])
        s = r["settlement"]
        if s == "WIN":
            total_profit += (o - 1.0)
        elif s == "HALF_WIN":
            total_profit += (o - 1.0) * 0.5
        elif s == "HALF_LOSS":
            total_profit -= 0.5
        elif s == "LOSS":
            total_profit -= 1.0
    return {
        "roi_pct": round((total_profit / len(bets)) * 100.0, 2),
        "bets_count": len(bets),
        "value_bets_count": len(val_bets),
        "avg_clv_shift_pct": round(sum(clvs) / len(clvs), 2) if clvs else None,
    }


def _compute_calibration_curve(settled_rows: list[dict]) -> dict:
    """Compute reliability curve bins for both Pick Confidence and full 1X2 probabilities."""
    pick_bins_def = [
        ("<50%", 0.0, 50.0),
        ("50-60%", 50.0, 60.0),
        ("60-70%", 60.0, 70.0),
        ("70-80%", 70.0, 80.0),
        ("80%+", 80.0, 100.1),
    ]
    pick_bins = []
    for label, lo, hi in pick_bins_def:
        bucket = [r for r in settled_rows if r.get("confidence") is not None and lo <= float(r["confidence"]) < hi and r.get("settlement") != "PUSH"]
        if bucket:
            avg_p = sum(float(r["confidence"]) for r in bucket) / len(bucket)
            hits = sum(1.0 if r["settlement"] == "WIN" else (0.75 if r["settlement"] == "HALF_WIN" else (0.25 if r["settlement"] == "HALF_LOSS" else 0.0)) for r in bucket)
            emp = (hits / len(bucket)) * 100.0
            pick_bins.append({
                "bin": label,
                "count": len(bucket),
                "avg_pred": round(avg_p, 1),
                "empirical": round(emp, 1),
                "gap": round(emp - avg_p, 1),
            })
        else:
            pick_bins.append({"bin": label, "count": 0, "avg_pred": None, "empirical": None, "gap": None})

    # 1X2 outcome-level reliability (3 points per match: H, D, A)
    ox_bins_def = [
        ("0-20%", 0.0, 20.0),
        ("20-40%", 20.0, 40.0),
        ("40-60%", 40.0, 60.0),
        ("60-80%", 60.0, 80.0),
        ("80-100%", 80.0, 100.1),
    ]
    ox_points = []
    for r in settled_rows:
        ah, aa = r.get("actual_home_score"), r.get("actual_away_score")
        if ah is None or aa is None:
            continue
        ox_points.append((float(r.get("prob_home") or 33.3), 1.0 if ah > aa else 0.0))
        ox_points.append((float(r.get("prob_draw") or 33.3), 1.0 if ah == aa else 0.0))
        ox_points.append((float(r.get("prob_away") or 33.4), 1.0 if ah < aa else 0.0))

    outcome_bins = []
    for label, lo, hi in ox_bins_def:
        pts = [pt for pt in ox_points if lo <= pt[0] < hi]
        if pts:
            avg_p = sum(p[0] for p in pts) / len(pts)
            emp = (sum(p[1] for p in pts) / len(pts)) * 100.0
            outcome_bins.append({
                "bin": label,
                "count": len(pts),
                "avg_pred": round(avg_p, 1),
                "empirical": round(emp, 1),
                "gap": round(emp - avg_p, 1),
            })
        else:
            outcome_bins.append({"bin": label, "count": 0, "avg_pred": None, "empirical": None, "gap": None})

    return {"pick_bins": pick_bins, "outcome_1x2_bins": outcome_bins}


def _compute_segmentation(settled_rows: list[dict]) -> dict:
    """Segment performance by Market Type and Competition."""
    by_market = {}
    by_comp = {}

    for r in settled_rows:
        mt = r.get("market_type") or "OTHER"
        comp = r.get("competition") or "Lainnya"
        stl = r.get("settlement")
        score = 1.0 if stl == "WIN" else (0.75 if stl == "HALF_WIN" else (0.25 if stl == "HALF_LOSS" else (None if stl == "PUSH" else 0.0)))

        m_entry = by_market.setdefault(mt, {"market_type": mt, "total": 0, "decided": 0, "hits": 0.0, "prob_sum": 0.0})
        m_entry["total"] += 1
        m_entry["prob_sum"] += float(r.get("confidence") or 50.0)
        if score is not None:
            m_entry["decided"] += 1
            m_entry["hits"] += score

        c_entry = by_comp.setdefault(comp, {"competition": comp, "total": 0, "decided": 0, "hits": 0.0, "goal_hits": 0, "exact_hits": 0})
        c_entry["total"] += 1
        if score is not None:
            c_entry["decided"] += 1
            c_entry["hits"] += score
        if r.get("goal_settlement") == "WIN":
            c_entry["goal_hits"] += 1
        if r.get("error_category") == "exact_score_hit":
            c_entry["exact_hits"] += 1

    markets_out = []
    for v in by_market.values():
        markets_out.append({
            "market_type": v["market_type"],
            "total": v["total"],
            "win_rate": round((v["hits"] / v["decided"]) * 100.0, 1) if v["decided"] else None,
            "avg_pred_prob": round(v["prob_sum"] / v["total"], 1),
        })
    markets_out.sort(key=lambda x: x["total"], reverse=True)

    comps_out = []
    for v in by_comp.values():
        comps_out.append({
            "competition": v["competition"],
            "total": v["total"],
            "pick_accuracy": round((v["hits"] / v["decided"]) * 100.0, 1) if v["decided"] else None,
            "goal_accuracy": round((v["goal_hits"] / v["total"]) * 100.0, 1),
            "exact_hits": v["exact_hits"],
        })
    comps_out.sort(key=lambda x: x["total"], reverse=True)

    return {"by_market": markets_out, "by_competition": comps_out}


def _build_learning_review(settled_rows: list[dict], summary: dict, calibration: dict, error_breakdown: dict) -> dict:
    """Generate periodic review advisory with strict 50-prediction guardrail against premature model tuning."""
    n = len(settled_rows)
    milestone = 50 if n < 50 else ((n // 50) + 1) * 50
    progress_pct = min(100.0, round((n / 50.0) * 100.0, 1))
    ready = n >= 50

    insights = []
    if not ready:
        insights.append(
            f"Guardrail Aktif ({n}/50 laga selesai): Jangan mengubah bobot atau parameter model hanya berdasarkan sampel kecil. Kumpulkan minimal 50–100 laga sebelum tuning."
        )
    else:
        insights.append(
            f"Milestone Tercapai ({n} laga selesai): Sampel sudah memenuhi batas minimal evaluasi berkala untuk review kalibrasi."
        )

    # Diagnostic observations
    non_empty_bins = [b for b in calibration.get("pick_bins", []) if b["count"] >= 2 and b["gap"] is not None]
    if non_empty_bins:
        avg_gap = round(sum(b["gap"] for b in non_empty_bins) / len(non_empty_bins), 1)
        if avg_gap < -5.0:
            insights.append(f"Diagnostik Kalibrasi: Probabilitas model rata-rata {abs(avg_gap)}% lebih tinggi dari hasil empiris (indikasi sedikit overconfident).")
        elif avg_gap > 5.0:
            insights.append(f"Diagnostik Kalibrasi: Hasil empiris rata-rata +{avg_gap}% lebih tinggi dari probabilitas prediksi (model konservatif).")
        else:
            insights.append(f"Diagnostik Kalibrasi: Selisih kalibrasi rata-rata berada di {avg_gap:+.1f}% (cukup seimbang).")

    if n > 0:
        draw_traps = error_breakdown.get("draw_trap", 0)
        goal_misses = error_breakdown.get("hit_pick_goal_miss", 0)
        if draw_traps >= 2:
            insights.append(f"Pola Error: Terdeteksi {draw_traps} kasus 'draw_trap' (laga berakhir seri melawan pick). Pantau faktor Dixon-Coles rho jika pola bertahan hingga N>=50.")
        if goal_misses >= 2:
            insights.append(f"Pola Error: Ada {goal_misses} laga dengan arah pemenang tepat namun pasar gol meleset ('hit_pick_goal_miss').")

    return {
        "settled_count": n,
        "milestone_target": milestone,
        "progress_to_50_pct": progress_pct,
        "ready_for_tuning": ready,
        "insights": insights,
    }


def export_ledger_csv() -> str:
    """Export the full predictions ledger table as CSV string."""
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM predictions ORDER BY id DESC").fetchall()
        buf = io.StringIO()
        if not rows:
            return "match_id,home_team,away_team,status\n"
        cols = list(rows[0].keys())
        writer = csv.writer(buf)
        writer.writerow(cols)
        for r in rows:
            writer.writerow([r[c] for c in cols])
        return buf.getvalue()
    finally:
        conn.close()
