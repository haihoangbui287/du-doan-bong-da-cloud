import os
from datetime import datetime, timedelta
import duckdb
import numpy as np
import optuna
import pandas as pd
import requests

optuna.logging.set_verbosity(optuna.logging.WARNING)

WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
DB_PATH = "quant_sports.duckdb"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.espn.com/",
}

SLUG_MAP = {
    "JPN-J1 League": "jpn.1", "KOR-K League 1": "kor.1", "ESP-La Liga 2": "esp.2",
    "FRA-Ligue 2": "fra.2", "ARG-Primera Division": "arg.1", "ENG-League 2": "eng.4",
    "ENG-Premier League": "eng.1", "ENG-Championship": "eng.2", "ENG-League 1": "eng.3",
    "ITA-Serie A": "ita.1", "ESP-La Liga": "esp.1", "FRA-Ligue 1": "fra.1",
    "NED-Eredivisie": "ned.1", "POR-Primeira Liga": "por.1", "TUR-Super Lig": "tur.1",
    "BEL-Pro League": "bel.1", "SCO-Premiership": "sco.1", "BRA-Serie A": "bra.1",
    "MEX-Liga MX": "mex.1", "ITA-Serie B": "ita.2", "BRA-Serie B": "bra.2",
    "GRE-Super League": "gre.1", "ROU-Liga I": "rou.1", "POL-Ekstraklasa": "pol.1",
    "GER-Bundesliga": "ger.1", "GER-2. Bundesliga": "ger.2", "NED-Eerste Divisie": "ned.2",
    "AUS-A-League": "aus.1", "USA-MLS": "usa.1", "SUI-Super League": "sui.1",
    "AUT-Bundesliga": "aut.1", "DEN-Superliga": "den.1", "NOR-Eliteserien": "nor.1",
    "SWE-Allsvenskan": "swe.1", "CHN-Super League": "chn.1", "ENG-National League": "eng.5",
}


def lay_ket_qua_espn(slug, ngay_str):
    for host in ("site.web.api.espn.com", "site.api.espn.com"):
        url = f"https://{host}/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={ngay_str}&limit=300"
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code == 200:
                return r.json().get("events", [])
        except Exception:
            continue
    return []


def cham_keo(pick_label, hg, ag, odds=1.92):
    tong_ban = hg + ag
    hieu_so = hg - ag
    if "Cửa Dưới +0.5" in pick_label:
        win = (ag - hg) + 0.5 > 0
    elif "Chủ Nhà -0.5" in pick_label or "Chủ -0.5" in pick_label:
        win = hieu_so >= 1
    elif "Xỉu" in pick_label:
        win = tong_ban <= 2
    elif "Tài" in pick_label:
        win = tong_ban >= 3
    else:
        win = hieu_so >= 1
    return ("WIN", round(odds - 1.0, 2)) if win else ("LOSS", -1.0)


def tinh_brier_rps(model_prob_pct, is_win):
    p = np.clip(model_prob_pct / 100.0, 0.01, 0.99)
    y = 1.0 if is_win else 0.0
    return round(float((p - y) ** 2), 4)


def toi_uu_nguong_optuna(df_giai):
    def objective(trial):
        thresh = trial.suggest_float("min_prob_threshold", 54.0, 68.0)
        sub = df_giai[df_giai["model_prob"] >= thresh]
        if len(sub) < 3:
            return -999.0
        roi = sub["pnl_units"].sum()
        avg_rps = sub["rps_score"].mean()
        return roi - 5.0 * avg_rps

    study = optuna.create_study(direction="maximize")
    study.optimize(objective, n_trials=40)
    return round(study.best_params["min_prob_threshold"], 1)


if not os.path.exists(DB_PATH):
    print("Chưa có tệp DuckDB để đối soát.")
    raise SystemExit(0)

con = duckdb.connect(DB_PATH)
pending = con.execute("""
    SELECT * FROM predictions_log
    WHERE status = 'PENDING' AND kickoff_utc < ?
""", [(datetime.utcnow() - timedelta(hours=2)).isoformat()]).fetchdf()

gio_vn = (datetime.utcnow() + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M")
graded_rows = []

if not pending.empty:
    for (league, ngay_utc), group in pending.groupby(["league", pending["kickoff_utc"].str[:10]]):
        slug = SLUG_MAP.get(league)
        if not slug:
            continue
        ngay_api = ngay_utc.replace("-", "")
        events = {str(e.get("id")): e for e in lay_ket_qua_espn(slug, ngay_api)}

        for _, row in group.iterrows():
            ev = events.get(str(row["match_id"]))
            if not ev or ev.get("status", {}).get("type", {}).get("state") != "post":
                continue

            comp = ev.get("competitions", [{}])[0]
            comps = comp.get("competitors", [])
            h_obj = next((c for c in comps if c.get("homeAway") == "home"), None)
            a_obj = next((c for c in comps if c.get("homeAway") == "away"), None)
            if not h_obj or not a_obj:
                continue

            hg = int(float(h_obj.get("score", 0)))
            ag = int(float(a_obj.get("score", 0)))
            ht_h = int(float(h_obj.get("linescores", [{"value": 0}])[0].get("value", 0))) if h_obj.get("linescores") else 0
            ht_a = int(float(a_obj.get("linescores", [{"value": 0}])[0].get("value", 0))) if a_obj.get("linescores") else 0

            corners = 0
            for c_item in comps:
                for st in c_item.get("statistics", []):
                    if st.get("name") == "wonCorners":
                        corners += int(float(st.get("displayValue", 0)))

            status, pnl = cham_keo(row["pick_label"], hg, ag, row["entry_odds"])
            rps = tinh_brier_rps(row["model_prob"], status == "WIN")
            ft_str = f"{hg}-{ag}"
            ht_str = f"{ht_h}-{ht_a}"

            con.execute("""
                UPDATE predictions_log
                SET status = ?, ft_score = ?, ht_score = ?, corners_total = ?,
                    rps_score = ?, pnl_units = ?
                WHERE match_id = ?
            """, [status, ft_str, ht_str, corners, rps, pnl, row["match_id"]])

            for team, is_home in [(row["home_team"], True), (row["away_team"], False)]:
                ban_h2 = (hg + ag) - (ht_h + ht_a)
                h_dna = "Pháo đài sân nhà" if (is_home and hg > ag) else ("Khách lì đòn" if (not is_home and ag >= hg) else "Cần thận trọng kèo chấp")
                g_dna = "Bùng nổ cuối trận H2" if ban_h2 >= 2 else ("Thực dụng chặt chẽ" if (hg + ag) <= 1 else "Nhịp độ cân bằng")
                c_dna = "Máy cày góc (>10 góc)" if corners >= 10 else ("Ít góc trung lộ (<8 góc)" if 0 < corners <= 7 else "Góc trung bình")
                rule = f"Ưu tiên {row['pick_label']}" if status == "WIN" else f"Tránh lặp lại {row['pick_label']} khi gặp đối thủ ngang cơ"

                con.execute("""
                    INSERT INTO team_dna VALUES (?, ?, 1, ?, ?, ?, ?, ?)
                    ON CONFLICT(team_name) DO UPDATE SET
                        matches_tracked = team_dna.matches_tracked + 1,
                        handicap_dna = excluded.handicap_dna,
                        goal_tempo_dna = excluded.goal_tempo_dna,
                        corner_dna = excluded.corner_dna,
                        next_match_rule = excluded.next_match_rule,
                        updated_at = excluded.updated_at
                """, [team, league, h_dna, g_dna, c_dna, rule, gio_vn])

            graded_rows.append({
                "Thoi_Gian_Cham_VN": gio_vn,
                "Ngay_Da_VN": row["kickoff_vn"],
                "Giai_Dau": league,
                "Tran_Dau": f"{row['home_team']} vs {row['away_team']}",
                "Keo_Khuyen_Nghi": row["pick_label"],
                "Xac_Suat_%": row["model_prob"],
                "Ty_So_HT": ht_str,
                "Ty_So_FT": ft_str,
                "Tong_Goc": corners,
                "Ket_Qua": status,
                "PnL_Units": pnl,
                "RPS_Brier": rps,
            })

df_all_graded = con.execute("""
    SELECT * FROM predictions_log
    WHERE status IN ('WIN', 'LOSS')
""").fetchdf()

if not df_all_graded.empty:
    for league, df_g in df_all_graded.groupby("league"):
        if len(df_g) >= 6 and df_g.tail(10)["rps_score"].mean() > 0.26:
            new_thresh = toi_uu_nguong_optuna(df_g)
            con.execute("""
                INSERT INTO league_thresholds VALUES (?, ?, 0.0030, ?)
                ON CONFLICT(league) DO UPDATE SET
                    min_prob_threshold = excluded.min_prob_threshold,
                    updated_at = excluded.updated_at
            """, [league, new_thresh, gio_vn])
            print(f">>> Model Drift ở {league}: Optuna điều chỉnh ngưỡng lên {new_thresh}%")

dna_export = con.execute("SELECT * FROM team_dna ORDER BY updated_at DESC LIMIT 200").fetchdf().to_dict(orient="records")
con.close()

if WEBAPP_URL:
    if graded_rows:
        requests.post(
            WEBAPP_URL,
            json={"sheet_name": "Nhat_Ky_Tu_Dong", "mode": "append", "rows": graded_rows},
            timeout=60,
        )
    if dna_export:
        requests.post(
            WEBAPP_URL,
            json={"sheet_name": "Ho_So_ADN_Tu_Dong", "mode": "replace", "rows": dna_export},
            timeout=60,
        )
print(f">>> Đối soát xong {len(graded_rows)} trận và đồng bộ {len(dna_export)} hồ sơ ADN đội bóng.")
