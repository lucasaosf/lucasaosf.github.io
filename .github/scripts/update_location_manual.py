#!/usr/bin/env python3
"""
Atualiza data/current-location.json via GitHub Actions (workflow_dispatch).
Aceita:
- RETURN_TO_BASE=true (volta para Ourinhos - SP)
- COORDS="lat, lon" (identifica cidade/UF automaticamente via Nominatim se CITY estiver vazio)
- CITY + STATE (geocodifica coordenadas automaticamente no Brasil)
"""

from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

LOCATION_FILE = Path(__file__).resolve().parents[2] / "data" / "current-location.json"

BR_STATES = {
    "acre": "AC", "alagoas": "AL", "amapa": "AP", "amazonas": "AM", "bahia": "BA",
    "ceara": "CE", "distrito federal": "DF", "espirito santo": "ES", "goias": "GO",
    "maranhao": "MA", "mato grosso": "MT", "mato grosso do sul": "MS", "minas gerais": "MG",
    "para": "PA", "paraiba": "PB", "parana": "PR", "pernambuco": "PE", "piaui": "PI",
    "rio de janeiro": "RJ", "rio grande do norte": "RN", "rio grande do sul": "RS",
    "rondonia": "RO", "roraima": "RR", "santa catarina": "SC", "sao paulo": "SP",
    "sergipe": "SE", "tocantins": "TO",
}

HEADERS = {"User-Agent": "lucasaosf-portfolio-location-updater/1.0"}


def strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFD", text) if unicodedata.category(ch) != "Mn"
    )


def normalize_state(raw: str) -> str:
    clean = (raw or "").strip()
    if re.fullmatch(r"[A-Za-z]{2}", clean):
        return clean.upper()
    if re.fullmatch(r"BR-[A-Za-z]{2}", clean, flags=re.IGNORECASE):
        return clean[3:].upper()
    norm = strip_accents(clean).lower()
    return BR_STATES.get(norm, clean[:2].upper())


def geocode_city(city: str, state: str) -> tuple[str, str, list[float]]:
    query = f"{city}, {state}, Brasil" if state else f"{city}, Brasil"
    params = urllib.parse.urlencode({
        "q": query,
        "format": "json",
        "addressdetails": 1,
        "limit": 1,
        "countrycodes": "br",
        "accept-language": "pt-BR",
    })
    url = f"https://nominatim.openstreetmap.org/search?{params}"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as resp:
        items = json.loads(resp.read().decode("utf-8"))
    if not items:
        raise ValueError(f"Nao foi possivel localizar '{query}'.")
    top = items[0]
    addr = top.get("address", {})
    resolved_city = (
        city.strip()
        or addr.get("city")
        or addr.get("town")
        or addr.get("municipality")
        or "Em Campo"
    )
    resolved_state = normalize_state(
        state or addr.get("ISO3166-2-lvl4", "") or addr.get("state", "")
    )
    return resolved_city, resolved_state, [round(float(top["lat"]), 4), round(float(top["lon"]), 4)]


def reverse_geocode(lat: float, lon: float) -> tuple[str, str]:
    params = urllib.parse.urlencode({
        "lat": lat,
        "lon": lon,
        "format": "json",
        "addressdetails": 1,
        "accept-language": "pt-BR",
    })
    url = f"https://nominatim.openstreetmap.org/reverse?{params}"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    addr = data.get("address", {})
    city = (
        addr.get("city")
        or addr.get("town")
        or addr.get("municipality")
        or addr.get("village")
        or "Em Campo"
    )
    state = normalize_state(addr.get("ISO3166-2-lvl4", "") or addr.get("state", ""))
    return city, state


def parse_coords(raw: str) -> list[float] | None:
    clean = (raw or "").strip()
    if not clean:
        return None
    parts = [p.strip() for p in re.split(r"[,;\s]+", clean) if p.strip()]
    if len(parts) < 2:
        raise ValueError(f"Coordenadas invalidas: '{raw}'. Use formato '-23.4332, -45.0834'.")
    return [round(float(parts[0]), 4), round(float(parts[1]), 4)]


def main() -> int:
    return_to_base = os.environ.get("INPUT_RETURN_TO_BASE", "false").lower() == "true"
    city = os.environ.get("INPUT_CITY", "").strip()
    state = os.environ.get("INPUT_STATE", "").strip()
    coords_raw = os.environ.get("INPUT_COORDS", "").strip()
    status = os.environ.get("INPUT_STATUS", "").strip() or "Em Operação em Campo"
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    if return_to_base:
        payload = {
            "active": True,
            "city": "Ourinhos",
            "state": "SP",
            "label": "Ourinhos – SP",
            "status": "Base Operacional / Em Operação",
            "coords": [-22.9794, -49.8706],
            "source": "manual-gps",
            "updatedAt": now_iso,
        }
    else:
        coords = parse_coords(coords_raw)
        if coords:
            if not city or not state:
                rev_city, rev_state = reverse_geocode(coords[0], coords[1])
                city = city or rev_city
                state = normalize_state(state) if state else rev_state
            else:
                state = normalize_state(state)
        elif city:
            city, state, coords = geocode_city(city, state)
        else:
            print("Erro: informe a cidade, coordenadas GPS ou marque 'Voltar para base'.", file=sys.stderr)
            return 1

        label = f"{city} – {state}" if state else city
        payload = {
            "active": True,
            "city": city,
            "state": state,
            "label": label,
            "status": status,
            "coords": coords,
            "source": "manual-gps",
            "updatedAt": now_iso,
        }

    LOCATION_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Localizacao atualizada para: {payload['label']} ({payload['coords'][0]}, {payload['coords'][1]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
