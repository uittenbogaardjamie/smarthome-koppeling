"""Bestanden van de add-on in /data (alleen voor de add-on; gaat mee in een HA-backup).

koppeling.json      huis + sleutel (geheim: nooit loggen) + hash van de gebruikte koppelcode
verzoeken.json      laatste 500 schrijfverzoeken met hun antwoord (een herhaald id wordt niet opnieuw uitgevoerd)
uitkomsten.json     antwoorden die niet aankwamen omdat de verbinding wegviel (worden na herverbinden gestuurd)
gemaakt.json        wat de add-on zelf nieuw maakte (alleen dat mag hij weer weghalen)
voorstellen/<id>    backup, wat geschreven is (hash) en status per voorstel
journaal.jsonl      elke schrijfactie met de oude stand
thuis.json          de tegels van het Thuis-scherm die het kastje aanvaardde (en welke niet, met de reden)
scherm.json         het hoogste nummer van de schermcode dat het kastje ooit aannam (scherm.py; alleen omhoog)
facturen_slot.json  of de module Facturen open is: de laatste stand die het portaal gaf (begin: dicht)
facturen/           de gegevens van Facturen zelf (database en pdf's per jaar; facturen/api.py). Gaan nooit naar het portaal.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

_slot = threading.RLock()


def hash_van(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


class Opslag:
    def __init__(self, map_: Path):
        self.map = map_
        (self.map / "voorstellen").mkdir(parents=True, exist_ok=True)

    # ---------------- algemeen
    def _lees(self, naam: str, standaard):
        p = self.map / naam
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return standaard

    def _schrijf(self, naam: str, data) -> None:
        p = self.map / naam
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)

    # ---------------- koppeling
    def koppeling(self) -> dict | None:
        k = self._lees("koppeling.json", None)
        return k if isinstance(k, dict) and k.get("huis") and k.get("sleutel") else None

    def bewaar_koppeling(self, huis: str, sleutel: str, code: str) -> None:
        with _slot:
            self._schrijf("koppeling.json", {"huis": huis, "sleutel": sleutel, "code_hash": hash_van(code),
                                             "gekoppeld_op": time.time()})

    def code_gebruikt(self, code: str) -> bool:
        k = self._lees("koppeling.json", {}) or {}
        return bool(code) and k.get("code_hash") == hash_van(code)

    def code_mislukt(self, code: str, zet: bool = False) -> bool:
        with _slot:
            m = self._lees("mislukte_codes.json", [])
            if zet:
                m = (m + [hash_van(code)])[-20:]
                self._schrijf("mislukte_codes.json", m)
            return hash_van(code) in m

    # ---------------- verzoeken (idempotent)
    def eerder_antwoord(self, vid: str) -> dict | None:
        return self._lees("verzoeken.json", {}).get(vid)

    def bewaar_antwoord(self, vid: str, antwoord: dict) -> None:
        with _slot:
            v = self._lees("verzoeken.json", {})
            v[vid] = antwoord
            if len(v) > 500:
                v = dict(list(v.items())[-500:])
            self._schrijf("verzoeken.json", v)

    # ---------------- uitkomsten die nog naar het portaal moeten
    def open_uitkomsten(self) -> list[dict]:
        return self._lees("uitkomsten.json", [])

    def voeg_uitkomst_toe(self, bericht: dict) -> None:
        with _slot:
            u = [x for x in self._lees("uitkomsten.json", []) if x.get("id") != bericht.get("id")]
            self._schrijf("uitkomsten.json", (u + [bericht])[-200:])

    def wis_uitkomst(self, vid: str) -> None:
        with _slot:
            self._schrijf("uitkomsten.json", [x for x in self._lees("uitkomsten.json", []) if x.get("id") != vid])

    # ---------------- gemaakt door de add-on
    def gemaakt(self) -> set[tuple[str, str]]:
        return {tuple(x) for x in self._lees("gemaakt.json", [])}

    def zet_gemaakt(self, soort: str, doel: str, aan: bool) -> None:
        with _slot:
            g = self.gemaakt()
            (g.add if aan else g.discard)((soort, doel))
            self._schrijf("gemaakt.json", sorted(list(x) for x in g))

    # ---------------- voorstellen
    @staticmethod
    def _veilig(vid: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", vid):
            raise ValueError("ongeldig voorstel-id")
        return vid

    def voorstel(self, vid: str) -> dict | None:
        return self._lees(f"voorstellen/{self._veilig(vid)}.json", None)

    def bewaar_voorstel(self, vid: str, data: dict) -> None:
        with _slot:
            data["bijgewerkt"] = time.time()
            self._schrijf(f"voorstellen/{self._veilig(vid)}.json", data)

    def voorstellen(self) -> list[dict]:
        uit = []
        for p in sorted((self.map / "voorstellen").glob("*.json")):
            try:
                uit.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return uit

    # ---------------- Thuis-scherm (ontwerp §16): de tegels die het kastje zelf keurde
    def thuis(self) -> dict | None:
        t = self._lees("thuis.json", None)
        return t if isinstance(t, dict) and isinstance(t.get("aanvaard"), list) else None

    def bewaar_thuis(self, data: dict | None) -> None:
        """Een nieuwe lijst vervangt de oude helemaal; None wist hem."""
        with _slot:
            if data is None:
                (self.map / "thuis.json").unlink(missing_ok=True)
            else:
                self._schrijf("thuis.json", data)

    # ---------------- schermcode van het portaal (scherm.py)
    def scherm_hoogste(self) -> int:
        s = self._lees("scherm.json", {})
        n = s.get("hoogste") if isinstance(s, dict) else None
        return n if type(n) is int and n > 0 else 0

    def bewaar_scherm_hoogste(self, nummer: int) -> None:
        with _slot:
            self._schrijf("scherm.json", {"hoogste": nummer})

    # ---------------- Facturen (0.4.23): slot, alleen het portaal zet het (welkom of het antwoord op GET /)
    def facturen_open(self) -> bool:
        s = self._lees("facturen_slot.json", {})
        return isinstance(s, dict) and s.get("open") is True

    def bewaar_facturen_open(self, open_: bool) -> None:
        with _slot:
            self._schrijf("facturen_slot.json", {"open": open_ is True, "tijd": time.time()})

    # ---------------- Administratie op het web (14-12): het scherm toont de web-Administratie (het portaal zegt het)
    def administratie_extern(self) -> bool:
        s = self._lees("administratie_extern.json", {})
        return isinstance(s, dict) and s.get("extern") is True

    def bewaar_administratie_extern(self, extern: bool) -> None:
        with _slot:
            self._schrijf("administratie_extern.json", {"extern": extern is True, "tijd": time.time()})

    # ---------------- journaal
    def journaal(self, soort: str, doel: str, oud, nieuw, ok: bool, wie: str = "portaal") -> None:
        regel = {"tijd": time.time(), "wie": wie, "soort": soort, "doel": doel, "oud": oud, "nieuw": nieuw, "ok": ok}
        with _slot, open(self.map / "journaal.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(regel, ensure_ascii=False) + "\n")
