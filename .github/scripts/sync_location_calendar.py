#!/usr/bin/env python3
"""
Sincroniza data/current-location.json com:
1) Agendamentos pendentes no proprio JSON (campo "scheduled.activateAt").
2) Eventos ativos no Google Agenda (via secret GOOGLE_CALENDAR_ICS_URL) com "[CAMPO]" no titulo.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ_BRT = ZoneInfo("America/Sao_Paulo")
LOCATION_FILE = Path(__file__).resolve().parents[2] / "data" / "current-location.json"

BASE_LOCATION = {
    "active": True,
    "city": "Ourinhos",
    "state": "SP",
    "label": "Ourinhos – SP",
    "status": "Base Operacional / Em Operação",
    "coords": [-22.9794, -49.8706],
    "source": "base",
}

BR_STATES = {
    "acre": "AC", "alagoas": "AL", "amapa": "AP", "amazonas": "AM", "bahia": "BA",
    "ceara": "CE", "distrito federal": "DF", "espirito santo": "ES", "goias": "GO",
    "maranhao": "MA", "mato grosso": "MT", "mato grosso do sul": "MS", "minas gerais": "MG",
    "para": "PA", "paraiba": "PB", "parana": "PR", "pernambuco": "PE", "piaui": "PI",
    "rio de janeiro": "RJ", "rio grande do norte": "RN", "rio grande do sul": "RS",
    "rondonia": "RO", "roraima": "RR", "santa catarina": "SC", "sao paulo": "SP",
    "sergipe": "SE", "tocantins": "TO",
}


def strip_accents(text: str) -> str:
    import unicodedata
    return "".join(
        ch for ch in unicodedata.normalize("NFD", text) if unicodedata.category(ch) != "Mn"
    )


def normalize_state(raw: str) -> str:
    clean = (raw or "").strip()
    if re.fullmatch(r"[A-Za-z]{2}", clean):
        return clean.upper()
    norm = strip_accents(clean).lower()
    return BR_STATES.get(norm, clean[:2].upper())


def parse_ics_datetime(raw_key: str, raw_val: str) -> datetime | None:
    val = raw_val.strip()
    # All-day date: YYYYMMDD
    if re.fullmatch(r"\d{8}", val):
        dt = datetime.strptime(val, "%Y%m%d").replace(tzinfo=TZ_BRT)
        return dt.astimezone(timezone.utc)
    # UTC timestamp: YYYYMMDDTHHMMSSZ
    if re.fullmatch(r"\d{8}T\d{6}Z", val):
        return datetime.strptime(val, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    # Local/TZID timestamp: YYYYMMDDTHHMMSS
    if re.fullmatch(r"\d{8}T\d{6}", val):
        tz = TZ_BRT
        m = re.search(r"TZID=([^;:]+)", raw_key)
        if m:
            try:
                tz = ZoneInfo(m.group(1))
            except Exception:
                tz = TZ_BRT
        return datetime.strptime(val, "%Y%m%dT%H%M%S").replace(tzinfo=tz).astimezone(timezone.utc)
    return None


def unescape_ics(value: str) -> str:
    return (
        value.replace("\\n", " ")
        .replace("\\N", " ")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
        .strip()
    )


def parse_ics_events(ics_text: str) -> list[dict]:
    # RFC 5545 line unfolding
    unfolded = re.sub(r"\r?\n[ \t]", "", ics_text)
    events: list[dict] = []
    in_event = False
    current: dict = {}

    for line in unfolded.splitlines():
        if line == "BEGIN:VEVENT":
            in_event = True
            current = {}
            continue
        if line == "END:VEVENT":
            in_event = False
            if current.get("dtstart") and current.get("summary"):
                events.append(current)
            continue
        if not in_event or ":" not in line:
            continue

        key, val = line.split(":", 1)
        base_key = key.split(";", 1)[0].upper()
        if base_key == "SUMMARY":
            current["summary"] = unescape_ics(val)
        elif base_key == "LOCATION":
            current["location"] = unescape_ics(val)
        elif base_key == "DTSTART":
            current["dtstart"] = parse_ics_datetime(key, val)
        elif base_key == "DTEND":
            current["dtend"] = parse_ics_datetime(key, val)

    return events


def extract_place_query(summary: str, location: str) -> tuple[str, str]:
    """Retorna (query_para_geocoding, cidade_sugerida)."""
    if location:
        return location, location.split(",")[0].split("-")[0].strip()
    cleaned = re.sub(r"\[campo\]", "", summary, flags=re.IGNORECASE).strip(" -:|–—")
    return cleaned, cleaned.split(",")[0].split("-")[0].strip()


def geocode_brazil(query: str) -> tuple[str, str, list[float]] | None:
    if not query:
        return None
    params = urllib.parse.urlencode({
        "q": f"{query}, Brasil",
        "format": "json",
        "addressdetails": 1,
        "limit": 1,
        "countrycodes": "br",
        "accept-language": "pt-BR",
    })
    url = f"https://nominatim.openstreetmap.org/search?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "lucasaosf-portfolio-location-sync/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        items = json.loads(resp.read().decode("utf-8"))
    if not items:
        return None
    top = items[0]
    addr = top.get("address", {})
    city = (
        addr.get("city")
        or addr.get("town")
        or addr.get("municipality")
        or addr.get("village")
        or query.split(",")[0].split("-")[0].strip()
    )
    state_raw = addr.get("ISO3166-2-lvl4", "").replace("BR-", "") or addr.get("state", "")
    state = normalize_state(state_raw)
    lat = round(float(top["lat"]), 4)
    lon = round(float(top["lon"]), 4)
    return city, state, [lat, lon]


def load_current() -> dict:
    if not LOCATION_FILE.exists():
        return dict(BASE_LOCATION)
    return json.loads(LOCATION_FILE.read_text(encoding="utf-8"))


def save_current(data: dict) -> None:
    LOCATION_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    now_utc = datetime.now(timezone.utc)
    current = load_current()
    changed = False

    # 1. Ativa agendamento pendente se o horario ja chegou
    scheduled = current.get("scheduled")
    if isinstance(scheduled, dict) and scheduled.get("activateAt"):
        try:
            activate_dt = datetime.fromisoformat(scheduled["activateAt"]).astimezone(timezone.utc)
            if now_utc >= activate_dt:
                current = {
                    "active": True,
                    "city": scheduled["city"],
                    "state": scheduled.get("state", ""),
                    "label": scheduled.get("label") or f"{scheduled['city']} – {scheduled.get('state', '')}".strip(" –"),
                    "status": scheduled.get("status", "Em Operação em Campo"),
                    "coords": scheduled["coords"],
                    "source": "scheduled-activated",
                    "updatedAt": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
                changed = True
                print(f"[scheduled] Ativado: {current['label']}")
        except Exception as exc:
            print(f"[scheduled] Erro ao processar agendamento: {exc}", file=sys.stderr)

    # 2. Sincronizacao opcional com Google Agenda via secret GOOGLE_CALENDAR_ICS_URL
    ics_url = os.environ.get("GOOGLE_CALENDAR_ICS_URL", "").strip()
    if ics_url:
        try:
            req = urllib.request.Request(ics_url, headers={"User-Agent": "lucasaosf-portfolio-location-sync/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                ics_text = resp.read().decode("utf-8", errors="replace")

            events = parse_ics_events(ics_text)
            active_field_events = []
            for ev in events:
                if "[campo]" not in ev.get("summary", "").lower():
                    continue
                start = ev.get("dtstart")
                end = ev.get("dtend") or (start + timedelta(hours=12) if start else None)
                if start and end and start <= now_utc <= end:
                    active_field_events.append(ev)

            # Respeita atualizacao manual por GPS feita nas ultimas 12h
            manual_recent = False
            if current.get("source") == "manual-gps" and current.get("updatedAt"):
                try:
                    upd = datetime.fromisoformat(current["updatedAt"].replace("Z", "+00:00"))
                    manual_recent = (now_utc - upd) < timedelta(hours=12)
                except Exception:
                    manual_recent = False

            if active_field_events and not manual_recent:
                ev = sorted(active_field_events, key=lambda x: x["dtstart"], reverse=True)[0]
                query, fallback_city = extract_place_query(ev.get("summary", ""), ev.get("location", ""))
                geo = geocode_brazil(query)
                if geo:
                    city, state, coords = geo
                    label = f"{city} – {state}" if state else city
                    if (
                        current.get("city") != city
                        or current.get("state") != state
                        or current.get("source") != "google-calendar"
                    ):
                        current = {
                            "active": True,
                            "city": city,
                            "state": state,
                            "label": label,
                            "status": f"Em Operação em Campo • {ev.get('summary', '').replace('[CAMPO]', '').replace('[campo]', '').strip() or city}",
                            "coords": coords,
                            "source": "google-calendar",
                            "updatedAt": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        }
                        changed = True
                        print(f"[calendar] Atualizado para evento ativo: {label}")
                else:
                    print(f"[calendar] Nao foi possivel geocodificar '{query}' ({fallback_city})")
            elif not active_field_events and current.get("source") == "google-calendar":
                current = {
                    **BASE_LOCATION,
                    "updatedAt": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
                changed = True
                print("[calendar] Evento encerrado; retornando para base Ourinhos – SP")
        except Exception as exc:
            print(f"[calendar] Aviso na sincronizacao ICS: {exc}", file=sys.stderr)

    if changed:
        save_current(current)
    else:
        print("Nenhuma alteracao necessaria em data/current-location.json.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
