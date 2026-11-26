import html
from datetime import datetime


def generate_standalone_html_report(results, title="PWORD Matchday Intel — Gen Z Edition"):
    """Generate a modern standalone HTML report using PWORD magenta/ink sports-editorial style (no outer frame)."""
    now_str = datetime.now().strftime("%d %b %Y • %H:%M WIB")
    cards_html = []

    for idx, item in enumerate(results, 1):
        ana = item.get('analysis', {})
        probs = ana.get('model_probs', {})
        hm = item.get('homeMetrics', {})
        am = item.get('awayMetrics', {})

        home = html.escape(item.get('home', 'Home'))
        away = html.escape(item.get('away', 'Away'))
        time_str = html.escape(item.get('time', '03.00'))
        tour = html.escape(item.get('tournament', 'Matchday'))
        pick = html.escape(ana.get('rekomendasi_utama', '-'))
        hc = html.escape(ana.get('handicap_pick', '-'))
        gol = html.escape(ana.get('analisis_gol', '-'))
        skor = html.escape(ana.get('prediksi_skor', '1 - 1'))
        btts = html.escape(ana.get('btts', '-'))
        conf = ana.get('confidence', 80)
        narasi = html.escape(ana.get('narasi', ''))
        val = ana.get('validation') or {}
        meta = item.get('metadata') or {}
        val_ok = val.get('consistency_passed', True)
        val_cnt = f"{val.get('passed_count', 8)}/{val.get('total_checks', 8)}"
        val_badge = (
            f'<span class="badge-val ok">✓ Konsisten {val_cnt}</span>'
            if val_ok else
            f'<span class="badge-val warn">⚠ Review {val_cnt}</span>'
        )
        warnings_html = ''
        if val.get('warnings'):
            w_items = ''.join(f'<li>{html.escape(w)}</li>' for w in val.get('warnings', []))
            warnings_html = f'<div class="warn-box"><strong>Catatan Konsistensi:</strong><ul>{w_items}</ul></div>'
        meta_line = html.escape(
            f"{meta.get('model_version', 'pword-dc-v2.2')} • Sumber: {', '.join(meta.get('sources') or ['fotmob'])}"
        )
        # Phase 2 & 3 summary strip
        h_rest = f"{hm.get('rest_days')}h" if hm.get('rest_days') is not None else "-"
        a_rest = f"{am.get('rest_days')}h" if am.get('rest_days') is not None else "-"
        h_xg_s = f"{hm.get('season_xg_pg')}/{hm.get('season_xga_pg')}" if hm.get('season_xg_pg') is not None else "N/A"
        a_xg_s = f"{am.get('season_xg_pg')}/{am.get('season_xga_pg')}" if am.get('season_xg_pg') is not None else "N/A"
        mkt = ana.get('market_intel') or {}
        if mkt.get('market_status') == 'AVAILABLE' and mkt.get('best_value'):
            bv = mkt['best_value']
            val_tag = "VALUE BET" if bv.get('is_value') else "Market Sync"
            mkt_html = f"""
            <div class="mkt-box">
              <strong>{html.escape(mkt.get('provider') or 'Bookmaker')} ({val_tag}):</strong>
              Best Edge: <b>{html.escape(bv.get('market', '-'))}</b> @ {bv.get('book_decimal')}
              (Model {bv.get('model_prob_pct')}% vs Market Fair {bv.get('market_fair_pct')}% | Edge {bv.get('edge_pct'):+.1f}% | EV {bv.get('ev_pct'):+.1f}%)
            </div>"""
        else:
            mkt_html = f'<div class="mkt-box muted">Rest Days: {home} {h_rest} vs {away} {a_rest} • Season xG/xGA: {h_xg_s} vs {a_xg_s}</div>'

        pw = probs.get('prob_home', 40)
        pd = probs.get('prob_draw', 25)
        pl = probs.get('prob_away', 35)
        xg_h = probs.get('xg_home', 1.4)
        xg_a = probs.get('xg_away', 1.1)

        home_logo = html.escape(item.get('homeLogo', ''))
        away_logo = html.escape(item.get('awayLogo', ''))

        h_form = ''.join([
            f'<span class="form-badge form-{c}">{c}</span>'
            for c in hm.get('all', {}).get('form_str', [])[-5:]
        ]) or '<span class="muted">-</span>'
        a_form = ''.join([
            f'<span class="form-badge form-{c}">{c}</span>'
            for c in am.get('all', {}).get('form_str', [])[-5:]
        ]) or '<span class="muted">-</span>'

        news_items = ''.join([f'<li>{html.escape(n)}</li>' for n in item.get('news', [])[:2]])
        news_block = f'<div class="news-box"><strong>Update Berita:</strong><ul>{news_items}</ul></div>' if news_items else ''

        cards_html.append(f"""
        <article class="match-card">
          <div class="card-top">
            <div class="badges">
              <span class="badge-tour">#{idx} • {tour}</span>
              <span class="badge-time">{time_str} WIB</span>
              {val_badge}
            </div>
            <div class="badge-conf">Probabilitas Pick {conf}%</div>
          </div>

          <div class="matchup-row">
            <div class="team home">
              <div class="team-meta">
                <h3>{home}</h3>
                <div class="form-row">{h_form}</div>
              </div>
              <img src="{home_logo}" alt="{home}" onerror="this.style.display='none'">
            </div>

            <div class="score-pill">
              <span class="label">PREDIKSI SKOR</span>
              <span class="score">{skor}</span>
              <span class="xg">xG {xg_h} - {xg_a}</span>
            </div>

            <div class="team away">
              <img src="{away_logo}" alt="{away}" onerror="this.style.display='none'">
              <div class="team-meta">
                <h3>{away}</h3>
                <div class="form-row">{a_form}</div>
              </div>
            </div>
          </div>

          <div class="prob-bar-wrap">
            <div class="prob-labels">
              <span>{home}: {pw}%</span>
              <span>Seri: {pd}%</span>
              <span>{away}: {pl}%</span>
            </div>
            <div class="prob-bar">
              <div class="p-home" style="width:{pw}%"></div>
              <div class="p-draw" style="width:{pd}%"></div>
              <div class="p-away" style="width:{pl}%"></div>
            </div>
          </div>

          <div class="picks-grid">
            <div class="pick-box primary">
              <span class="pick-label">REKOMENDASI UTAMA</span>
              <p class="pick-val">{pick}</p>
              <small>{hc}</small>
            </div>
            <div class="pick-box">
              <span class="pick-label">PASAR GOL</span>
              <p class="pick-val">{gol}</p>
              <small>{btts}</small>
            </div>
          </div>

          <div class="genz-box">
            <span class="genz-tag">ANALISA GEN Z • DATA FOTMOB</span>
            <p>{narasi}</p>
          </div>

          {mkt_html}
          {warnings_html}
          {news_block}
          <div style="margin-top:8px;font-size:10px;color:#94A3B8;font-family:monospace;">{meta_line}</div>
        </article>
        """)

    return f"""<!DOCTYPE html>
<html lang="id">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(title)}</title>
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:ital,wght@0,400;0,600;0,700;0,800;1,800&display=swap');
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: 'Plus Jakarta Sans', sans-serif;
      background-color: #F8FAFC;
      min-height: 100vh;
      color: #0A0D14;
    }}
    .top-stripe {{
      height: 8px;
      width: 100%;
      background-color: #F20056;
      background-image: repeating-linear-gradient(-45deg, #F20056, #F20056 18px, #D6004C 18px, #D6004C 36px);
    }}
    .container {{
      max-width: 980px;
      margin: 0 auto;
      padding: 28px 18px 48px;
    }}
    .header {{
      background: #FFFFFF;
      border: 1px solid #E2E8F0;
      border-radius: 16px;
      padding: 20px 24px;
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 24px;
      gap: 12px;
      clip-path: polygon(0 0, calc(100% - 24px) 0, 100% 24px, 100% 100%, 0 100%);
    }}
    .pword-logo {{ display: inline-flex; align-items: center; gap: 12px; }}
    .pword-mark {{
      background: #0A0D14;
      color: #FFFFFF;
      font-weight: 900;
      font-size: 22px;
      letter-spacing: -1px;
      padding: 6px 14px;
      clip-path: polygon(0 0, calc(100% - 10px) 0, 100% 10px, 100% 100%, 10px 100%, 0 calc(100% - 10px));
    }}
    .pword-mark span {{ color: #F20056; }}
    .meta-info {{ font-size: 11px; color: #64748B; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5px; }}
    .match-card {{
      border: 1px solid #E2E8F0;
      border-radius: 16px;
      padding: 22px;
      margin-bottom: 18px;
      background: #FFFFFF;
      box-shadow: 0 2px 8px rgba(10, 13, 20, 0.04);
      clip-path: polygon(0 0, calc(100% - 20px) 0, 100% 20px, 100% 100%, 0 100%);
    }}
    .card-top {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; flex-wrap: wrap; gap: 8px; }}
    .badge-tour {{
      background: #0A0D14; color: #FFF; font-size: 11px; font-weight: 800; padding: 4px 10px;
      clip-path: polygon(0 0, calc(100% - 6px) 0, 100% 6px, 100% 100%, 6px 100%, 0 calc(100% - 6px));
    }}
    .badge-time {{ background: #F1F5F9; color: #0A0D14; font-size: 11px; font-weight: 700; padding: 4px 10px; border-radius: 6px; }}
    .badge-val.ok {{ background: #ECFDF5; color: #047857; border: 1px solid #A7F3D0; font-size: 10px; font-weight: 800; padding: 3px 8px; border-radius: 6px; }}
    .badge-val.warn {{ background: #FFFBEB; color: #B45309; border: 1px solid #FDE68A; font-size: 10px; font-weight: 800; padding: 3px 8px; border-radius: 6px; }}
    .warn-box {{ margin-top: 10px; padding: 8px 12px; background: #FFFBEB; border: 1px solid #FDE68A; border-radius: 8px; font-size: 11px; color: #92400E; }}
    .warn-box ul {{ margin-left: 16px; margin-top: 3px; }}
    .mkt-box {{ margin-top: 10px; padding: 8px 12px; background: #F0FDF4; border: 1px solid #BBF7D0; border-radius: 8px; font-size: 11px; color: #166534; }}
    .mkt-box.muted {{ background: #F8FAFC; border-color: #E2E8F0; color: #475569; }}
    .badge-conf {{ background: #FFF0F5; color: #F20056; border: 1px solid #FBCFE8; font-size: 11px; font-weight: 800; padding: 4px 12px; border-radius: 99px; }}
    .matchup-row {{ display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 16px; margin-bottom: 16px; }}
    .team {{ display: flex; align-items: center; gap: 12px; }}
    .team.home {{ justify-content: flex-end; text-align: right; }}
    .team.away {{ justify-content: flex-start; text-align: left; }}
    .team img {{ width: 44px; height: 44px; object-fit: contain; }}
    .team h3 {{ font-size: 18px; font-weight: 800; color: #0A0D14; }}
    .form-row {{ display: flex; gap: 4px; margin-top: 4px; justify-content: inherit; }}
    .team.home .form-row {{ justify-content: flex-end; }}
    .form-badge {{ font-size: 10px; font-weight: 800; padding: 2px 6px; border-radius: 4px; color: #FFF; }}
    .form-W {{ background: #10B981; }}
    .form-D {{ background: #94A3B8; }}
    .form-L {{ background: #EF4444; }}
    .score-pill {{
      background: #0A0D14; color: #FFF; padding: 10px 18px; text-align: center; min-width: 116px;
      clip-path: polygon(0 0, calc(100% - 10px) 0, 100% 10px, 100% 100%, 10px 100%, 0 calc(100% - 10px));
    }}
    .score-pill .label {{ display: block; font-size: 9px; color: #F20056; font-weight: 800; letter-spacing: 0.8px; }}
    .score-pill .score {{ display: block; font-size: 22px; font-weight: 900; margin: 2px 0; }}
    .score-pill .xg {{ display: block; font-size: 10px; color: #CBD5E1; }}
    .prob-bar-wrap {{ margin-bottom: 16px; }}
    .prob-labels {{ display: flex; justify-content: space-between; font-size: 11px; font-weight: 700; color: #475569; margin-bottom: 4px; }}
    .prob-bar {{ display: flex; height: 8px; border-radius: 99px; overflow: hidden; background: #E2E8F0; }}
    .p-home {{ background: #F20056; }}
    .p-draw {{ background: #94A3B8; }}
    .p-away {{ background: #0A0D14; }}
    .picks-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 14px; }}
    .pick-box {{ background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 12px; padding: 12px 14px; }}
    .pick-box.primary {{ border-color: #FBCFE8; background: #FFF0F5; }}
    .pick-label {{ font-size: 10px; font-weight: 800; color: #F20056; letter-spacing: 0.6px; display: block; margin-bottom: 4px; }}
    .pick-val {{ font-size: 14px; font-weight: 800; color: #0A0D14; margin-bottom: 3px; }}
    .pick-box small {{ font-size: 11px; color: #64748B; }}
    .genz-box {{ background: #F8FAFC; border-left: 4px solid #F20056; padding: 12px 16px; border-radius: 0 10px 10px 0; }}
    .genz-tag {{ font-size: 10px; font-weight: 800; color: #F20056; letter-spacing: 0.6px; display: block; margin-bottom: 4px; }}
    .genz-box p {{ font-size: 13.5px; line-height: 1.6; color: #1E293B; }}
    .news-box {{ margin-top: 10px; font-size: 11.5px; color: #475569; padding-left: 8px; }}
    .news-box ul {{ margin-left: 16px; margin-top: 4px; }}
    .footer {{
      background: #0A0D14; color: #FFF; padding: 18px 24px; border-top: 4px solid #F20056;
      display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;
      font-size: 12px;
    }}
    @media (max-width: 640px) {{
      .matchup-row {{ grid-template-columns: 1fr; text-align: center; }}
      .team.home, .team.away {{ justify-content: center; text-align: center; }}
      .picks-grid {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <div class="top-stripe"></div>
  <div class="container">
    <div class="header">
      <div class="pword-logo">
        <div class="pword-mark">P<span>WORD</span></div>
        <div>
          <div style="font-weight:800;font-size:15px;">MATCHDAY ANALYZER • GEN Z REPORT</div>
          <div class="meta-info" style="color:#F20056;">SEPAKBOLA BUKAN MATEMATIKA</div>
        </div>
      </div>
      <div class="meta-info">{now_str} • {len(results)} Pertandingan</div>
    </div>

    {''.join(cards_html)}
  </div>
  <div class="footer">
    <div><strong>P<span style="color:#F20056;">WORD</span></strong> • SEPAKBOLA BUKAN MATEMATIKA</div>
    <div style="color:#94A3B8;">Data Live FotMob + Dixon-Coles Poisson + Sports-Skills</div>
  </div>
</body>
</html>"""
