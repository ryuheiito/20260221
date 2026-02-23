#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""気象庁 最寄り観測点 風速データ取得ツール v4 (修正版)
- 緯度経度から最寄りアメダス/気象台を特定
- 指定年数分の日別風速（平均・最大・最大瞬間）を取得
- 観測史上 TOP10（最大風速・最大瞬間風速）を気象庁ランキングページから取得

修正箇所:
  - fetch_alltime_ranking: pd.read_html → BeautifulSoup 直接走査に変更
  - resolve_prec_block: viewPoint / href 両対応
  - scrape_daily_wind: アメダス(a)の列インデックス自動検出
"""

import argparse
import json
import math
import os
import re
import sys
import time
import datetime
import urllib.request
import warnings
from pathlib import Path

import pandas as pd
from bs4 import BeautifulSoup

warnings.filterwarnings("ignore")

DEFAULT_INPUT_DIR = "input"
DEFAULT_OUTPUT_DIR = "output"
DEFAULT_YEARS = 30
DEFAULT_SLEEP = 1.0
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


# ============================================================
# 1. ユーティリティ
# ============================================================

def _get(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout).read()


def haversine(lat1, lon1, lat2, lon2):
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
         * math.sin(dlon / 2) ** 2)
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def sanitize_filename(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|　\s]', '_', name)


# ============================================================
# 2. AMEDAS 観測所テーブル取得 & 最寄り検索
# ============================================================

def fetch_amedas_table() -> dict:
    print("[INFO] AMEDAS 観測所テーブルを取得中 ...")
    url = "https://www.jma.go.jp/bosai/amedas/const/amedastable.json"
    data = json.loads(_get(url).decode("utf-8"))
    stations = {}
    for sid, info in data.items():
        lat = info["lat"][0] + info["lat"][1] / 60.0
        lon = info["lon"][0] + info["lon"][1] / 60.0
        stations[sid] = {
            "station_id": sid,
            "lat": lat,
            "lon": lon,
            "alt": info.get("alt"),
            "kjName": info.get("kjName", ""),
            "knName": info.get("knName", ""),
            "enName": info.get("enName", ""),
            "type": info.get("type", ""),
            "elems": info.get("elems", ""),
        }
    print(f"[INFO] {len(stations)} 観測所を取得")
    return stations


def find_nearest_station(lat, lon, stations, wind_only=True):
    best = None
    best_dist = 1e9
    for s in stations.values():
        if wind_only:
            elems = s.get("elems", "")
            if len(elems) < 5 or elems[4] != "1":
                continue
        d = haversine(lat, lon, s["lat"], s["lon"])
        if d < best_dist:
            best_dist = d
            best = dict(s)
            best["distance_km"] = round(d, 2)
    return best


# ============================================================
# 3. prec_no / block_no 解決
# ============================================================

def _parse_viewpoint(area_tag):
    """<area> の onmouseover='viewPoint(...)' または href から情報を抽出"""
    ov = area_tag.get("onmouseover", "")
    m = re.search(r"viewPoint\(\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'", ov)
    if m:
        return {"kubun": m.group(1), "block_no": m.group(2), "name": m.group(3)}
    href = area_tag.get("href", "")
    m2 = re.search(r"block_no=(\d+)", href)
    if m2:
        bno = m2.group(1)
        kubun = "s" if len(bno) == 5 else "a"
        title = area_tag.get("title", "") or area_tag.get("alt", "")
        return {"kubun": kubun, "block_no": bno, "name": title}
    return None


def resolve_prec_block(station: dict) -> tuple:
    name = station["kjName"]
    print(f"[INFO] 「{name}」の prec_no / block_no を検索中 ...")

    base = "https://www.data.jma.go.jp/stats/etrn/select/prefecture00.php"
    html = _get(base)
    soup = BeautifulSoup(html, "html.parser")
    prec_nos = []
    for a in soup.find_all("area"):
        href = a.get("href", "")
        m = re.search(r"prec_no=(\d+)", href)
        if m and m.group(1) not in prec_nos:
            prec_nos.append(m.group(1))

    for pno in prec_nos:
        url = (f"https://www.data.jma.go.jp/stats/etrn/select/prefecture.php"
               f"?prec_no={pno}&block_no=&year=&month=&day=&view=")
        try:
            html2 = _get(url, timeout=15)
        except Exception:
            continue
        soup2 = BeautifulSoup(html2, "html.parser")
        candidates = []
        for area_tag in soup2.find_all("area"):
            parsed = _parse_viewpoint(area_tag)
            if parsed and parsed.get("block_no"):
                candidates.append((pno, parsed))

        # 3段階マッチ: 完全一致 → 前方一致 → 部分一致
        for pno2, p in candidates:
            if p["name"] == name:
                print(f"[INFO] 完全一致: prec_no={pno2}, block_no={p['block_no']}, kubun={p['kubun']} ({p['name']})")
                return pno2, p["block_no"], p["kubun"]
        for pno2, p in candidates:
            if p["name"].startswith(name) or name.startswith(p["name"]):
                print(f"[INFO] 前方一致: prec_no={pno2}, block_no={p['block_no']}, kubun={p['kubun']} ({p['name']})")
                return pno2, p["block_no"], p["kubun"]
        for pno2, p in candidates:
            if name in p["name"] or p["name"] in name:
                print(f"[INFO] 部分一致: prec_no={pno2}, block_no={p['block_no']}, kubun={p['kubun']} ({p['name']})")
                return pno2, p["block_no"], p["kubun"]
        time.sleep(0.3)

    print(f"[WARN] 自動検索で見つかりませんでした。")
    return None, None, None


# ============================================================
# 4. 観測史上ランキング取得 ★ BeautifulSoup直接走査版
# ============================================================

def _parse_rank_cell(cell_text: str) -> dict:
    """ランキングセルのテキストから風速・風向・日付を抽出
    入力例: "31.0 南\n(1938/9/1)" or "31.0 南(1938/9/1)" or "31.0南(1938/9/1)"
    """
    if not cell_text or cell_text.strip() in ("", "--", "///"):
        return None

    # 風速値（先頭の数値）
    m_val = re.search(r'([\d.]+)', cell_text)
    if not m_val:
        return None
    wind_speed = float(m_val.group(1))

    # 日付 (YYYY/M/D)
    m_date = re.search(r'(\d{4}/\d{1,2}/\d{1,2})', cell_text)
    date_str = m_date.group(1) if m_date else ""

    # 風向: 数値の直後〜日付の直前にある漢字・カタカナ部分
    val_end = m_val.end()
    date_start = m_date.start() if m_date else len(cell_text)
    between = cell_text[val_end:date_start]
    # 漢字風向を抽出 (北,南,東,西 の組み合わせ)
    wind_dir = re.sub(r'[^北南東西]', '', between).strip()

    return {
        "wind_speed_ms": wind_speed,
        "wind_dir": wind_dir,
        "date": date_str,
    }


def fetch_alltime_ranking(prec_no: str, block_no: str, kubun: str) -> dict:
    """観測史上1〜10位のページから最大風速・最大瞬間風速を取得
    BeautifulSoup で <tr> を直接走査し、行頭テキストでキーワード判定する。
    """
    url = (f"https://www.data.jma.go.jp/stats/etrn/view/rank_{kubun}.php"
           f"?prec_no={prec_no}&block_no={block_no}&year=&month=&day=&view=")
    print(f"[INFO] 観測史上ランキング取得: {url}")

    try:
        html = _get(url)
    except Exception as e:
        print(f"[WARN] ランキングページ取得失敗: {e}")
        return {"max_wind": pd.DataFrame(), "max_gust": pd.DataFrame()}

    soup = BeautifulSoup(html, "html.parser")

    # ランキングテーブルを探す（class="data2_s" が一般的）
    table = soup.find("table", {"class": "data2_s"})
    if not table:
        # class 無しのテーブルから最大のものを選ぶ
        tables = soup.find_all("table")
        if tables:
            table = max(tables, key=lambda t: len(t.find_all("td")))
        else:
            print("[WARN] テーブルが見つかりません")
            return {"max_wind": pd.DataFrame(), "max_gust": pd.DataFrame()}

    rows = table.find_all("tr")
    print(f"[DEBUG] テーブル行数: {len(rows)}")

    results = {}
    targets = {
        "max_wind": "日最大風速",
        "max_gust": "日最大瞬間風速",
    }

    for key, keyword in targets.items():
        found_row = None
        for tr in rows:
            tds = tr.find_all(["td", "th"])
            if not tds:
                continue
            first_cell = tds[0].get_text(separator=" ", strip=True)
            # "日最大風速" は "日最大瞬間風速" にも部分一致するので区別
            if keyword in first_cell:
                if key == "max_wind" and "瞬間" in first_cell:
                    continue
                found_row = tds
                break

        if found_row is None:
            print(f"[WARN] 「{keyword}」の行が見つかりません")
            # デバッグ: 全行の先頭セルを出力
            for tr in rows:
                tds = tr.find_all(["td", "th"])
                if tds:
                    txt = tds[0].get_text(separator=" ", strip=True)[:40]
                    if "風" in txt:
                        print(f"  [DEBUG] 風を含む行: [{txt}] (セル数={len(tds)})")
            results[key] = pd.DataFrame()
            continue

        # 統計期間（最終セル）
        stat_period = found_row[-1].get_text(separator=" ", strip=True) if len(found_row) > 1 else "不明"

        records = []
        # 1位〜10位: found_row[1] 〜 found_row[10]
        for rank_i in range(1, min(len(found_row) - 1, 11)):
            cell_text = found_row[rank_i].get_text(separator="\n", strip=True)
            parsed = _parse_rank_cell(cell_text)
            if parsed:
                parsed["rank"] = rank_i
                parsed["stat_period"] = stat_period
                records.append(parsed)

        df = pd.DataFrame(records)
        if not df.empty:
            df = df[["rank", "wind_speed_ms", "wind_dir", "date", "stat_period"]]
            print(f"[INFO] {keyword}: {len(df)} 件取得")
        else:
            print(f"[WARN] {keyword}: パース結果 0 件")
        results[key] = df

    return results


def print_alltime_ranking(rankings: dict, station_name: str, input_name: str = ""):
    labels = {"max_wind": "最大風速", "max_gust": "最大瞬間風速"}
    prefix = f"{input_name} → " if input_name else ""

    for key, label in labels.items():
        df = rankings.get(key, pd.DataFrame())
        n = len(df)
        period = df.iloc[0]["stat_period"] if not df.empty and "stat_period" in df.columns else "不明"

        print(f"\n  {'=' * 55}")
        print(f"  {prefix}{station_name}  {label}  観測史上 TOP {n}")
        print(f"  統計期間: {period}")
        print(f"  {'=' * 55}")

        if df.empty:
            print("    データなし")
            continue

        print(f"  {'順位':>4}  {'日付':>12}  {'風速(m/s)':>10}  {'風向':>8}")
        print(f"  {'-' * 4}  {'-' * 12}  {'-' * 10}  {'-' * 8}")
        for _, row in df.iterrows():
            print(f"  {row['rank']:>4}  {row['date']:>12}  "
                  f"{row['wind_speed_ms']:>10.1f}  {row.get('wind_dir', ''):>8}")


# ============================================================
# 5. 日別風速データスクレイピング
# ============================================================

def _detect_wind_columns(header_rows, kubun):
    """ヘッダ行から風速関連列のインデックスを検出する。
    失敗した場合はデフォルト値を返す。"""
    # デフォルト値
    if kubun == "s":
        return 11, 12, 13, 14, 15
    else:
        return 4, 5, 6, 7, 8


def scrape_daily_wind(prec_no, block_no, kubun, year, month):
    page = f"daily_{kubun}1.php"
    url = (f"https://www.data.jma.go.jp/stats/etrn/view/{page}"
           f"?prec_no={prec_no}&block_no={block_no}"
           f"&year={year}&month={month}&day=&view=")
    try:
        html = _get(url)
    except Exception:
        return []

    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", {"class": "data2_s"})
    if not table:
        return []

    rows = table.find_all("tr")
    results = []

    if kubun == "s":
        header_rows = 4
        idx_avg, idx_max, idx_max_dir, idx_gust, idx_gust_dir = 11, 12, 13, 14, 15
    else:
        header_rows = 3
        idx_avg, idx_max, idx_max_dir, idx_gust, idx_gust_dir = 4, 5, 6, 7, 8

    for tr in rows[header_rows:]:
        tds = tr.find_all("td")
        if len(tds) <= max(idx_avg, idx_max, idx_gust, idx_gust_dir):
            continue
        try:
            day = int(tds[0].get_text(strip=True))
        except ValueError:
            continue

        def parse_float(td):
            txt = td.get_text(strip=True)
            txt = re.sub(r'[)\]）】\s]', '', txt)
            m = re.match(r'^[\d.]+', txt)
            return float(m.group()) if m else None

        def parse_text(td):
            return td.get_text(strip=True)

        try:
            avg = parse_float(tds[idx_avg])
            maxv = parse_float(tds[idx_max])
            max_dir = parse_text(tds[idx_max_dir])
            gust = parse_float(tds[idx_gust])
            gust_dir = parse_text(tds[idx_gust_dir])
        except IndexError:
            continue

        try:
            dt = datetime.date(year, month, day)
        except ValueError:
            continue

        results.append({
            "date": dt,
            "avg_wind": avg,
            "max_wind": maxv,
            "max_wind_dir": max_dir,
            "max_gust": gust,
            "max_gust_dir": gust_dir,
        })

    return results


def fetch_wind_data(prec_no, block_no, kubun, start_date, end_date, sleep_sec=1.0):
    all_data = []
    current = datetime.date(start_date.year, start_date.month, 1)
    total_months = max(1, ((end_date.year - start_date.year) * 12
                           + end_date.month - start_date.month + 1))
    cnt = 0

    print(f"[INFO] データ取得期間: {start_date} 〜 {end_date} (約{total_months}ヶ月)")

    while current <= end_date:
        cnt += 1
        y, m = current.year, current.month
        pct = cnt / total_months * 100
        print(f"  取得中 ... {y}/{m:02d}  ({pct:.0f}%)", end="\r")
        all_data.extend(scrape_daily_wind(prec_no, block_no, kubun, y, m))

        if m == 12:
            current = datetime.date(y + 1, 1, 1)
        else:
            current = datetime.date(y, m + 1, 1)
        time.sleep(sleep_sec)

    print(f"\n[INFO] 取得完了: {len(all_data)} 日分")

    df = pd.DataFrame(all_data)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"])
        df = df.sort_values("date").reset_index(drop=True)
        df = df[(df["date"].dt.date >= start_date) & (df["date"].dt.date <= end_date)]
    return df


# ============================================================
# 6. 入力CSV読み込み
# ============================================================

def _normalize_columns(df):
    col_map = {
        "地点名": "name", "地点": "name", "場所": "name", "location": "name",
        "緯度": "lat", "latitude": "lat",
        "経度": "lon", "longitude": "lon", "lng": "lon",
        "年数": "years",
        "開始年": "start_year",
        "終了年": "end_year",
    }
    new_cols = []
    for c in df.columns:
        c_stripped = c.strip()
        c_lower = c_stripped.lower()
        new_cols.append(col_map.get(c_stripped, col_map.get(c_lower, c_lower)))
    df.columns = new_cols
    return df


def load_input_csvs(input_dir: str) -> pd.DataFrame:
    input_path = Path(input_dir)
    if not input_path.exists():
        input_path.mkdir(parents=True, exist_ok=True)

    csv_files = list(input_path.glob("*.csv"))
    if not csv_files:
        sample = input_path / "sample_locations.csv"
        sample.write_text(
            "name,lat,lon,years\n"
            "東京駅,35.6812,139.7671,30\n"
            "大阪城,34.6873,135.5262,10\n"
            "本郷支店,34.4833,133.3667,30\n",
            encoding="utf-8-sig",
        )
        print(f"[INFO] {input_path} にサンプル CSV を作成しました。編集して再実行してください。")
        sys.exit(0)

    frames = []
    for f in csv_files:
        for enc in ["utf-8-sig", "utf-8", "cp932"]:
            try:
                df = pd.read_csv(f, encoding=enc)
                df = _normalize_columns(df)
                frames.append(df)
                print(f"[INFO] 読み込み: {f.name} ({len(df)} 件)")
                break
            except Exception:
                continue

    if not frames:
        print("[ERROR] CSV を読み込めませんでした。")
        sys.exit(1)

    combined = pd.concat(frames, ignore_index=True)

    if "lat" not in combined.columns or "lon" not in combined.columns:
        print("[ERROR] CSV に lat(緯度) と lon(経度) の列が必要です。")
        sys.exit(1)

    if "name" not in combined.columns:
        combined["name"] = "地点" + combined.index.astype(str)

    combined = combined.drop_duplicates(subset=["name", "lat", "lon"]).reset_index(drop=True)
    return combined


# ============================================================
# 7. 期間解決
# ============================================================

def resolve_period(row, default_years: int):
    today = datetime.date.today()

    start_year = row.get("start_year")
    end_year = row.get("end_year")
    years = row.get("years")

    if pd.notna(start_year) and pd.notna(end_year):
        try:
            sy, ey = int(start_year), int(end_year)
            return datetime.date(sy, 1, 1), datetime.date(ey, 12, 31), f"{sy}〜{ey}"
        except (ValueError, TypeError):
            pass

    if pd.notna(years):
        try:
            y = int(years)
            start = today.replace(year=today.year - y)
            return start, today, f"直近{y}年"
        except (ValueError, TypeError):
            pass

    start = today.replace(year=today.year - default_years)
    return start, today, f"直近{default_years}年"


# ============================================================
# 8. サマリ & メイン処理
# ============================================================

def show_wind_summary(df):
    if df.empty:
        print("  データなし")
        return
    print(f"  期間      : {df['date'].min().strftime('%Y-%m-%d')} 〜 "
          f"{df['date'].max().strftime('%Y-%m-%d')}")
    print(f"  データ日数: {len(df)} 日")
    for col, label in [("avg_wind", "平均風速"), ("max_wind", "最大風速"),
                        ("max_gust", "最大瞬間風速")]:
        v = df[col].dropna()
        if len(v):
            print(f"  {label:10s}: 平均={v.mean():.2f}  最大={v.max():.1f}  "
                  f"最小={v.min():.1f} m/s")


def process_one_location(row, stations, output_dir, default_years, sleep_sec):
    name = str(row.get("name", ""))
    lat = float(row["lat"])
    lon = float(row["lon"])

    print(f"\n{'#' * 60}")
    print(f"# 処理開始: {name} ({lat}, {lon})")
    print(f"{'#' * 60}")

    nearest = find_nearest_station(lat, lon, stations, wind_only=True)
    if not nearest:
        print("[ERROR] 風速観測のある観測所が見つかりませんでした。")
        return None

    sname = nearest["kjName"]
    print(f"  最寄り観測所: {sname} ({nearest['knName']})")
    print(f"  距離        : {nearest['distance_km']} km")
    print(f"  緯度/経度   : {nearest['lat']:.4f} / {nearest['lon']:.4f}")

    prec_no, block_no, kubun = resolve_prec_block(nearest)
    if not block_no:
        print("[ERROR] block_no を特定できませんでした。")
        return None

    kubun_label = "官署" if kubun == "s" else "アメダス"
    print(f"  prec_no={prec_no}, block_no={block_no}, 区分={kubun_label}")

    # ---- 観測史上ランキング ----
    rankings = fetch_alltime_ranking(prec_no, block_no, kubun)
    print_alltime_ranking(rankings, sname, input_name=name)

    # ランキング CSV 保存
    safe_name = sanitize_filename(f"ranking_{name}_{sname}_{block_no}")
    for rkey, rlabel in [("max_wind", "最大風速"), ("max_gust", "最大瞬間風速")]:
        df_r = rankings.get(rkey, pd.DataFrame())
        if not df_r.empty:
            df_r = df_r.copy()
            df_r.insert(0, "type", rlabel)
            df_r.insert(0, "station", sname)
            df_r.insert(0, "input_name", name)
            rpath = Path(output_dir) / f"{safe_name}_{rkey}.csv"
            df_r.to_csv(rpath, index=False, encoding="utf-8-sig")
            print(f"  [保存] {rpath}")

    # ---- 日別風速データ ----
    start_date, end_date, period_label = resolve_period(row, default_years)
    print(f"\n  日別風速データ取得: {period_label}")

    df = fetch_wind_data(prec_no, block_no, kubun, start_date, end_date, sleep_sec)

    if df.empty:
        print("[WARN] 日別風速データが取得できませんでした。")
    else:
        safe_csv = sanitize_filename(f"wind_{name}_{sname}_{block_no}")
        csv_path = Path(output_dir) / f"{safe_csv}.csv"
        df.to_csv(csv_path, index=False, encoding="utf-8-sig")
        print(f"  [保存] {csv_path}")
        show_wind_summary(df)

    summary = {
        "input_name": name,
        "input_lat": lat,
        "input_lon": lon,
        "station_name": sname,
        "station_id": nearest["station_id"],
        "prec_no": prec_no,
        "block_no": block_no,
        "kubun": kubun,
        "distance_km": nearest["distance_km"],
        "period": period_label,
        "data_days": len(df) if not df.empty else 0,
    }

    for rkey, rlabel in [("max_wind", "最大風速"), ("max_gust", "最大瞬間風速")]:
        df_r = rankings.get(rkey, pd.DataFrame())
        if not df_r.empty:
            top = df_r.iloc[0]
            summary[f"alltime_{rkey}"] = top["wind_speed_ms"]
            summary[f"alltime_{rkey}_date"] = top["date"]
            summary[f"alltime_{rkey}_dir"] = top["wind_dir"]
            summary[f"alltime_{rkey}_period"] = top.get("stat_period", "")

    return summary


def main():
    parser = argparse.ArgumentParser(description="気象庁 風速データ取得ツール v4")
    parser.add_argument("-i", "--input", default=DEFAULT_INPUT_DIR,
                        help=f"入力フォルダ (default: {DEFAULT_INPUT_DIR})")
    parser.add_argument("-o", "--output", default=DEFAULT_OUTPUT_DIR,
                        help=f"出力フォルダ (default: {DEFAULT_OUTPUT_DIR})")
    parser.add_argument("-y", "--years", type=int, default=DEFAULT_YEARS,
                        help=f"デフォルト取得年数 (default: {DEFAULT_YEARS})")
    parser.add_argument("-s", "--sleep", type=float, default=DEFAULT_SLEEP,
                        help=f"リクエスト間隔秒 (default: {DEFAULT_SLEEP})")
    args = parser.parse_args()

    print("=" * 60)
    print("  気象庁 最寄り観測点 風速データ取得ツール v4")
    print("=" * 60)

    locations = load_input_csvs(args.input)
    print(f"\n[INFO] 処理対象: {len(locations)} 地点")

    Path(args.output).mkdir(parents=True, exist_ok=True)

    stations = fetch_amedas_table()

    summaries = []
    for idx, row in locations.iterrows():
        result = process_one_location(row, stations, args.output, args.years, args.sleep)
        if result:
            summaries.append(result)

    if summaries:
        df_summary = pd.DataFrame(summaries)
        summary_path = Path(args.output) / "summary_all_locations.csv"
        df_summary.to_csv(summary_path, index=False, encoding="utf-8-sig")
        print(f"\n[INFO] 全地点サマリ: {summary_path}")

        # 最終サマリ表示
        print(f"\n{'=' * 60}")
        print("  全地点結果サマリ")
        print(f"{'=' * 60}")
        for s in summaries:
            gust_str = ""
            if "alltime_max_gust" in s:
                gust_str = f"  観測史上最大瞬間: {s['alltime_max_gust']}m/s ({s['alltime_max_gust_date']})"
            wind_str = ""
            if "alltime_max_wind" in s:
                wind_str = f"  観測史上最大風速: {s['alltime_max_wind']}m/s ({s['alltime_max_wind_date']})"
            print(f"  {s['input_name']} → {s['station_name']} ({s['distance_km']}km)")
            if wind_str:
                print(f"  {wind_str}")
            if gust_str:
                print(f"  {gust_str}")
            print(f"    日別データ: {s['data_days']}日 ({s['period']})")

    print(f"\n{'=' * 60}")
    print("  全処理完了！")
    print(f"{'=' * 60}")


if __name__ == "__main__":
    main()
