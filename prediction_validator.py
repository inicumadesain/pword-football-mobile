"""
Phase 1: Prediction Quality & Consistency Engine.

Ensures all prediction outputs (1X2, xG, scoreline, totals, BTTS, Asian Handicap,
confidence) are derived from the same normalized probability matrix and pass
explicit consistency checks before publication.
"""

MODEL_VERSION = "pword-dc-poisson-v2.2-phase2-3"


def largest_remainder_round_100(probs_pct: list[float]) -> list[float]:
    """Round a list of percentages (summing near 100.0) to 1 decimal place totaling exactly 100.0."""
    scaled = [max(0.0, p) * 10.0 for p in probs_pct]
    total = sum(scaled)
    if total <= 0:
        return [33.4, 33.3, 33.3] if len(probs_pct) == 3 else [50.0, 50.0]
    # Re-normalize to 1000 tenths
    scaled = [x * (1000.0 / total) for x in scaled]
    floors = [int(x) for x in scaled]
    rem = 1000 - sum(floors)
    order = sorted(range(len(scaled)), key=lambda i: scaled[i] - floors[i], reverse=True)
    for i in range(rem):
        floors[order[i]] += 1
    return [round(x / 10.0, 1) for x in floors]


def evaluate_asian_handicap(matrix: list[list[float]], line: float, side: str = "home") -> dict:
    """
    Compute exact Win / Half-Win / Push / Half-Loss / Loss probabilities for any
    Asian Handicap line (whole, half, or quarter) directly from the normalized score matrix.

    Args:
        matrix: 2D normalized probability grid matrix[home_goals][away_goals]
        line: Handicap applied to `side` (e.g. -1.5, -1.0, -0.75, -0.5, -0.25, 0.0, +0.25, +0.5)
        side: 'home' or 'away'
    """
    # Decompose quarter lines into two standard half/whole lines
    frac = round((line * 4) % 4)
    if frac in (1, 3):  # quarter line like -0.75, -0.25, +0.25, +0.75
        sub_lines = [(line - 0.25, 0.5), (line + 0.25, 0.5)]
    else:
        sub_lines = [(line, 1.0)]

    win_p = half_win_p = push_p = half_loss_p = loss_p = 0.0
    n = len(matrix)

    for i in range(n):
        for j in range(len(matrix[i])):
            p = matrix[i][j]
            if p <= 0:
                continue
            diff = (i - j) if side == "home" else (j - i)
            if len(sub_lines) == 1:
                net = diff + sub_lines[0][0]
                if net > 0:
                    win_p += p
                elif net == 0:
                    push_p += p
                else:
                    loss_p += p
            else:
                outcomes = []
                for sl, _ in sub_lines:
                    net = diff + sl
                    if net > 0:
                        outcomes.append(1)
                    elif net == 0:
                        outcomes.append(0)
                    else:
                        outcomes.append(-1)
                s = sum(outcomes)
                if s == 2:
                    win_p += p
                elif s == 1:
                    half_win_p += p
                elif s == 0:
                    push_p += p
                elif s == -1:
                    half_loss_p += p
                else:
                    loss_p += p

    # Effective cover probability (weighted stake return expectation: full win=1, half_win=0.75, push=0.5, half_loss=0.25)
    cover_prob = (win_p + 0.75 * half_win_p + 0.5 * push_p + 0.25 * half_loss_p) * 100.0
    strict_win_prob = (win_p + half_win_p) * 100.0
    non_loss_prob = (win_p + half_win_p + push_p) * 100.0

    return {
        "line": line,
        "side": side,
        "win_prob": round(win_p * 100.0, 1),
        "half_win_prob": round(half_win_p * 100.0, 1),
        "push_prob": round(push_p * 100.0, 1),
        "half_loss_prob": round(half_loss_p * 100.0, 1),
        "loss_prob": round(loss_p * 100.0, 1),
        "strict_win_prob": round(strict_win_prob, 1),
        "non_loss_prob": round(non_loss_prob, 1),
        "cover_prob": round(cover_prob, 1),
    }


def select_consistent_markets(
    home: str,
    away: str,
    matrix: list[list[float]],
    probs: dict,
    top_scores: list[str],
) -> dict:
    """
    Choose primary 1X2/Double-Chance/Handicap pick and Goal market pick so that
    scoreline margin, cover probability, and market recommendation never contradict.
    """
    pw = probs["prob_home"]
    pd = probs["prob_draw"]
    pl = probs["prob_away"]
    p_o15 = probs["prob_over15"]
    p_o25 = probs["prob_over25"]
    p_u25 = probs["prob_under25"]
    p_btts = probs["prob_btts"]
    xg_h = probs["xg_home"]
    xg_a = probs["xg_away"]

    pred_score = top_scores[0] if top_scores else "1 - 1"
    s_h, s_a = [int(x.strip()) for x in pred_score.split("-")]
    score_margin = s_h - s_a
    score_total = s_h + s_a

    # Pre-evaluate candidate handicap lines
    hc_home_m15 = evaluate_asian_handicap(matrix, -1.5, "home")
    hc_home_m10 = evaluate_asian_handicap(matrix, -1.0, "home")
    hc_home_m075 = evaluate_asian_handicap(matrix, -0.75, "home")
    hc_home_m05 = evaluate_asian_handicap(matrix, -0.5, "home")
    hc_home_p025 = evaluate_asian_handicap(matrix, 0.25, "home")

    hc_away_m15 = evaluate_asian_handicap(matrix, -1.5, "away")
    hc_away_m10 = evaluate_asian_handicap(matrix, -1.0, "away")
    hc_away_m05 = evaluate_asian_handicap(matrix, -0.5, "away")
    hc_away_00 = evaluate_asian_handicap(matrix, 0.0, "away")
    hc_away_p025 = evaluate_asian_handicap(matrix, 0.25, "away")

    # Select primary pick + calibrated handicap line
    if pw >= 62.0 and hc_home_m15["strict_win_prob"] >= 48.0 and score_margin >= 2:
        selected_hc = hc_home_m15
        market_type = "AH_HOME_-1.5"
        rekomendasi = f"{home} Menang Telak (Handicap -1.5)"
        handicap_label = f"{home} -1.5 (Cover Win: {selected_hc['win_prob']}% | Loss: {selected_hc['loss_prob']}%)"
        pick_prob = selected_hc["strict_win_prob"]
    elif pw >= 58.0 and hc_home_m10["non_loss_prob"] >= 58.0 and (xg_h - xg_a) >= 1.15 and score_margin >= 1:
        selected_hc = hc_home_m10 if score_margin >= 2 else hc_home_m075
        line_str = f"{selected_hc['line']:+.2f}".rstrip("0").rstrip(".")
        market_type = f"AH_HOME_{line_str}"
        rekomendasi = f"{home} Menang (Handicap {line_str})"
        handicap_label = (
            f"{home} {line_str} (Win/Half-Win: {selected_hc['strict_win_prob']}% | "
            f"Push: {selected_hc['push_prob']}% | Loss: {selected_hc['loss_prob']}%)"
        )
        pick_prob = selected_hc["cover_prob"]
    elif pw >= 50.0 and score_margin >= 1:
        selected_hc = hc_home_m05
        market_type = "HOME_WIN"
        rekomendasi = f"{home} Menang (Full Time 1 / AH -0.5)"
        handicap_label = f"{home} -0.5 (Win: {selected_hc['win_prob']}% | Loss: {selected_hc['loss_prob']}%)"
        pick_prob = selected_hc["win_prob"]
    elif pl >= 58.0 and hc_away_m15["strict_win_prob"] >= 48.0 and score_margin <= -2:
        selected_hc = hc_away_m15
        market_type = "AH_AWAY_-1.5"
        rekomendasi = f"{away} Menang Tandang Telak (Handicap -1.5)"
        handicap_label = f"{away} -1.5 (Cover Win: {selected_hc['win_prob']}% | Loss: {selected_hc['loss_prob']}%)"
        pick_prob = selected_hc["strict_win_prob"]
    elif pl >= 50.0 and score_margin <= -1:
        selected_hc = hc_away_m05
        market_type = "AWAY_WIN"
        rekomendasi = f"{away} Menang Tandang (Full Time 2 / AH -0.5)"
        handicap_label = f"{away} -0.5 (Win: {selected_hc['win_prob']}% | Loss: {selected_hc['loss_prob']}%)"
        pick_prob = selected_hc["win_prob"]
    elif pl >= 43.0 and pl > pw + 5.0:
        selected_hc = hc_away_00
        market_type = "DNB_AWAY"
        rekomendasi = f"{away} Draw No Bet (DNB / AH 0.0)"
        handicap_label = f"{away} 0.0 (Win: {selected_hc['win_prob']}% | Push: {selected_hc['push_prob']}% | Loss: {selected_hc['loss_prob']}%)"
        pick_prob = selected_hc["cover_prob"]
    elif (pw + pd) >= 70.0 and pw >= pl:
        selected_hc = hc_home_p025
        market_type = "DC_1X"
        rekomendasi = f"Double Chance 1X ({home} Menang / Seri)"
        handicap_label = f"{home} +0.25 (Win: {selected_hc['win_prob']}% | Half-Win: {selected_hc['half_win_prob']}% | Loss: {selected_hc['loss_prob']}%)"
        pick_prob = round(pw + pd, 1)
    else:
        selected_hc = hc_away_p025
        market_type = "DC_X2"
        rekomendasi = f"Double Chance X2 ({away} Curi Poin / Seri)"
        handicap_label = f"{away} +0.25 (Win: {selected_hc['win_prob']}% | Half-Win: {selected_hc['half_win_prob']}% | Loss: {selected_hc['loss_prob']}%)"
        pick_prob = round(pl + pd, 1)

    # Goal market selection strictly calibrated to distribution
    if p_o25 >= 58.0:
        goal_market = "OVER_2.5"
        goal_pick = f"Over 2.5 Total Gol (Probabilitas: {p_o25:.1f}%)"
    elif p_u25 >= 54.0:
        goal_market = "UNDER_2.5"
        goal_pick = f"Under 2.5 Total Gol (Probabilitas: {p_u25:.1f}%)"
    elif p_o15 >= 72.0:
        goal_market = "OVER_1.5"
        goal_pick = f"Over 1.5 Total Gol Aman (Probabilitas: {p_o15:.1f}%)"
    else:
        goal_market = "LEAN_UNDER_2.5" if p_u25 >= p_o25 else "LEAN_OVER_1.5"
        goal_pick = f"Laga Berimbang: Over 1.5 ({p_o15:.1f}%) / Under 2.5 ({p_u25:.1f}%)"

    return {
        "market_type": market_type,
        "rekomendasi_utama": rekomendasi,
        "handicap_detail": selected_hc,
        "handicap_pick": handicap_label,
        "goal_market": goal_market,
        "analisis_gol": goal_pick,
        "prediksi_skor": pred_score,
        "score_margin": score_margin,
        "score_total": score_total,
        "calibrated_confidence": round(pick_prob, 1),
        "btts_pick": "BTTS_YES" if p_btts >= 56.0 else "BTTS_NO",
        "btts_label": f"Ya — Kedua Tim Cetak Gol ({p_btts:.1f}%)" if p_btts >= 56.0 else f"Cenderung Tidak BTTS (No: {round(100.0 - p_btts, 1):.1f}%)",
    }


def validate_prediction(
    home: str,
    away: str,
    matrix: list[list[float]],
    probs: dict,
    selection: dict,
    metadata: dict,
) -> dict:
    """
    Run Phase-1 8-point consistency audit on all prediction outputs before publishing.
    Returns audit status, individual check results, and any warnings.
    """
    checks = []
    warnings = []

    # 1. Sum of 1X2 == 100.0%
    sum_1x2 = round(probs["prob_home"] + probs["prob_draw"] + probs["prob_away"], 2)
    ok_1x2 = abs(sum_1x2 - 100.0) <= 0.05
    checks.append({"name": "sum_1x2_100", "passed": ok_1x2, "detail": f"Total 1X2 = {sum_1x2}%"})

    # 2. Monotonic totals (O1.5 >= O2.5 >= O3.5 and O2.5 + U2.5 == 100)
    ok_totals = (
        probs["prob_over15"] >= probs["prob_over25"] >= probs["prob_over35"]
        and abs((probs["prob_over25"] + probs["prob_under25"]) - 100.0) <= 0.1
    )
    checks.append({
        "name": "totals_consistent",
        "passed": ok_totals,
        "detail": f"O1.5={probs['prob_over15']}%, O2.5={probs['prob_over25']}%, U2.5={probs['prob_under25']}%, O3.5={probs['prob_over35']}%"
    })

    # 3. Handicap vs predicted score margin consistency
    hc = selection["handicap_detail"]
    hc_line = hc["line"]
    hc_side = hc["side"]
    margin = selection["score_margin"] if hc_side == "home" else -selection["score_margin"]
    # If handicap is negative (e.g. -1.5), predicted score margin must cover or be on the right side
    if hc_line <= -1.25:
        ok_hc = margin >= 2 and hc["strict_win_prob"] >= 45.0
    elif hc_line < 0:
        ok_hc = margin >= 1 and hc["cover_prob"] >= 50.0
    else:
        ok_hc = hc["cover_prob"] >= 50.0
    checks.append({
        "name": "handicap_matches_margin",
        "passed": ok_hc,
        "detail": f"Line {hc_side} {hc_line:+.2f} | Score margin={selection['score_margin']:+d} | Cover={hc['cover_prob']}%"
    })
    if not ok_hc:
        warnings.append(f"Handicap {hc_line} kurang selaras dengan margin skor prediksi ({selection['prediksi_skor']}).")

    # 4. Score direction vs primary pick direction
    mtype = selection["market_type"]
    if mtype.startswith("AH_HOME") or mtype == "HOME_WIN":
        ok_dir = selection["score_margin"] >= 1
    elif mtype.startswith("AH_AWAY") or mtype == "AWAY_WIN":
        ok_dir = selection["score_margin"] <= -1
    elif mtype == "DNB_AWAY":
        ok_dir = selection["score_margin"] <= 0
    else:
        ok_dir = True
    checks.append({
        "name": "score_aligns_pick",
        "passed": ok_dir,
        "detail": f"Pick={mtype}, TopScore={selection['prediksi_skor']}"
    })

    # 5. Goal market matches score distribution
    gm = selection["goal_market"]
    if gm == "OVER_2.5":
        ok_goal = probs["prob_over25"] >= 55.0
        if selection["score_total"] <= 2:
            warnings.append(
                f"Top skor tunggal ({selection['prediksi_skor']}) <= 2 gol, namun agregat distribusi xG mendukung Over 2.5 ({probs['prob_over25']}%)."
            )
    elif gm == "UNDER_2.5":
        ok_goal = probs["prob_under25"] >= 50.0
        if selection["score_total"] >= 3:
            warnings.append(
                f"Top skor tunggal ({selection['prediksi_skor']}) >= 3 gol, namun agregat distribusi mendukung Under 2.5 ({probs['prob_under25']}%)."
            )
    else:
        ok_goal = True
    checks.append({
        "name": "goal_market_matches_dist",
        "passed": ok_goal,
        "detail": f"GoalMarket={gm} | O2.5={probs['prob_over25']}% | TopScore={selection['prediksi_skor']}"
    })

    # 6. xG directional consistency with 1X2
    xg_diff = probs["xg_home"] - probs["xg_away"]
    prob_diff = probs["prob_home"] - probs["prob_away"]
    ok_xg = (xg_diff * prob_diff >= -0.5)
    checks.append({
        "name": "xg_matches_1x2",
        "passed": ok_xg,
        "detail": f"xG={probs['xg_home']}-{probs['xg_away']} vs 1X2={probs['prob_home']}/{probs['prob_away']}"
    })

    # 7. Calibrated confidence check (no arbitrary inflation)
    ok_conf = 1.0 <= selection["calibrated_confidence"] <= 99.0
    checks.append({
        "name": "confidence_calibrated",
        "passed": ok_conf,
        "detail": f"Calibrated confidence = {selection['calibrated_confidence']}% (sesuai probabilitas market)"
    })

    # 8. Provenance metadata completeness
    ok_meta = bool(metadata.get("model_version") and metadata.get("fetched_at") and metadata.get("sources"))
    checks.append({
        "name": "metadata_complete",
        "passed": ok_meta,
        "detail": f"v={metadata.get('model_version')} @ {metadata.get('fetched_at')}"
    })

    passed_all = all(c["passed"] for c in checks)
    return {
        "consistency_passed": passed_all,
        "checks": checks,
        "warnings": warnings,
        "passed_count": sum(1 for c in checks if c["passed"]),
        "total_checks": len(checks),
    }
