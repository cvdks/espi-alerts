#!/usr/bin/env python3
"""
Darmowe powiadomienia o raportach ESPI/EBI wybranych spółek.

Źródło:  publiczna lista raportów na https://www.gpw.pl/komunikaty
Push:    ntfy (https://ntfy.sh, darmowa aplikacja na iPhone/Android)
         i/lub bot Telegram (opcjonalnie).

Tylko biblioteka standardowa Pythona 3.8+, nic nie trzeba instalować.

Użycie:
  python3 espi_alerts.py            # działa w pętli, sprawdza co ~60 s
  python3 espi_alerts.py --once     # jedno sprawdzenie (np. dla GitHub Actions / crona)
  python3 espi_alerts.py --test     # wysyła testowe powiadomienie
  python3 espi_alerts.py --list     # pokazuje najnowsze raporty i czy pasują do listy
"""
import argparse
import base64
import html
import json
import os
import random
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.environ.get("ESPI_CONFIG", os.path.join(HERE, "config.json"))
STATE_FILE = os.environ.get("ESPI_STATE", os.path.join(HERE, "state.json"))

GPW = "https://www.gpw.pl"
LIST_URL = GPW + "/ajaxindex.php"
UA = "Mozilla/5.0 (espi-alerts; personal use)"

RETRY_DELAYS = (5, 15, 30)   # sekundy przerwy między kolejnymi próbami pobrania listy
ONCE_LIMIT = 300             # przy --once przerwy między sprawdzeniami bywają wielogodzinne
MAX_SILENCE = timedelta(hours=12)   # dopiero po tylu godzinach bez udanego sprawdzenia --once kończy się błędem


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------- konfiguracja

def load_config():
    with open(CONFIG_FILE, encoding="utf-8") as f:
        cfg = json.load(f)
    # Sekrety mogą przyjść ze zmiennych środowiskowych (np. GitHub Secrets).
    cfg["ntfy_topic"] = os.environ.get("NTFY_TOPIC", cfg.get("ntfy_topic", "")).strip()
    cfg["ntfy_server"] = os.environ.get("NTFY_SERVER", cfg.get("ntfy_server", "https://ntfy.sh")).rstrip("/")
    cfg["telegram_token"] = os.environ.get("TELEGRAM_TOKEN", cfg.get("telegram_token", "")).strip()
    cfg["telegram_chat_id"] = os.environ.get("TELEGRAM_CHAT_ID", str(cfg.get("telegram_chat_id", ""))).strip()
    cfg.setdefault("companies", [])
    cfg.setdefault("keywords", [])
    cfg.setdefault("interval_seconds", 60)
    if not cfg["ntfy_topic"] and not cfg["telegram_token"]:
        log("Brak kanału powiadomień: ustaw ntfy_topic (albo telegram_token + telegram_chat_id). Kończę.")
        sys.exit(0)
    return cfg


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


# ------------------------------------------------------------ pobieranie listy

def fetch_reports(limit=50):
    """Zwraca listę najnowszych raportów ESPI/EBI (od najnowszego)."""
    form = [
        ("action", "GPWEspiReportUnion"), ("start", "ajaxSearch"), ("page", "komunikaty"),
        ("format", "html"), ("lang", "PL"), ("letter", ""), ("offset", "0"), ("limit", str(limit)),
        ("categoryRaports[]", "ESPI"), ("categoryRaports[]", "EBI"),
        ("typeRaports[]", "RB"), ("typeRaports[]", "P"), ("typeRaports[]", "Q"),
        ("typeRaports[]", "O"), ("typeRaports[]", "R"),
        ("searchText", ""), ("date", ""),
    ]
    req = urllib.request.Request(
        LIST_URL,
        data=urllib.parse.urlencode(form).encode(),
        headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        text = r.read().decode("utf-8", "replace")
    reports = parse_reports(text)
    if not reports:
        raise ValueError("pusta lista z GPW (zmiana strony lub chwilowy błąd)")
    return reports


def fetch_with_retry(limit):
    for delay in RETRY_DELAYS:
        try:
            return fetch_reports(limit)
        except Exception as e:
            log(f"Nie udało się pobrać listy z GPW ({e}), ponawiam za {delay} s.")
            time.sleep(delay)
    return fetch_reports(limit)


def _clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def parse_reports(text):
    reports = []
    for li in re.findall(r"<li\b.*?</li>", text, flags=re.S | re.I):
        m_id = re.search(r'href="(komunikat\?geru_id=(\d+)[^"]*)"', li)
        m_date = re.search(r'<span class="date">(.*?)</span>', li, flags=re.S)
        m_name = re.search(r'<strong class="name">(.*?)</strong>', li, flags=re.S)
        if not (m_id and m_date and m_name):
            continue
        m_title = re.search(r"<p>(.*?)</p>", li, flags=re.S)
        parts = [p.strip() for p in _clean(m_date.group(1)).split("|")]
        company = _clean(m_name.group(1))
        isin = ""
        m_isin = re.search(r"\(([A-Z]{2}[A-Z0-9]{9}\d)\)\s*$", company)
        if m_isin:
            isin = m_isin.group(1)
            company = company[: m_isin.start()].strip()
        reports.append({
            "id": int(m_id.group(2)),
            "date": parts[0] if parts else "",
            "kind": " | ".join(parts[1:]),          # np. "Bieżący | ESPI | 111/2026"
            "company": company,
            "isin": isin,
            "title": _clean(m_title.group(1)) if m_title else "",
            "url": GPW + "/" + html.unescape(m_id.group(1)),
        })
    reports.sort(key=lambda r: r["id"], reverse=True)
    return reports


# ------------------------------------------------------------------ filtrowanie

def _norm(s):
    return s.casefold()


def matches(report, cfg):
    """Raport pasuje, jeśli nazwa/ISIN zawiera któryś wpis z 'companies'
    albo tytuł zawiera któreś słowo z 'keywords'. "notify_all": true
    = wszystkie raporty."""
    if cfg.get("notify_all"):
        return True
    companies = [_norm(c) for c in cfg["companies"] if c.strip()]
    keywords = [_norm(k) for k in cfg["keywords"] if k.strip()]
    hay_company = _norm(report["company"] + " " + report["isin"])
    hay_title = _norm(report["title"])
    return any(c in hay_company for c in companies) or any(k in hay_title for k in keywords)


# ---------------------------------------------------------------- powiadomienia

def _short_name(company):
    for suffix in (" SPÓŁKA AKCYJNA", " S.A.", " SA", " SPÓŁKA EUROPEJSKA", " SE"):
        if company.upper().endswith(suffix):
            return company[: -len(suffix)].strip()
    return company


def notify(cfg, title, body, url=None):
    ok = True
    if cfg["ntfy_topic"]:
        headers = {
            # polskie znaki w nagłówku: kodowanie RFC 2047, obsługiwane przez ntfy
            "Title": "=?UTF-8?B?" + base64.b64encode(title.encode("utf-8")).decode() + "?=",
            "Priority": str(cfg.get("ntfy_priority", "high")),
            "Tags": "chart_with_upwards_trend",
            "User-Agent": UA,
        }
        if url:
            headers["Click"] = url
        req = urllib.request.Request(
            f'{cfg["ntfy_server"]}/{urllib.parse.quote(cfg["ntfy_topic"])}',
            data=body.encode("utf-8"), headers=headers, method="POST")
        try:
            urllib.request.urlopen(req, timeout=20).read()
        except Exception as e:
            ok = False
            log(f"Błąd ntfy: {e}")
    if cfg["telegram_token"] and cfg["telegram_chat_id"]:
        text = f"<b>{html.escape(title)}</b>\n{html.escape(body)}"
        if url:
            text += f'\n<a href="{html.escape(url)}">Otwórz raport</a>'
        data = urllib.parse.urlencode({
            "chat_id": cfg["telegram_chat_id"], "text": text,
            "parse_mode": "HTML", "disable_web_page_preview": "true"}).encode()
        try:
            urllib.request.urlopen(
                f'https://api.telegram.org/bot{cfg["telegram_token"]}/sendMessage',
                data=data, timeout=20).read()
        except Exception as e:
            ok = False
            log(f"Błąd Telegram: {e}")
    return ok


def notify_report(cfg, r):
    title = f'{_short_name(r["company"])} – {r["kind"]}'
    body = (r["title"] or "(bez tytułu)") + f'\n{r["date"]}'
    return notify(cfg, title, body, r["url"])


# ------------------------------------------------------------------- główna pętla

def checked_recently(state):
    try:
        return datetime.now() - datetime.fromisoformat(state["last_check"]) < MAX_SILENCE
    except (KeyError, ValueError):
        return False


def check_once(cfg, state, limit=50):
    reports = fetch_with_retry(limit)
    seen = set(state.get("seen", []))
    first_run = not seen
    # Raporty starsze niż najstarszy zapamiętany nie są nowe, tylko lista sięga dalej wstecz.
    oldest = min(seen, default=0)
    new = [r for r in reversed(reports) if r["id"] not in seen and r["id"] > oldest]   # od najstarszego

    if first_run:
        log(f"Pierwsze uruchomienie: zapamiętuję {len(reports)} obecnych raportów, bez powiadomień.")
    else:
        hits = [r for r in new if matches(r, cfg)]
        if len(new) >= len(reports):
            log("Uwaga: wszystkie pobrane raporty są nowe – część mogła zostać pominięta (zbyt długa przerwa).")
        for r in hits:
            log(f'POWIADOMIENIE: {r["company"]} | {r["kind"]} | {r["title"]}')
            notify_report(cfg, r)
        log(f"Nowych raportów: {len(new)}, pasujących: {len(hits)}")
        if not (cfg["companies"] or cfg["keywords"] or cfg.get("notify_all")):
            log("Lista spółek i słów kluczowych jest pusta – nic nie wysyłam (uzupełnij config.json).")

    seen.update(r["id"] for r in reports)
    state["seen"] = sorted(seen)[-1000:]
    state["last_check"] = datetime.now().isoformat(timespec="seconds")
    save_state(state)


def main():
    ap = argparse.ArgumentParser(description="Powiadomienia ESPI/EBI z gpw.pl")
    ap.add_argument("--once", action="store_true", help="jedno sprawdzenie i koniec")
    ap.add_argument("--test", action="store_true", help="wyślij testowe powiadomienie")
    ap.add_argument("--list", action="store_true", help="pokaż najnowsze raporty")
    args = ap.parse_args()

    if args.list:
        cfg = json.load(open(CONFIG_FILE, encoding="utf-8")) if os.path.exists(CONFIG_FILE) else {}
        cfg.setdefault("companies", []); cfg.setdefault("keywords", [])
        for r in fetch_reports():
            mark = "✔" if matches(r, cfg) else " "
            print(f'{mark} {r["date"]}  {r["company"][:45]:45}  {r["kind"]:28}  {r["title"][:70]}')
        return

    cfg = load_config()
    if args.test:
        ok = notify(cfg, "Test powiadomień ESPI", "Działa! Tak będą wyglądać alerty o nowych raportach.",
                    GPW + "/komunikaty")
        log("Wysłano test." if ok else "Test nie przeszedł – sprawdź konfigurację.")
        return

    state = load_state()
    if args.once:
        try:
            check_once(cfg, state, ONCE_LIMIT)
        except Exception as e:
            if not checked_recently(state):
                raise
            log(f"Sprawdzenie nieudane ({e}). Ostatnie udane: {state['last_check']}. "
                "Zaległe raporty nadrobi następne uruchomienie.")
        return

    log(f'Start. Obserwowane spółki: {", ".join(cfg["companies"]) or "(wszystkie)"}')
    errors = 0
    while True:
        try:
            check_once(cfg, state)
            errors = 0
        except Exception as e:
            errors += 1
            log(f"Błąd sprawdzania ({errors}): {e}")
        base = cfg["interval_seconds"] * (min(errors, 5) + 1)
        time.sleep(base + random.uniform(0, 10))


if __name__ == "__main__":
    main()
