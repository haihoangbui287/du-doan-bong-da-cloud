import os
import time
from datetime import datetime, timedelta
import duckdb
import numpy as np
import optuna
import pandas as pd
import requests

optuna.logging.set_verbosity(optuna.logging.WARNING)

WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
API_FOOTBALL_KEY = os.environ.get("eea1346dfdc9488e7025c61d6ca614dc", "").strip()
API_BASE = "https://v3.football.api-sports.io"
DB_PATH = "quant_sports.duckdb"


def goi_api_football(endpoint, params=None):
    if not API_FOOTBALL_KEY:
        print("[Lỗi] Thiếu API_FOOTBALL_KEY")
        return []
    headers = {"x-apisports-key": API_FOOTBALL_KEY}
    url = f"{API_BASE}/{endpoint.lstrip('/')}"
    try:
        time.sleep(0.6)
        r = requests.get(url, headers=headers, params=params, timeout=20)
        if r.status_code == 200:
            payload = r.json()
            if payload.get("errors"):
                print(f"[API-Football Errors] {payload.get('errors')}")
                return []
            return payload.get("response", [])
    except Exception as ex:
        print(f"[Lỗi API {endpoint}] {ex}")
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

if not pending.empty and API_FOOTBALL_KEY:
    match_ids = [str(mid) for mid in pending["match_id"].tolist()]
    events = {}
    # API-Football cho phép truy vấn tối đa 20 fixture IDs trong 1 request
    for i in range(0, len(match_ids), 20):
        batch = "-".join(match_ids[i:i + 20])
        for fx in goi_api_football("fixtures", {"ids": batch}):
            fid = str(fx.get("fixture", {}).get("id", ""))
            if fid:
                events[fid] = fx

    for _, row in pending.iterrows():
        fx = events.get(str(row["match_id"]))
        if not fx:
            continue
        st_short = fx.get("fixture", {}).get("status", {}).get("short", "")
        if st_short not in ("FT", "AET", "PEN"):
            continue

        hg = fx.get("score", {}).get("fulltime", {}).get("home")
        ag = fx.get("score", {}).get("fulltime", {}).get("away")
        if hg is None or ag is None:
            hg = fx.get("goals", {}).get("home", 0)
            ag = fx.get("goals", {}).get("away", 0)
        hg, ag = int(hg or 0), int(ag or 0)

        ht_h = int(fx.get("score", {}).get("halftime", {}).get("home") or 0)
        ht_a = int(fx.get("score", {}).get("halftime", {}).get("away") or 0)

        corners = 0
        for st_team in fx.get("statistics", []):
            for item in st_team.get("statistics", []):
                if item.get("type") == "Corner Kicks" and item.get("value") is not None:
                    corners += int(item.get("value"))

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
            """, [team, row["league"], h_dna, g_dna, c_dna, rule, gio_vn])

        graded_rows.append({
            "Thoi_Gian_Cham_VN": gio_vn,
            "Ngay_Da_VN": row["kickoff_vn"],
            "Giai_Dau": row["league"],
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
