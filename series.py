import json
import os
import time
import concurrent.futures
import requests

# --- AYARLAR ---
API_KEY = os.getenv("TMDB_API_KEY", "6fabef7bd74e01efcd81d35c39c4a049")
BASE_URL = "https://api.themoviedb.org/3"
VIXOLITY_BASE = os.getenv("VIXOLITY_BASE", "https://ha.vixolity.com/vs").rstrip("/")
IMG_URL = "https://image.tmdb.org/t/p/w500"

MAX_WORKERS = 30
PAGE_DEPTH_ARCHIVE = 3
PAGE_DEPTH_NEW = 10
SAVE_EVERY_N_SERIES = 15

# --- GÜVENLİK AYARI ---
MAX_RUN_TIME = 19800  # 5.5 saat

os.makedirs("output/diziler", exist_ok=True)
JSON_FILE = "output/series_all.json"
M3U_FILE = "output/series_all.m3u"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Referer": f"{VIXOLITY_BASE}/"
}

NEW_YEARS = [2026, 2025]
ARCHIVE_YEARS = range(2024, 1990, -1)

GENRES = {
    10759: "Aksiyon & Macera",
    16: "Animasyon",
    35: "Komedi",
    80: "Suç",
    99: "Belgesel",
    18: "Dram",
    10751: "Aile",
    10762: "Çocuk",
    9648: "Gizem",
    10765: "Bilim Kurgu & Fantastik",
    37: "Vahşi Batı"
}

session = requests.Session()
session.headers.update(HEADERS)


def load_existing_data():
    if os.path.exists(JSON_FILE):
        try:
            with open(JSON_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    series_by_id = {item["id"]: item for item in data if isinstance(item, dict) and "id" in item}
                    print(f"--- HAFIZA: {len(series_by_id)} dizi yüklendi. ---")
                    return list(series_by_id.values()), series_by_id
        except Exception as e:
            print(f"--- HAFIZA OKUMA HATASI: {e} ---")
    return [], {}


def check_single_url(url):
    try:
        with session.get(url, timeout=4, allow_redirects=True, stream=True) as response:
            if response.status_code == 200:
                return response.url
    except Exception:
        pass
    return None


def batch_check_urls(url_list):
    valid_urls = set()
    if not url_list:
        return valid_urls
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_to_url = {executor.submit(check_single_url, url): url for url in url_list}
        for future in concurrent.futures.as_completed(future_to_url):
            result = future.result()
            if result:
                valid_urls.add(result)
    return valid_urls


def get_imdb_id(tmdb_id):
    try:
        url = f"{BASE_URL}/tv/{tmdb_id}/external_ids?api_key={API_KEY}"
        r = session.get(url, timeout=5)
        if r.status_code == 200:
            return r.json().get("imdb_id")
    except Exception:
        pass
    return None


def get_series_details(tmdb_id):
    try:
        url = f"{BASE_URL}/tv/{tmdb_id}?api_key={API_KEY}&language=tr-TR"
        r = session.get(url, timeout=5)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def build_m3u_entries(all_series_data):
    entries = []
    for s in all_series_data:
        group = s.get("category", "Diziler")
        logo = s.get("poster", "")
        name = s.get("name", "Bilinmeyen Dizi")
        for ep in s.get("episodes", []):
            entries.append({
                "group": group,
                "logo": logo,
                "name": f"{name} - S{ep['season']} B{ep['episode']}",
                "url": ep["link"]
            })
    return entries


def save_files(all_series_data):
    """Verileri ve M3U listesini diske kaydeder."""
    m3u_entries = build_m3u_entries(all_series_data)
    print("\n--- GÜVENLİ KAYIT YAPILIYOR ---")

    with open(JSON_FILE, "w", encoding="utf-8") as f:
        json.dump(all_series_data, f, ensure_ascii=False, indent=4)

    with open(M3U_FILE, "w", encoding="utf-8") as f:
        f.write("#EXTM3U\n")

        def sort_key(item):
            cat = item.get("group", "")
            if cat == "Son Eklenenler":
                return 0
            if "Yerli" in cat:
                return 1
            return 2

        for item in sorted(m3u_entries, key=sort_key):
            f.write(f'#EXTINF:-1 group-title="{item["group"]}" tvg-logo="{item["logo"]}", {item["name"]}\n')
            f.write(f'{item["url"]}\n')

    print(f"--- KAYIT TAMAMLANDI ({len(all_series_data)} dizi, {len(m3u_entries)} bölüm) ---")


def collect_candidate_episodes(details, imdb_id, existing_pairs=None):
    existing_pairs = existing_pairs or set()
    candidate_links = []
    episode_map = {}

    for season in details.get("seasons", []):
        s_num = season.get("season_number", 0)
        ep_count = season.get("episode_count", 0)
        if s_num and s_num > 0 and ep_count and ep_count > 0:
            for ep in range(1, ep_count + 1):
                if (s_num, ep) in existing_pairs:
                    continue
                link = f"{VIXOLITY_BASE}/{imdb_id}/s{s_num}/e{ep:02d}"
                candidate_links.append(link)
                episode_map[link] = {"s": s_num, "e": ep}

    return candidate_links, episode_map


def process_series_batch(api_url, category_name, series_by_id, all_series_data, add_year=False, dirty_counter=None):
    if dirty_counter is None:
        dirty_counter = [0]

    try:
        response = session.get(api_url, timeout=8)
        if response.status_code != 200:
            return False

        results = response.json().get("results", [])
        if not results:
            return False

        for item in results:
            tmdb_id = item.get("id")
            if not tmdb_id:
                continue

            existing_series = series_by_id.get(tmdb_id)
            imdb_id = existing_series.get("imdb_id") if existing_series else None
            if not imdb_id:
                imdb_id = get_imdb_id(tmdb_id)
            if not imdb_id:
                continue

            # Mevcut dizi ise yalnızca eksik/yeni bölümleri kontrol et
            if existing_series:
                existing_pairs = {
                    (ep.get("season"), ep.get("episode"))
                    for ep in existing_series.get("episodes", [])
                }
                details = get_series_details(tmdb_id)
                if not details:
                    continue

                new_links, episode_map = collect_candidate_episodes(details, imdb_id, existing_pairs)
                if not new_links:
                    continue

                active_new_links = batch_check_urls(new_links)
                if active_new_links:
                    sorted_new = sorted(
                        list(active_new_links),
                        key=lambda x: (episode_map[x]["s"], episode_map[x]["e"])
                    )
                    for link in sorted_new:
                        inf = episode_map[link]
                        existing_series["episodes"].append({
                            "season": inf["s"],
                            "episode": inf["e"],
                            "link": link
                        })

                    existing_series["episodes"].sort(key=lambda x: (x["season"], x["episode"]))
                    dirty_counter[0] += 1
                    print(f"   ↻ Güncellendi: {existing_series['name']} (+{len(sorted_new)} yeni bölüm)")

            # Yeni dizi ise önce s1/e01 ile yayın varlığını doğrula
            else:
                test_link = f"{VIXOLITY_BASE}/{imdb_id}/s1/e01"
                if not check_single_url(test_link):
                    continue

                details = get_series_details(tmdb_id)
                if not details:
                    continue

                series_name = item.get("name") or details.get("name") or "Bilinmeyen Dizi"
                if add_year and item.get("first_air_date"):
                    year = item["first_air_date"].split("-")[0]
                    if year:
                        series_name = f"{series_name} ({year})"

                poster_path = item.get("poster_path") or details.get("poster_path")
                poster = f"{IMG_URL}{poster_path}" if poster_path else ""

                candidate_links, episode_map = collect_candidate_episodes(details, imdb_id)
                if not candidate_links:
                    continue

                active_links = batch_check_urls(candidate_links)
                if active_links:
                    sorted_links = sorted(
                        list(active_links),
                        key=lambda x: (episode_map[x]["s"], episode_map[x]["e"])
                    )

                    series_obj = {
                        "id": tmdb_id,
                        "imdb_id": imdb_id,
                        "name": series_name,
                        "poster": poster,
                        "category": category_name,
                        "episodes": [
                            {
                                "season": episode_map[link]["s"],
                                "episode": episode_map[link]["e"],
                                "link": link
                            }
                            for link in sorted_links
                        ]
                    }

                    series_by_id[tmdb_id] = series_obj
                    all_series_data.append(series_obj)
                    dirty_counter[0] += 1
                    print(f"   + Eklendi: {series_name} ({len(sorted_links)} Bölüm)")

            if dirty_counter[0] >= SAVE_EVERY_N_SERIES:
                save_files(all_series_data)
                dirty_counter[0] = 0

        return True
    except Exception as e:
        print(f"   ! Liste işleme hatası: {e}")
        return False


def main():
    start_time = time.time()
    dirty_counter = [0]

    all_series_data, series_by_id = load_existing_data()

    def is_time_up():
        if (time.time() - start_time) > MAX_RUN_TIME:
            print(f"\n!!! SÜRE DOLDU ({int((time.time() - start_time) / 60)} dk). GÜVENLİ ÇIKIŞ YAPILIYOR !!!")
            return True
        return False

    # 1. VİTRİN
    print("\n=== BÖLÜM 1: VİTRİN ===")
    for year in NEW_YEARS:
        if is_time_up():
            break
        print(f"> {year}...")
        for page in range(1, PAGE_DEPTH_NEW + 1):
            if is_time_up():
                break
            url = f"{BASE_URL}/discover/tv?api_key={API_KEY}&language=tr-TR&sort_by=popularity.desc&first_air_date_year={year}&page={page}"
            process_series_batch(url, "Son Eklenenler", series_by_id, all_series_data, dirty_counter=dirty_counter)

    # 2. YERLİ
    if not is_time_up():
        print("\n=== BÖLÜM 2: YERLİ ===")
        for page in range(1, 11):
            if is_time_up():
                break
            url = f"{BASE_URL}/discover/tv?api_key={API_KEY}&language=tr-TR&sort_by=popularity.desc&with_original_language=tr&page={page}"
            process_series_batch(url, "Diziler | Yerli", series_by_id, all_series_data, add_year=True, dirty_counter=dirty_counter)

    # 3. ARŞİV
    if not is_time_up():
        print("\n=== BÖLÜM 3: ARŞİV ===")
        for year in ARCHIVE_YEARS:
            if is_time_up():
                break
            print(f"\n> Yıl: {year}...")
            for genre_id, genre_name in GENRES.items():
                if is_time_up():
                    break
                for page in range(1, PAGE_DEPTH_ARCHIVE + 1):
                    if is_time_up():
                        break
                    url = f"{BASE_URL}/discover/tv?api_key={API_KEY}&language=tr-TR&sort_by=popularity.desc&first_air_date_year={year}&with_genres={genre_id}&page={page}"
                    process_series_batch(url, f"Diziler | {genre_name}", series_by_id, all_series_data, add_year=True, dirty_counter=dirty_counter)

    save_files(all_series_data)
    print(f"Toplam Süre: {int(time.time() - start_time)} saniye.")


if __name__ == "__main__":
    main()
