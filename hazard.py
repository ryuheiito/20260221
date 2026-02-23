#!/usr/bin/env python3
"""
hazard_map.py – 重ねるハザードマップ画像生成ツール（完全版）

機能:
  - 緯度経度を指定して、国土地理院の各種ハザードマップタイルを取得
  - ベースマップ上にハザード情報を重ね合わせて画像出力
  - 公式凡例画像（PNG）をダウンロードして出力画像に貼り付け
  - inputフォルダ内のCSV一括処理対応
  - 引数なしで実行すると input/ 内の全CSVを自動処理
  - layer未指定・"all"指定時は全レイヤーを自動生成
  - デフォルトでは中心マーカー・タイトルバーは非表示

出典: ハザードマップポータルサイト https://disaportal.gsi.go.jp/
      地理院タイル https://maps.gsi.go.jp/

使用方法:
  python hazard_map.py                                              ← input/内の全CSV自動処理（全レイヤー）
  python hazard_map.py --lat 35.6812 --lng 139.7671                 ← 全レイヤー出力
  python hazard_map.py --lat 35.6812 --lng 139.7671 --layer flood_max
  python hazard_map.py --lat 35.6812 --lng 139.7671 --layer all     ← 明示的に全レイヤー
  python hazard_map.py --lat 35.6812 --lng 139.7671 --marker --title ← マーカー・タイトル有効化
  python hazard_map.py --csv sample_locations.csv
  python hazard_map.py --csv-all
  python hazard_map.py --list-layers
  python hazard_map.py --init-sample

ディレクトリ構成:
  hazard_map.py
  input/          ← CSVファイルを配置
    sample_locations.csv
  output/         ← 生成画像の出力先
"""

import os
import sys
import csv
import math
import time
import argparse
from pathlib import Path
from io import BytesIO

import requests
import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ============================================================
# 定数
# ============================================================
BASE_DIR = Path(__file__).resolve().parent
INPUT_DIR = BASE_DIR / "input"
OUTPUT_DIR = BASE_DIR / "output"
TILE_SIZE = 256
DEFAULT_ZOOM = 16
DEFAULT_TILE_COUNT = 3
DEFAULT_OPACITY = 0.7
REQUEST_TIMEOUT = 15
RETRY_COUNT = 2
SLEEP_BETWEEN = 0.05

# レイヤー指定のデフォルト値（"all" = 全レイヤー出力）
DEFAULT_LAYER = "all"

# マーカー・タイトルのデフォルト
DEFAULT_SHOW_MARKER = False
DEFAULT_SHOW_TITLE = False

# ============================================================
# 標高API
# ============================================================
ELEVATION_API = (
    "https://cyberjapandata2.gsi.go.jp/general/dem/scripts/"
    "getelevation.php?lon={lng}&lat={lat}&outtype=JSON"
)

# ============================================================
# タイルURLテンプレート
# ============================================================
TILE_URLS = {
    # --- ベースマップ ---
    "pale": "https://cyberjapandata.gsi.go.jp/xyz/pale/{z}/{x}/{y}.png",
    "std": "https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png",
    "photo": "https://cyberjapandata.gsi.go.jp/xyz/seamlessphoto/{z}/{x}/{y}.jpg",
    "blank": "https://cyberjapandata.gsi.go.jp/xyz/blank/{z}/{x}/{y}.png",
    # --- 標高・地形 ---
    "relief": "https://cyberjapandata.gsi.go.jp/xyz/relief/{z}/{x}/{y}.png",
    "dem5a_png": "https://cyberjapandata.gsi.go.jp/xyz/dem5a_png/{z}/{x}/{y}.png",
    "dem_png": "https://cyberjapandata.gsi.go.jp/xyz/dem_png/{z}/{x}/{y}.png",
    "dem5a_txt": "https://cyberjapandata.gsi.go.jp/xyz/dem5a/{z}/{x}/{y}.txt",
    "dem_txt": "https://cyberjapandata.gsi.go.jp/xyz/dem/{z}/{x}/{y}.txt",
    # --- 洪水 ---
    "flood_max": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "01_flood_l2_shinsuishin_data/{z}/{x}/{y}.png"
    ),
    "flood_planned": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "01_flood_l1_shinsuishin_newlegend_data/{z}/{x}/{y}.png"
    ),
    # --- 浸水継続時間 ---
    "flood_duration": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "01_flood_l2_keizoku_data/{z}/{x}/{y}.png"
    ),
    # --- 家屋倒壊等氾濫想定区域 ---
    "flood_collapse_flow": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "01_flood_l2_kaokutoukai_hanran_data/{z}/{x}/{y}.png"
    ),
    "flood_collapse_erosion": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "01_flood_l2_kaokutoukai_kagan_data/{z}/{x}/{y}.png"
    ),
    # --- 内水 ---
    "naisui": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "02_naisui_data/{z}/{x}/{y}.png"
    ),
    # --- 高潮 ---
    "storm_surge": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "03_hightide_l2_shinsuishin_data/{z}/{x}/{y}.png"
    ),
    # --- 津波 ---
    "tsunami": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "04_tsunami_newlegend_data/{z}/{x}/{y}.png"
    ),
    # --- 土砂災害警戒区域 ---
    "landslide_steep": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "05_kyukeishakeikaikuiki/{z}/{x}/{y}.png"
    ),
    "landslide_debris": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "05_dosekiryukeikaikuiki/{z}/{x}/{y}.png"
    ),
    "landslide_slide": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "05_jisuberikeikaikuiki/{z}/{x}/{y}.png"
    ),
    # --- 雪崩 ---
    "avalanche": (
        "https://disaportaldata.gsi.go.jp/raster/"
        "05_nadarekikenkasyo/{z}/{x}/{y}.png"
    ),
}

# ============================================================
# 公式凡例画像URL
# ============================================================
LEGEND_IMAGE_URLS = {
    "flood_depth": (
        "https://disaportal.gsi.go.jp/hazardmapportal/"
        "hazardmap/copyright/img/shinsui_legend3.png"
    ),
    "flood_duration": (
        "https://disaportal.gsi.go.jp/hazardmapportal/"
        "hazardmap/copyright/img/shinsui_legend_l2_keizoku.png"
    ),
    "sediment": (
        "https://disaportal.gsi.go.jp/hazardmap/"
        "copyright/img/dosha_keikai.png"
    ),
}

# ============================================================
# 出力レイヤー定義
# ============================================================
OUTPUT_LAYERS = {
    "flood_max": {
        "name": "洪水浸水想定区域（想定最大規模）",
        "tile_keys": ["flood_max"],
        "category": "flood",
        "legend_key": "flood_depth",
        "zoom_range": (2, 17),
    },
    "flood_planned": {
        "name": "洪水浸水想定区域（計画規模）",
        "tile_keys": ["flood_planned"],
        "category": "flood",
        "legend_key": "flood_depth",
        "zoom_range": (2, 17),
    },
    "flood_duration": {
        "name": "浸水継続時間（想定最大規模）",
        "tile_keys": ["flood_duration"],
        "category": "flood",
        "legend_key": "flood_duration",
        "zoom_range": (2, 17),
    },
    "flood_collapse_flow": {
        "name": "家屋倒壊等氾濫想定区域（氾濫流）",
        "tile_keys": ["flood_collapse_flow"],
        "category": "flood",
        "legend_key": None,
        "zoom_range": (4, 17),
    },
    "flood_collapse_erosion": {
        "name": "家屋倒壊等氾濫想定区域（河岸侵食）",
        "tile_keys": ["flood_collapse_erosion"],
        "category": "flood",
        "legend_key": None,
        "zoom_range": (4, 17),
    },
    "naisui": {
        "name": "内水（雨水出水）浸水想定区域",
        "tile_keys": ["naisui"],
        "category": "flood",
        "legend_key": "flood_depth",
        "zoom_range": (2, 17),
    },
    "storm_surge": {
        "name": "高潮浸水想定区域",
        "tile_keys": ["storm_surge"],
        "category": "flood",
        "legend_key": "flood_depth",
        "zoom_range": (2, 17),
    },
    "tsunami": {
        "name": "津波浸水想定",
        "tile_keys": ["tsunami"],
        "category": "tsunami",
        "legend_key": "flood_depth",
        "zoom_range": (2, 17),
    },
    "sediment": {
        "name": "土砂災害警戒区域",
        "tile_keys": ["landslide_steep", "landslide_debris", "landslide_slide"],
        "category": "sediment",
        "legend_key": "sediment",
        "zoom_range": (2, 17),
    },
    "sediment_steep": {
        "name": "土砂災害警戒区域（急傾斜地の崩壊）",
        "tile_keys": ["landslide_steep"],
        "category": "sediment",
        "legend_key": "sediment",
        "zoom_range": (2, 17),
    },
    "sediment_debris": {
        "name": "土砂災害警戒区域（土石流）",
        "tile_keys": ["landslide_debris"],
        "category": "sediment",
        "legend_key": "sediment",
        "zoom_range": (2, 17),
    },
    "sediment_slide": {
        "name": "土砂災害警戒区域（地すべり）",
        "tile_keys": ["landslide_slide"],
        "category": "sediment",
        "legend_key": "sediment",
        "zoom_range": (2, 17),
    },
    "avalanche": {
        "name": "雪崩危険箇所",
        "tile_keys": ["avalanche"],
        "category": "sediment",
        "legend_key": None,
        "zoom_range": (2, 17),
    },
    "elevation": {
        "name": "色別標高図",
        "tile_keys": ["relief"],
        "category": "elevation",
        "legend_key": None,
        "zoom_range": (2, 15),
        "render_mode": "relief",
    },
}

# ============================================================
# 全レイヤーIDリスト（出力順序を定義）
# ============================================================
ALL_LAYER_IDS = list(OUTPUT_LAYERS.keys())


# ============================================================
# レイヤー指定の解決
# ============================================================
def resolve_layer_ids(layer_spec):
    """
    レイヤー指定文字列を実際のレイヤーIDリストに変換する。

    Args:
        layer_spec: "all", "", None, または個別レイヤーID

    Returns:
        list of str: レイヤーIDのリスト
    """
    if layer_spec is None or layer_spec.strip() == "" or layer_spec.strip().lower() == "all":
        return list(ALL_LAYER_IDS)
    # カンマ区切りで複数指定にも対応
    ids = [s.strip() for s in layer_spec.split(",") if s.strip()]
    valid = []
    for lid in ids:
        if lid.lower() == "all":
            return list(ALL_LAYER_IDS)
        if lid in OUTPUT_LAYERS:
            valid.append(lid)
        else:
            print(f"[WARN] 不明なレイヤー '{lid}' をスキップします")
            print(f"  利用可能: {', '.join(OUTPUT_LAYERS.keys())}")
    return valid


# ============================================================
# フォントキャッシュ
# ============================================================
_font_cache = {}


def _get_font(size):
    """フォント取得（キャッシュ付き）"""
    if size in _font_cache:
        return _font_cache[size]
    candidates = [
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/AppleGothic.ttf",
        "C:/Windows/Fonts/msgothic.ttc",
        "C:/Windows/Fonts/meiryo.ttc",
        "C:/Windows/Fonts/YuGothM.ttc",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                font = ImageFont.truetype(path, size)
                _font_cache[size] = font
                return font
            except Exception:
                continue
    font = ImageFont.load_default()
    _font_cache[size] = font
    return font


# ============================================================
# 座標変換ユーティリティ
# ============================================================
def latlng_to_tile(lat, lng, zoom):
    """緯度経度 → タイル座標 (tx, ty)"""
    n = 2 ** zoom
    tx = int((lng + 180.0) / 360.0 * n)
    lat_rad = math.radians(lat)
    ty = int(
        (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi)
        / 2.0
        * n
    )
    return tx, ty


def latlng_to_pixel(lat, lng, zoom, origin_tx, origin_ty, tile_count):
    """緯度経度 → キャンバス上のピクセル座標"""
    n = 2 ** zoom
    px_world = (lng + 180.0) / 360.0 * n * TILE_SIZE
    lat_rad = math.radians(lat)
    py_world = (
        (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi)
        / 2.0
        * n
        * TILE_SIZE
    )
    ox = (origin_tx - tile_count) * TILE_SIZE
    oy = (origin_ty - tile_count) * TILE_SIZE
    return int(px_world - ox), int(py_world - oy)


def tile_to_latlng(tx, ty, zoom):
    """タイル座標 → 緯度経度（タイル左上）"""
    n = 2 ** zoom
    lng = tx / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * ty / n))))
    return lat, lng


# ============================================================
# タイルダウンロード
# ============================================================
_tile_cache = {}


def clear_tile_cache():
    """タイルキャッシュをクリア（メモリ解放）"""
    _tile_cache.clear()


def download_tile(url_template, zoom, tx, ty):
    """タイル画像をダウンロードしてRGBA Imageを返す（キャッシュ付き）"""
    url = url_template.format(z=zoom, x=tx, y=ty)
    if url in _tile_cache:
        return _tile_cache[url]

    for attempt in range(RETRY_COUNT + 1):
        try:
            resp = requests.get(url, timeout=REQUEST_TIMEOUT)
            if resp.status_code == 200:
                ct = resp.headers.get("Content-Type", "")
                if "image" in ct:
                    img = Image.open(BytesIO(resp.content)).convert("RGBA")
                    _tile_cache[url] = img
                    return img
            if resp.status_code == 404:
                _tile_cache[url] = None
                return None
        except requests.exceptions.RequestException:
            if attempt < RETRY_COUNT:
                time.sleep(0.5)
                continue
        break

    _tile_cache[url] = None
    return None


# ============================================================
# 標高取得
# ============================================================
_elevation_cache = {}


def get_elevation(lat, lng):
    """標高API呼び出し（キャッシュ付き）"""
    key = (round(lat, 6), round(lng, 6))
    if key in _elevation_cache:
        return _elevation_cache[key]

    url = ELEVATION_API.format(lat=lat, lng=lng)
    try:
        resp = requests.get(url, timeout=REQUEST_TIMEOUT)
        if resp.status_code == 200:
            data = resp.json()
            elev = data.get("elevation")
            if elev is not None and elev != "-----":
                val = float(elev)
                _elevation_cache[key] = val
                return val
    except Exception:
        pass
    _elevation_cache[key] = None
    return None


# ============================================================
# 凡例画像のダウンロードとキャッシュ
# ============================================================
_legend_cache = {}


def get_legend_image(key):
    """公式凡例PNGをダウンロードしてPIL Imageで返す"""
    if key in _legend_cache:
        return _legend_cache[key]

    url = LEGEND_IMAGE_URLS.get(key)
    if not url:
        _legend_cache[key] = None
        return None

    for attempt in range(RETRY_COUNT + 1):
        try:
            resp = requests.get(url, timeout=REQUEST_TIMEOUT)
            if resp.status_code == 200:
                ct = resp.headers.get("Content-Type", "")
                if "image" in ct:
                    img = Image.open(BytesIO(resp.content)).convert("RGBA")
                    _legend_cache[key] = img
                    return img
        except requests.exceptions.RequestException:
            if attempt < RETRY_COUNT:
                time.sleep(0.5)
                continue
        break

    print(f"[WARN] 凡例画像取得失敗: {key} ({url})")
    _legend_cache[key] = None
    return None


# ============================================================
# 凡例貼り付け
# ============================================================
def paste_official_legend(canvas, legend_key, layer_name):
    """
    公式凡例PNG画像を出力キャンバスの右下に貼り付ける。
    取得失敗時はテキストフォールバック。
    """
    legend_img = get_legend_image(legend_key)

    if legend_img is None:
        draw = ImageDraw.Draw(canvas)
        font = _get_font(14)
        text = f"凡例: {layer_name}"
        tw = len(text) * 14 + 20
        draw.rectangle(
            [5, canvas.height - 35, 5 + tw, canvas.height - 5],
            fill=(255, 255, 255, 200),
        )
        draw.text((10, canvas.height - 32), text, fill=(0, 0, 0), font=font)
        return

    max_w = 320
    max_h = canvas.height // 2
    lw, lh = legend_img.size
    if lw > max_w:
        ratio = max_w / lw
        lw = max_w
        lh = int(legend_img.height * ratio)
        legend_img = legend_img.resize((lw, lh), Image.LANCZOS)
    if lh > max_h:
        ratio = max_h / lh
        lh = max_h
        lw = int(lw * ratio)
        legend_img = legend_img.resize((lw, lh), Image.LANCZOS)

    padding = 8
    cw, ch = canvas.size
    src_font = _get_font(10)
    src_text = "出典: ハザードマップポータルサイト"
    src_h = 16

    box_w = lw + padding * 2
    box_h = lh + padding * 2 + src_h
    box_x0 = cw - box_w - 10
    box_y0 = ch - box_h - 10
    box_x1 = cw - 10
    box_y1 = ch - 10

    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle([box_x0, box_y0, box_x1, box_y1], fill=(255, 255, 255, 230))
    canvas.alpha_composite(overlay)

    paste_x = box_x0 + padding
    paste_y = box_y0 + padding
    canvas.paste(legend_img, (paste_x, paste_y), legend_img)

    draw2 = ImageDraw.Draw(canvas)
    draw2.text(
        (paste_x, paste_y + lh + 4),
        src_text,
        fill=(100, 100, 100),
        font=src_font,
    )


# ============================================================
# タイトル・情報描画
# ============================================================
def draw_title_bar(canvas, layer_name, lat, lng, zoom, elevation=None):
    """画像上部にタイトルバーを描画"""
    bar_h = 36
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle([0, 0, canvas.width, bar_h], fill=(0, 0, 0, 180))
    canvas.alpha_composite(overlay)

    draw2 = ImageDraw.Draw(canvas)
    font_title = _get_font(14)
    font_info = _get_font(11)

    draw2.text((10, 4), layer_name, fill=(255, 255, 255), font=font_title)

    info_parts = [f"({lat:.6f}, {lng:.6f})", f"z={zoom}"]
    if elevation is not None:
        info_parts.append(f"標高{elevation:.1f}m")
    info_text = "  ".join(info_parts)
    draw2.text((10, 20), info_text, fill=(200, 200, 200), font=font_info)


def draw_center_marker(canvas, cx, cy):
    """中心点マーカーを描画"""
    draw = ImageDraw.Draw(canvas)
    size = 8
    width = 2
    draw.line([(cx - size, cy), (cx + size, cy)], fill=(255, 0, 0, 200), width=width)
    draw.line([(cx, cy - size), (cx, cy + size)], fill=(255, 0, 0, 200), width=width)
    draw.ellipse(
        [cx - size, cy - size, cx + size, cy + size],
        outline=(255, 0, 0, 200),
        width=width,
    )


# ============================================================
# ベースマップ取得
# ============================================================
def fetch_base_canvas(zoom, center_tx, center_ty, tile_count, base_key="pale"):
    """ベースマップタイルを結合してキャンバスを作成"""
    side = tile_count * 2 + 1
    canvas_size = side * TILE_SIZE
    canvas = Image.new("RGBA", (canvas_size, canvas_size), (240, 240, 240, 255))

    url_template = TILE_URLS.get(base_key, TILE_URLS["pale"])

    for dy in range(-tile_count, tile_count + 1):
        for dx in range(-tile_count, tile_count + 1):
            tx = center_tx + dx
            ty = center_ty + dy
            tile = download_tile(url_template, zoom, tx, ty)
            if tile:
                px = (dx + tile_count) * TILE_SIZE
                py = (dy + tile_count) * TILE_SIZE
                canvas.paste(tile, (px, py))
            time.sleep(SLEEP_BETWEEN)

    return canvas


# ============================================================
# ハザードレイヤー描画
# ============================================================
def render_hazard_layer(canvas, zoom, center_tx, center_ty, tile_count, tile_key, opacity):
    """ハザードタイルを取得してキャンバスに重畳"""
    url_template = TILE_URLS.get(tile_key)
    if not url_template:
        print(f"[WARN] 不明なタイルキー: {tile_key}")
        return False

    has_data = False

    for dy in range(-tile_count, tile_count + 1):
        for dx in range(-tile_count, tile_count + 1):
            tx = center_tx + dx
            ty = center_ty + dy
            tile = download_tile(url_template, zoom, tx, ty)
            if tile:
                arr = np.array(tile)
                if arr[:, :, 3].max() > 0:
                    has_data = True

                arr_f = arr.astype(np.float64)
                arr_f[:, :, 3] *= opacity
                overlay = Image.fromarray(arr_f.astype(np.uint8), "RGBA")

                px = (dx + tile_count) * TILE_SIZE
                py = (dy + tile_count) * TILE_SIZE
                canvas.alpha_composite(overlay, (px, py))
            time.sleep(SLEEP_BETWEEN)

    return has_data


# ============================================================
# 色別標高図（relief）描画
# ============================================================
def render_relief(canvas, zoom, center_tx, center_ty, tile_count, opacity):
    """
    色別標高図を描画。
    reliefタイルの最大ズームは15。zoom > 15 の場合は
    z=15タイルの該当部分を切り出して拡大する。
    """
    url_template = TILE_URLS["relief"]
    max_native_zoom = 15

    if zoom <= max_native_zoom:
        for dy in range(-tile_count, tile_count + 1):
            for dx in range(-tile_count, tile_count + 1):
                tx = center_tx + dx
                ty = center_ty + dy
                tile = download_tile(url_template, zoom, tx, ty)
                if tile:
                    arr = np.array(tile, dtype=np.float64)
                    arr[:, :, 3] *= opacity
                    overlay = Image.fromarray(arr.astype(np.uint8), "RGBA")
                    px = (dx + tile_count) * TILE_SIZE
                    py = (dy + tile_count) * TILE_SIZE
                    canvas.alpha_composite(overlay, (px, py))
                time.sleep(SLEEP_BETWEEN)
    else:
        diff = zoom - max_native_zoom
        scale = 2 ** diff
        sub_size = TILE_SIZE // scale

        src_tile_cache = {}

        for dy in range(-tile_count, tile_count + 1):
            for dx in range(-tile_count, tile_count + 1):
                cur_tx = center_tx + dx
                cur_ty = center_ty + dy

                src_tx = cur_tx >> diff
                src_ty = cur_ty >> diff

                key = (src_tx, src_ty)
                if key not in src_tile_cache:
                    src_tile_cache[key] = download_tile(
                        url_template, max_native_zoom, src_tx, src_ty
                    )
                    time.sleep(SLEEP_BETWEEN)

                tile = src_tile_cache[key]
                if not tile:
                    continue

                inner_x = cur_tx - (src_tx << diff)
                inner_y = cur_ty - (src_ty << diff)

                crop_box = (
                    inner_x * sub_size,
                    inner_y * sub_size,
                    (inner_x + 1) * sub_size,
                    (inner_y + 1) * sub_size,
                )
                sub = tile.crop(crop_box).resize(
                    (TILE_SIZE, TILE_SIZE), Image.LANCZOS
                )

                arr = np.array(sub, dtype=np.float64)
                arr[:, :, 3] *= opacity
                overlay = Image.fromarray(arr.astype(np.uint8), "RGBA")

                px = (dx + tile_count) * TILE_SIZE
                py = (dy + tile_count) * TILE_SIZE
                canvas.alpha_composite(overlay, (px, py))

    return True


# ============================================================
# DEM標高ヒートマップ描画
# ============================================================
DEM_COLORS = [
    (0, (0, 0, 128)),
    (10, (0, 100, 200)),
    (30, (0, 180, 100)),
    (50, (100, 200, 50)),
    (100, (255, 255, 0)),
    (200, (255, 165, 0)),
    (500, (255, 50, 0)),
    (1000, (180, 0, 0)),
    (2000, (120, 60, 30)),
    (3000, (200, 200, 200)),
    (4000, (255, 255, 255)),
]


def elev_to_color(elev):
    """標高値 → RGB色"""
    if elev is None or elev < 0:
        return (180, 210, 230)
    for i in range(len(DEM_COLORS) - 1):
        e0, c0 = DEM_COLORS[i]
        e1, c1 = DEM_COLORS[i + 1]
        if e0 <= elev <= e1:
            t = (elev - e0) / (e1 - e0)
            r = int(c0[0] + (c1[0] - c0[0]) * t)
            g = int(c0[1] + (c1[1] - c0[1]) * t)
            b = int(c0[2] + (c1[2] - c0[2]) * t)
            return (r, g, b)
    return DEM_COLORS[-1][1]


def parse_dem_txt_tile(url_template, zoom, tx, ty):
    """DEMテキストタイルを取得してnumpy配列(256x256)で返す"""
    url = url_template.format(z=zoom, x=tx, y=ty)
    try:
        resp = requests.get(url, timeout=REQUEST_TIMEOUT)
        if resp.status_code != 200:
            return None
        lines = resp.text.strip().split("\n")
        data = np.full((TILE_SIZE, TILE_SIZE), np.nan)
        for row_idx, line in enumerate(lines):
            if row_idx >= TILE_SIZE:
                break
            vals = line.split(",")
            for col_idx, val in enumerate(vals):
                if col_idx >= TILE_SIZE:
                    break
                val = val.strip()
                if val and val != "e":
                    try:
                        data[row_idx, col_idx] = float(val)
                    except ValueError:
                        pass
        return data
    except Exception:
        return None


def render_dem_heatmap(canvas, zoom, center_tx, center_ty, tile_count, opacity):
    """DEM標高データからヒートマップを描画"""
    dem_zoom = min(zoom, 14)
    diff = zoom - dem_zoom

    url_5a = TILE_URLS["dem5a_txt"]
    url_dem = TILE_URLS["dem_txt"]

    for dy in range(-tile_count, tile_count + 1):
        for dx in range(-tile_count, tile_count + 1):
            if diff == 0:
                cur_tx = center_tx + dx
                cur_ty = center_ty + dy
                data = parse_dem_txt_tile(url_5a, dem_zoom, cur_tx, cur_ty)
                if data is None:
                    data = parse_dem_txt_tile(url_dem, dem_zoom, cur_tx, cur_ty)
                if data is None:
                    continue

                tile_img = Image.new("RGBA", (TILE_SIZE, TILE_SIZE))
                pixels = tile_img.load()
                for py_idx in range(TILE_SIZE):
                    for px_idx in range(TILE_SIZE):
                        e = data[py_idx, px_idx]
                        if np.isnan(e):
                            continue
                        r, g, b = elev_to_color(e)
                        pixels[px_idx, py_idx] = (r, g, b, int(255 * opacity))
            else:
                cur_tx = center_tx + dx
                cur_ty = center_ty + dy
                src_tx = cur_tx >> diff
                src_ty = cur_ty >> diff
                data = parse_dem_txt_tile(url_5a, dem_zoom, src_tx, src_ty)
                if data is None:
                    data = parse_dem_txt_tile(url_dem, dem_zoom, src_tx, src_ty)
                if data is None:
                    continue

                scale = 2 ** diff
                sub_size = TILE_SIZE // scale
                inner_x = cur_tx - (src_tx << diff)
                inner_y = cur_ty - (src_ty << diff)

                sub_data = data[
                    inner_y * sub_size : (inner_y + 1) * sub_size,
                    inner_x * sub_size : (inner_x + 1) * sub_size,
                ]
                tile_img = Image.new("RGBA", (sub_size, sub_size))
                pixels = tile_img.load()
                for py_idx in range(sub_size):
                    for px_idx in range(sub_size):
                        e = sub_data[py_idx, px_idx]
                        if np.isnan(e):
                            continue
                        r, g, b = elev_to_color(e)
                        pixels[px_idx, py_idx] = (r, g, b, int(255 * opacity))
                tile_img = tile_img.resize((TILE_SIZE, TILE_SIZE), Image.NEAREST)

            px_pos = (dx + tile_count) * TILE_SIZE
            py_pos = (dy + tile_count) * TILE_SIZE
            canvas.alpha_composite(tile_img, (px_pos, py_pos))
            time.sleep(SLEEP_BETWEEN)

    return True


def draw_dem_legend(canvas):
    """DEM標高凡例を手動描画（公式画像がないため）"""
    font = _get_font(11)
    items = [
        ("0m", (0, 0, 128)),
        ("10m", (0, 100, 200)),
        ("30m", (0, 180, 100)),
        ("50m", (100, 200, 50)),
        ("100m", (255, 255, 0)),
        ("200m", (255, 165, 0)),
        ("500m", (255, 50, 0)),
        ("1000m", (180, 0, 0)),
        ("2000m", (120, 60, 30)),
        ("3000m+", (200, 200, 200)),
    ]

    box_w = 120
    item_h = 20
    padding = 8
    box_h = len(items) * item_h + padding * 2 + 20
    cw, ch = canvas.size
    box_x0 = cw - box_w - 10
    box_y0 = ch - box_h - 10

    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle(
        [box_x0, box_y0, box_x0 + box_w, box_y0 + box_h],
        fill=(255, 255, 255, 230),
    )
    canvas.alpha_composite(overlay)

    draw2 = ImageDraw.Draw(canvas)
    title_font = _get_font(12)
    draw2.text((box_x0 + padding, box_y0 + 4), "標高", fill=(0, 0, 0), font=title_font)

    y = box_y0 + 22
    for label, color in items:
        draw2.rectangle(
            [box_x0 + padding, y + 2, box_x0 + padding + 16, y + 16],
            fill=color + (255,),
            outline=(128, 128, 128),
        )
        draw2.text((box_x0 + padding + 22, y + 1), label, fill=(0, 0, 0), font=font)
        y += item_h


# ============================================================
# メイン画像生成
# ============================================================
def generate_single_image(
    lat,
    lng,
    layer_id,
    zoom=DEFAULT_ZOOM,
    tile_count=DEFAULT_TILE_COUNT,
    opacity=DEFAULT_OPACITY,
    base_key="pale",
    output_path=None,
    show_marker=DEFAULT_SHOW_MARKER,
    show_title=DEFAULT_SHOW_TITLE,
):
    """
    指定地点・レイヤーのハザードマップ画像を生成して保存。

    Args:
        lat: 緯度
        lng: 経度
        layer_id: OUTPUT_LAYERS のキー
        zoom: ズームレベル
        tile_count: 中心タイルから各方向のタイル数
        opacity: ハザードレイヤーの不透明度 (0.0-1.0)
        base_key: ベースマップキー (pale/std/photo/blank)
        output_path: 保存先パス（Noneなら自動生成）
        show_marker: 中心マーカーを描画するか（デフォルト: False）
        show_title: タイトルバーを描画するか（デフォルト: False）

    Returns:
        保存先パスまたはNone
    """
    if layer_id not in OUTPUT_LAYERS:
        print(f"[ERROR] 不明なレイヤー: {layer_id}")
        print(f"  利用可能: {', '.join(OUTPUT_LAYERS.keys())}")
        return None

    layer_def = OUTPUT_LAYERS[layer_id]
    layer_name = layer_def["name"]
    tile_keys = layer_def["tile_keys"]
    legend_key = layer_def.get("legend_key")
    render_mode = layer_def.get("render_mode", "hazard")

    # ズーム範囲チェック
    z_min, z_max = layer_def["zoom_range"]
    if zoom < z_min or zoom > z_max:
        original_zoom = zoom
        zoom = max(z_min, min(z_max, zoom))
        print(f"[WARN] zoom={original_zoom} は {layer_id} の範囲外 ({z_min}-{z_max})。zoom={zoom} に調整します。")

    print(f"[INFO] {layer_name}")
    print(f"  地点: ({lat}, {lng}), zoom={zoom}, tiles={tile_count}")

    center_tx, center_ty = latlng_to_tile(lat, lng, zoom)

    print("  ベースマップ取得中...")
    canvas = fetch_base_canvas(zoom, center_tx, center_ty, tile_count, base_key)

    has_data = False
    if render_mode == "relief":
        print("  色別標高図描画中...")
        has_data = render_relief(
            canvas, zoom, center_tx, center_ty, tile_count, opacity
        )
    elif render_mode == "dem_heatmap":
        print("  DEM標高図描画中...")
        has_data = render_dem_heatmap(
            canvas, zoom, center_tx, center_ty, tile_count, opacity
        )
    else:
        for tk in tile_keys:
            print(f"  ハザードレイヤ取得中: {tk}")
            result = render_hazard_layer(
                canvas, zoom, center_tx, center_ty, tile_count, tk, opacity
            )
            if result:
                has_data = True

    if not has_data:
        print("  [WARN] この地点にはハザードデータがありません")

    if show_marker:
        cx, cy = latlng_to_pixel(lat, lng, zoom, center_tx, center_ty, tile_count)
        cx = max(0, min(cx, canvas.width - 1))
        cy = max(0, min(cy, canvas.height - 1))
        draw_center_marker(canvas, cx, cy)

    if render_mode == "dem_heatmap":
        draw_dem_legend(canvas)
    elif legend_key:
        print("  凡例貼り付け中...")
        paste_official_legend(canvas, legend_key, layer_name)

    if show_title:
        elev = get_elevation(lat, lng)
        draw_title_bar(canvas, layer_name, lat, lng, zoom, elev)

    if output_path is None:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        fname = f"{layer_id}_{lat:.4f}_{lng:.4f}_z{zoom}.png"
        output_path = OUTPUT_DIR / fname

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    canvas_rgb = Image.new("RGB", canvas.size, (255, 255, 255))
    canvas_rgb.paste(canvas, mask=canvas.split()[3])
    canvas_rgb.save(str(output_path), "PNG", optimize=True)

    print(f"  保存: {output_path}")
    return str(output_path)


# ============================================================
# 全レイヤー一括生成
# ============================================================
def generate_all_layers(
    lat,
    lng,
    zoom=DEFAULT_ZOOM,
    tile_count=DEFAULT_TILE_COUNT,
    opacity=DEFAULT_OPACITY,
    base_key="pale",
    name_prefix="",
    show_marker=DEFAULT_SHOW_MARKER,
    show_title=DEFAULT_SHOW_TITLE,
):
    """
    指定地点に対して全レイヤーの画像を一括生成する。

    同一地点ではベースマップタイルをキャッシュで再利用するため、
    個別呼び出しより効率的。

    Args:
        lat, lng: 緯度経度
        zoom: ズームレベル
        tile_count: タイル数
        opacity: 不透明度
        base_key: ベースマップキー
        name_prefix: ファイル名に付与するプレフィックス（地点名等）
        show_marker: 中心マーカー描画（デフォルト: False）
        show_title: タイトルバー描画（デフォルト: False）

    Returns:
        list of (layer_id, output_path or None)
    """
    results = []
    total = len(ALL_LAYER_IDS)

    if name_prefix:
        safe_prefix = "".join(
            c if c.isalnum() or c in "-_" else "_" for c in name_prefix
        )
    else:
        safe_prefix = f"{lat:.4f}_{lng:.4f}"

    print(f"\n[INFO] 全レイヤー一括生成: {total}レイヤー")
    print(f"  地点: ({lat}, {lng}), prefix={safe_prefix}")

    for idx, layer_id in enumerate(ALL_LAYER_IDS):
        print(f"\n  --- レイヤー [{idx + 1}/{total}] {layer_id} ---")

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        fname = f"{layer_id}_{safe_prefix}_z{zoom}.png"
        out_path = OUTPUT_DIR / fname

        path = generate_single_image(
            lat=lat,
            lng=lng,
            layer_id=layer_id,
            zoom=zoom,
            tile_count=tile_count,
            opacity=opacity,
            base_key=base_key,
            output_path=out_path,
            show_marker=show_marker,
            show_title=show_title,
        )
        results.append((layer_id, path))

    succeeded = sum(1 for _, p in results if p is not None)
    print(f"\n[INFO] 全レイヤー一括生成完了: {succeeded}/{total} 成功")
    return results


# ============================================================
# CSV処理（inputフォルダ基準）
# ============================================================
def resolve_csv_path(csv_arg):
    """
    CSV引数をinputフォルダ基準で解決する。

    優先順位:
      1. そのままのパスが存在する → そのまま使用
      2. input/ 配下にファイル名で存在する → input/ファイル名
      3. input/ 配下にパスとして存在する → input/パス
      4. どれもなければ None
    """
    p = Path(csv_arg)
    if p.is_file():
        return p
    p_in_input = INPUT_DIR / p.name
    if p_in_input.is_file():
        return p_in_input
    p_in_input2 = INPUT_DIR / csv_arg
    if p_in_input2.is_file():
        return p_in_input2
    return None


def load_csv(csv_path):
    """
    CSVファイルを読み込む。

    必須列: lat, lng
    任意列: name, layer, zoom, tile_count, opacity, base

    Returns:
        list of dict
    """
    records = []
    with open(csv_path, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                rec = {
                    "lat": float(row["lat"]),
                    "lng": float(row["lng"]),
                    "name": row.get("name", ""),
                    "layer": row.get("layer", ""),
                    "zoom": int(row["zoom"]) if row.get("zoom") else None,
                    "tile_count": (
                        int(row["tile_count"]) if row.get("tile_count") else None
                    ),
                    "opacity": (
                        float(row["opacity"]) if row.get("opacity") else None
                    ),
                    "base": row.get("base", ""),
                }
                records.append(rec)
            except (ValueError, KeyError) as e:
                print(f"[WARN] CSV行スキップ: {e} -> {row}")
    return records


def process_csv(
    csv_arg,
    layer_id=None,
    zoom=DEFAULT_ZOOM,
    tile_count=DEFAULT_TILE_COUNT,
    opacity=DEFAULT_OPACITY,
    base_key="pale",
    show_marker=DEFAULT_SHOW_MARKER,
    show_title=DEFAULT_SHOW_TITLE,
):
    """
    CSVの全行を処理して画像を生成。
    ファイル名のみの場合は input/ フォルダから読み込む。

    layer_id が "all"/None/空 → CSV行ごとにlayer列を参照し、
    それも "all"/空 なら全レイヤーを出力。
    """
    csv_path = resolve_csv_path(csv_arg)
    if csv_path is None:
        print(f"[ERROR] CSVファイルが見つかりません: {csv_arg}")
        print(f"  検索パス:")
        print(f"    - {Path(csv_arg).resolve()}")
        print(f"    - {INPUT_DIR / Path(csv_arg).name}")
        print(f"  input/ フォルダにCSVを配置してください: {INPUT_DIR}")
        return

    print(f"[INFO] CSV読み込み: {csv_path}")
    records = load_csv(csv_path)
    if not records:
        print("[ERROR] CSVにデータがありません")
        return

    print(f"[INFO] {len(records)}件のデータを処理します")

    for i, rec in enumerate(records):
        print(f"\n{'=' * 60}")
        print(f"[INFO] CSV行 [{i + 1}/{len(records)}]  {rec.get('name', '')}")
        print(f"{'=' * 60}")

        # レイヤー決定: CSV行 → コマンドライン引数 → デフォルト(all)
        row_layer = rec["layer"].strip() if rec["layer"] else ""
        effective_layer = row_layer or (layer_id if layer_id else DEFAULT_LAYER)

        r_zoom = rec["zoom"] if rec["zoom"] is not None else zoom
        r_tc = rec["tile_count"] if rec["tile_count"] is not None else tile_count
        r_op = rec["opacity"] if rec["opacity"] is not None else opacity
        r_base = rec["base"] or base_key

        name_part = rec["name"] or f"{rec['lat']:.4f}_{rec['lng']:.4f}"
        safe_name = "".join(
            c if c.isalnum() or c in "-_" else "_" for c in name_part
        )

        # レイヤーIDリストを解決
        layer_ids = resolve_layer_ids(effective_layer)
        if not layer_ids:
            print(f"[WARN] 有効なレイヤーがありません: '{effective_layer}'")
            continue

        if len(layer_ids) == 1:
            # 単一レイヤー
            lid = layer_ids[0]
            fname = f"{lid}_{safe_name}_z{r_zoom}.png"
            out_path = OUTPUT_DIR / fname
            generate_single_image(
                lat=rec["lat"],
                lng=rec["lng"],
                layer_id=lid,
                zoom=r_zoom,
                tile_count=r_tc,
                opacity=r_op,
                base_key=r_base,
                output_path=out_path,
                show_marker=show_marker,
                show_title=show_title,
            )
        else:
            # 複数レイヤー（all含む）
            generate_all_layers(
                lat=rec["lat"],
                lng=rec["lng"],
                zoom=r_zoom,
                tile_count=r_tc,
                opacity=r_op,
                base_key=r_base,
                name_prefix=safe_name,
                show_marker=show_marker,
                show_title=show_title,
            )

        # 地点ごとにタイルキャッシュをクリア（メモリ節約）
        clear_tile_cache()

    print(f"\n[INFO] CSV処理完了。出力先: {OUTPUT_DIR}")


# ============================================================
# inputフォルダ内のCSV操作
# ============================================================
def list_input_csvs():
    """inputフォルダ内のCSVファイル一覧を返す"""
    if not INPUT_DIR.exists():
        return []
    return sorted(INPUT_DIR.glob("*.csv"))


def process_all_csvs_in_input(
    layer_id=None,
    zoom=DEFAULT_ZOOM,
    tile_count=DEFAULT_TILE_COUNT,
    opacity=DEFAULT_OPACITY,
    base_key="pale",
    show_marker=DEFAULT_SHOW_MARKER,
    show_title=DEFAULT_SHOW_TITLE,
):
    """inputフォルダ内の全CSVを処理"""
    csvs = list_input_csvs()
    if not csvs:
        print(f"[ERROR] input/ フォルダにCSVファイルがありません: {INPUT_DIR}")
        print("  --init-sample でサンプルCSVを作成できます。")
        return

    print(f"[INFO] input/ フォルダ内のCSV: {len(csvs)}件")
    for csv_path in csvs:
        print(f"\n{'#' * 60}")
        print(f"[INFO] 処理中: {csv_path.name}")
        print(f"{'#' * 60}")
        process_csv(
            csv_arg=str(csv_path),
            layer_id=layer_id,
            zoom=zoom,
            tile_count=tile_count,
            opacity=opacity,
            base_key=base_key,
            show_marker=show_marker,
            show_title=show_title,
        )


# ============================================================
# サンプルCSV作成
# ============================================================
def create_sample_csv():
    """サンプルCSVをinput/フォルダに生成"""
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    sample_path = INPUT_DIR / "sample_locations.csv"

    rows = [
        {
            "name": "東京駅",
            "lat": "35.6812",
            "lng": "139.7671",
            "layer": "",
            "zoom": "15",
            "tile_count": "",
            "opacity": "",
            "base": "",
        },
        {
            "name": "広島市安佐南区",
            "lat": "34.4520",
            "lng": "132.4700",
            "layer": "",
            "zoom": "15",
            "tile_count": "",
            "opacity": "",
            "base": "",
        },
        {
            "name": "川崎市高津区",
            "lat": "35.6040",
            "lng": "139.6180",
            "layer": "",
            "zoom": "15",
            "tile_count": "",
            "opacity": "",
            "base": "",
        },
        {
            "name": "熱海市伊豆山",
            "lat": "35.1190",
            "lng": "139.0690",
            "layer": "",
            "zoom": "15",
            "tile_count": "",
            "opacity": "",
            "base": "",
        },
        {
            "name": "倉敷市真備町",
            "lat": "34.6150",
            "lng": "133.6830",
            "layer": "",
            "zoom": "14",
            "tile_count": "4",
            "opacity": "",
            "base": "",
        },
        {
            "name": "富士山",
            "lat": "35.3606",
            "lng": "138.7274",
            "layer": "",
            "zoom": "13",
            "tile_count": "3",
            "opacity": "0.8",
            "base": "",
        },
    ]

    fieldnames = ["name", "lat", "lng", "layer", "zoom", "tile_count", "opacity", "base"]
    with open(sample_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    print(f"[INFO] サンプルCSV作成: {sample_path}")
    print(f"  列: {', '.join(fieldnames)}")
    print(f"  {len(rows)}件のサンプルデータを含みます")
    print(f"  layer列が空欄 → 全{len(ALL_LAYER_IDS)}レイヤーを自動生成します")


# ============================================================
# CLI
# ============================================================
def list_layers():
    """利用可能なレイヤー一覧を表示"""
    print(f"利用可能なレイヤー ({len(OUTPUT_LAYERS)}種):")
    print(f"  「all」を指定すると全レイヤーを一括出力します")
    print("-" * 70)
    for key, layer_def in OUTPUT_LAYERS.items():
        name = layer_def["name"]
        cat = layer_def["category"]
        z_min, z_max = layer_def["zoom_range"]
        tiles = ", ".join(layer_def["tile_keys"])
        legend = layer_def.get("legend_key", "なし") or "なし"
        print(f"  {key:30s} {name}")
        print(f"    {'':30s} カテゴリ: {cat}, zoom: {z_min}-{z_max}")
        print(f"    {'':30s} タイル: {tiles}")
        print(f"    {'':30s} 凡例: {legend}")
        print()


def main():
    parser = argparse.ArgumentParser(
        description="重ねるハザードマップ画像生成ツール",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"""
使用例:
  # 引数なし → input/ 内の全CSV × 全レイヤーを自動処理
  python hazard_map.py

  # 単一地点 → 全レイヤー出力（デフォルト）
  python hazard_map.py --lat 35.6812 --lng 139.7671

  # 単一地点 → 特定レイヤーのみ
  python hazard_map.py --lat 35.6812 --lng 139.7671 --layer flood_max

  # 単一地点 → カンマ区切りで複数レイヤー
  python hazard_map.py --lat 35.6812 --lng 139.7671 --layer flood_max,sediment,tsunami

  # マーカーとタイトルを表示する場合
  python hazard_map.py --lat 35.6812 --lng 139.7671 --marker --title

  # CSV一括処理（layer列が空なら全レイヤー出力）
  python hazard_map.py --csv sample_locations.csv

  # input/フォルダ内の全CSV一括処理
  python hazard_map.py --csv-all

  # レイヤー一覧
  python hazard_map.py --list-layers

  # サンプルCSV作成（input/フォルダに出力）
  python hazard_map.py --init-sample

レイヤー数: {len(OUTPUT_LAYERS)}種
デフォルト: layer未指定時は全レイヤー出力
デフォルト: マーカー・タイトルは非表示（--marker / --title で有効化）

ディレクトリ構成:
  hazard_map.py
  input/          ← CSVファイルを配置（layer列空欄で全レイヤー出力）
    sample_locations.csv
  output/         ← 生成画像の出力先

出典: ハザードマップポータルサイト
      https://disaportal.gsi.go.jp/
""",
    )

    # 動作モード
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--list-layers", action="store_true", help="利用可能レイヤー一覧")
    mode_group.add_argument("--init-sample", action="store_true", help="サンプルCSVをinput/に作成")
    mode_group.add_argument(
        "--csv",
        type=str,
        metavar="FILE",
        help="CSV一括処理（ファイル名のみならinput/から読込）",
    )
    mode_group.add_argument("--csv-all", action="store_true", help="input/内の全CSVを一括処理")
    mode_group.add_argument("--list-csv", action="store_true", help="input/内のCSV一覧")

    # 単一地点
    parser.add_argument("--lat", type=float, help="緯度")
    parser.add_argument("--lng", type=float, help="経度")
    parser.add_argument(
        "--layer",
        type=str,
        default=DEFAULT_LAYER,
        help=f"レイヤーID (デフォルト: {DEFAULT_LAYER})  「all」で全レイヤー、カンマ区切りで複数指定可",
    )

    # オプション
    parser.add_argument(
        "--zoom", "-z", type=int, default=DEFAULT_ZOOM,
        help=f"ズームレベル (デフォルト: {DEFAULT_ZOOM})",
    )
    parser.add_argument(
        "--tiles", "-t", type=int, default=DEFAULT_TILE_COUNT,
        help=f"タイル数 (デフォルト: {DEFAULT_TILE_COUNT})",
    )
    parser.add_argument(
        "--opacity", "-o", type=float, default=DEFAULT_OPACITY,
        help=f"不透明度 0.0-1.0 (デフォルト: {DEFAULT_OPACITY})",
    )
    parser.add_argument(
        "--base", "-b", type=str, default="pale",
        choices=["pale", "std", "photo", "blank"],
        help="ベースマップ (デフォルト: pale)",
    )
    parser.add_argument("--output", type=str, metavar="PATH", help="出力ファイルパス（単一レイヤー時のみ有効）")

    # マーカー・タイトル（デフォルトOFF、フラグで有効化）
    parser.add_argument("--marker", action="store_true", help="中心マーカーを表示")
    parser.add_argument("--title", action="store_true", help="タイトルバーを表示")

    args = parser.parse_args()

    # マーカー・タイトルの状態
    show_marker = args.marker
    show_title = args.title

    # --- 動作モード分岐 ---
    if args.list_layers:
        list_layers()
        return

    if args.init_sample:
        create_sample_csv()
        return

    if args.list_csv:
        csvs = list_input_csvs()
        if not csvs:
            print(f"[INFO] input/ フォルダにCSVファイルがありません: {INPUT_DIR}")
            print("  --init-sample でサンプルCSVを作成できます。")
        else:
            print(f"input/ フォルダ内のCSV ({len(csvs)}件):")
            for p in csvs:
                size = p.stat().st_size
                print(f"  {p.name:40s} ({size:,} bytes)")
        return

    if args.csv:
        process_csv(
            csv_arg=args.csv,
            layer_id=args.layer,
            zoom=args.zoom,
            tile_count=args.tiles,
            opacity=args.opacity,
            base_key=args.base,
            show_marker=show_marker,
            show_title=show_title,
        )
        return

    if args.csv_all:
        process_all_csvs_in_input(
            layer_id=args.layer,
            zoom=args.zoom,
            tile_count=args.tiles,
            opacity=args.opacity,
            base_key=args.base,
            show_marker=show_marker,
            show_title=show_title,
        )
        return

    # --- 単一地点モード ---
    if args.lat is not None and args.lng is not None:
        layer_ids = resolve_layer_ids(args.layer)
        if not layer_ids:
            print("[ERROR] 有効なレイヤーがありません")
            return

        if len(layer_ids) == 1:
            # 単一レイヤー
            generate_single_image(
                lat=args.lat,
                lng=args.lng,
                layer_id=layer_ids[0],
                zoom=args.zoom,
                tile_count=args.tiles,
                opacity=args.opacity,
                base_key=args.base,
                output_path=args.output,
                show_marker=show_marker,
                show_title=show_title,
            )
        else:
            # 複数レイヤー（all含む）
            if args.output:
                print("[WARN] --output は複数レイヤー出力時には無視されます（自動命名）")
            generate_all_layers(
                lat=args.lat,
                lng=args.lng,
                zoom=args.zoom,
                tile_count=args.tiles,
                opacity=args.opacity,
                base_key=args.base,
                show_marker=show_marker,
                show_title=show_title,
            )
        return

    # --- 引数なし → input/ 内の全CSVを自動処理 ---
    csvs = list_input_csvs()
    if csvs:
        print(f"[INFO] 引数未指定のため input/ 内の全CSV ({len(csvs)}件) を自動処理します")
        print(f"  レイヤー: {args.layer}（デフォルト=all → 全{len(ALL_LAYER_IDS)}レイヤー）")
        print(f"  マーカー: {'ON' if show_marker else 'OFF'}  タイトル: {'ON' if show_title else 'OFF'}")
        print(f"  入力: {INPUT_DIR}")
        print(f"  出力: {OUTPUT_DIR}")
        print()
        process_all_csvs_in_input(
            layer_id=args.layer,
            zoom=args.zoom,
            tile_count=args.tiles,
            opacity=args.opacity,
            base_key=args.base,
            show_marker=show_marker,
            show_title=show_title,
        )
    else:
        # CSVもない場合
        print(f"[INFO] input/ フォルダにCSVがありません: {INPUT_DIR}")
        print()
        print("  使い方:")
        print("    1. サンプルCSV作成:  python hazard_map.py --init-sample")
        print("    2. 自動処理:         python hazard_map.py")
        print()
        print("  または単一地点指定（全レイヤー出力）:")
        print("    python hazard_map.py --lat 35.68 --lng 139.77")
        print()
        print("  マーカー・タイトルを表示:")
        print("    python hazard_map.py --lat 35.68 --lng 139.77 --marker --title")
        print()
        print("  レイヤー一覧:")
        print("    python hazard_map.py --list-layers")


if __name__ == "__main__":
    main()
