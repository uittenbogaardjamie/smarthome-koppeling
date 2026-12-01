"""Opslag in SQLite (standaardbibliotheek). Altijd SQL met parameters. Overgenomen uit de proef (facturen/app/db.py).

Een definitieve factuur is vast: de database zelf weigert wijzigen en verwijderen
(triggers). Alleen de losse velden 'betaald' en de mailstatus mogen nog veranderen.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS instellingen (
    sleutel TEXT PRIMARY KEY,
    waarde  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS klanten (
    id        INTEGER PRIMARY KEY,
    naam      TEXT NOT NULL,
    adres     TEXT NOT NULL DEFAULT '',
    postcode  TEXT NOT NULL DEFAULT '',
    plaats    TEXT NOT NULL DEFAULT '',
    email     TEXT NOT NULL DEFAULT '',
    verborgen INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS startnummers (
    jaar   INTEGER PRIMARY KEY,
    volgnr INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS facturen (
    id          INTEGER PRIMARY KEY,
    jaar        INTEGER NOT NULL,
    volgnr      INTEGER NOT NULL,
    nummer      TEXT NOT NULL UNIQUE,
    datum       TEXT NOT NULL,
    vervaldatum TEXT NOT NULL,
    klant_id    INTEGER NOT NULL REFERENCES klanten(id),
    gegevens    TEXT NOT NULL,
    totaal      INTEGER NOT NULL,
    credit_van  INTEGER REFERENCES facturen(id),
    aanvraag    TEXT UNIQUE,
    gemaakt     TEXT NOT NULL,
    gemaild     INTEGER NOT NULL DEFAULT 0,
    gemaild_aan TEXT NOT NULL DEFAULT '',
    gemaild_op  TEXT,
    mail_fout   TEXT NOT NULL DEFAULT '',
    betaald     INTEGER NOT NULL DEFAULT 0,
    UNIQUE (jaar, volgnr)
);
CREATE TRIGGER IF NOT EXISTS factuur_is_vast
BEFORE UPDATE OF jaar, volgnr, nummer, datum, vervaldatum, klant_id, gegevens, totaal,
                 credit_van, aanvraag, gemaakt ON facturen
BEGIN
    SELECT RAISE(ABORT, 'definitieve factuur');
END;
CREATE TRIGGER IF NOT EXISTS factuur_blijft
BEFORE DELETE ON facturen
BEGIN
    SELECT RAISE(ABORT, 'definitieve factuur');
END;
"""

MAX_VOLGNR = 9999


class OpslagFout(Exception):
    def __init__(self, zin: str, status: int = 409):
        super().__init__(zin)
        self.zin = zin
        self.status = status


class Opslag:
    def __init__(self, datamap: Path):
        self.datamap = Path(datamap)
        self.datamap.mkdir(parents=True, exist_ok=True)
        self.pad = self.datamap / "facturen.db"
        with self._verbind() as con:
            con.executescript(SCHEMA)

    def _verbind(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.pad, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA busy_timeout = 30000")
        return con

    @contextmanager
    def _lees(self):
        con = self._verbind()
        try:
            yield con
        finally:
            con.close()

    @contextmanager
    def _schrijf(self):
        """Eén transactie; BEGIN IMMEDIATE zodat schrijvers netjes op elkaar wachten."""
        con = self._verbind()
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
                con.execute("COMMIT")
            except BaseException:
                con.execute("ROLLBACK")
                raise
        finally:
            con.close()

    # ---------- instellingen ----------
    def instellingen(self) -> dict:
        with self._lees() as con:
            rijen = con.execute("SELECT sleutel, waarde FROM instellingen").fetchall()
        return {r["sleutel"]: json.loads(r["waarde"]) for r in rijen}

    def bewaar_instellingen(self, waarden: dict) -> None:
        with self._schrijf() as con:
            for k, v in waarden.items():
                con.execute(
                    "INSERT INTO instellingen (sleutel, waarde) VALUES (?, ?) "
                    "ON CONFLICT(sleutel) DO UPDATE SET waarde = excluded.waarde",
                    (k, json.dumps(v)))

    # ---------- startnummer ----------
    def volgend_nummer(self, jaar: int) -> dict:
        with self._lees() as con:
            r = con.execute("SELECT MAX(volgnr) AS m, COUNT(*) AS n FROM facturen WHERE jaar = ?",
                            (jaar,)).fetchone()
            if r["n"]:
                return {"jaar": jaar, "volgnr": r["m"] + 1, "aan_te_passen": False}
            s = con.execute("SELECT volgnr FROM startnummers WHERE jaar = ?", (jaar,)).fetchone()
        return {"jaar": jaar, "volgnr": s["volgnr"] if s else 1, "aan_te_passen": True}

    def zet_startnummer(self, jaar: int, volgnr: int) -> None:
        if not 1 <= volgnr <= MAX_VOLGNR:
            raise OpslagFout(f"Het nummer moet tussen 1 en {MAX_VOLGNR} liggen.", 422)
        with self._schrijf() as con:
            n = con.execute("SELECT COUNT(*) FROM facturen WHERE jaar = ?", (jaar,)).fetchone()[0]
            if n:
                raise OpslagFout(f"Er zijn in {jaar} al facturen gemaakt. "
                                 "Het nummer loopt nu vanzelf door.")
            con.execute(
                "INSERT INTO startnummers (jaar, volgnr) VALUES (?, ?) "
                "ON CONFLICT(jaar) DO UPDATE SET volgnr = excluded.volgnr", (jaar, volgnr))

    # ---------- klanten ----------
    def klanten(self, ook_verborgen: bool = True) -> list[dict]:
        sql = ("SELECT k.*, (SELECT COUNT(*) FROM facturen f WHERE f.klant_id = k.id) AS facturen "
               "FROM klanten k")
        if not ook_verborgen:
            sql += " WHERE k.verborgen = 0"
        sql += " ORDER BY k.naam COLLATE NOCASE"
        with self._lees() as con:
            return [dict(r) for r in con.execute(sql).fetchall()]

    def klant(self, klant_id: int) -> dict | None:
        with self._lees() as con:
            r = con.execute(
                "SELECT k.*, (SELECT COUNT(*) FROM facturen f WHERE f.klant_id = k.id) AS facturen "
                "FROM klanten k WHERE k.id = ?", (klant_id,)).fetchone()
        return dict(r) if r else None

    def aantal_klanten(self) -> int:
        with self._lees() as con:
            return con.execute("SELECT COUNT(*) FROM klanten").fetchone()[0]

    def nieuwe_klant(self, k: dict) -> int:
        with self._schrijf() as con:
            cur = con.execute(
                "INSERT INTO klanten (naam, adres, postcode, plaats, email, verborgen) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (k["naam"], k["adres"], k["postcode"], k["plaats"], k["email"],
                 1 if k.get("verborgen") else 0))
            return cur.lastrowid

    def wijzig_klant(self, klant_id: int, k: dict) -> None:
        with self._schrijf() as con:
            cur = con.execute(
                "UPDATE klanten SET naam = ?, adres = ?, postcode = ?, plaats = ?, email = ?, "
                "verborgen = ? WHERE id = ?",
                (k["naam"], k["adres"], k["postcode"], k["plaats"], k["email"],
                 1 if k.get("verborgen") else 0, klant_id))
            if cur.rowcount == 0:
                raise OpslagFout("Deze klant bestaat niet (meer).", 404)

    def verwijder_klant(self, klant_id: int) -> None:
        with self._schrijf() as con:
            n = con.execute("SELECT COUNT(*) FROM facturen WHERE klant_id = ?",
                            (klant_id,)).fetchone()[0]
            if n:
                raise OpslagFout("Deze klant heeft facturen en kan daarom niet weg. "
                                 "Je kunt hem wel verbergen.")
            cur = con.execute("DELETE FROM klanten WHERE id = ?", (klant_id,))
            if cur.rowcount == 0:
                raise OpslagFout("Deze klant bestaat niet (meer).", 404)

    # ---------- facturen ----------
    def maak_factuur(self, jaar: int, datum: str, vervaldatum: str, klant_id: int,
                     gegevens: dict, totaal: int, credit_van: int | None = None,
                     aanvraag: str | None = None) -> int:
        """Kent het nummer toe en bewaart de factuur in één transactie.

        Doorlopend per jaar, zonder gaten, nooit dubbel. Komt dezelfde 'aanvraag'
        (bijv. twee keer op de knop gedrukt) nog eens binnen, dan krijg je de
        al gemaakte factuur terug in plaats van een tweede.
        """
        gemaakt = datetime.now().isoformat(timespec="seconds")
        with self._schrijf() as con:
            if aanvraag:
                r = con.execute("SELECT id FROM facturen WHERE aanvraag = ?", (aanvraag,)).fetchone()
                if r:
                    return r["id"]
            if credit_van is not None:
                r = con.execute("SELECT id FROM facturen WHERE credit_van = ?",
                                (credit_van,)).fetchone()
                if r:
                    raise OpslagFout("Voor deze factuur is al een creditfactuur gemaakt.")
            m = con.execute("SELECT MAX(volgnr) FROM facturen WHERE jaar = ?", (jaar,)).fetchone()[0]
            if m is None:
                s = con.execute("SELECT volgnr FROM startnummers WHERE jaar = ?", (jaar,)).fetchone()
                volgnr = s["volgnr"] if s else 1
            else:
                volgnr = m + 1
            if volgnr > MAX_VOLGNR:
                raise OpslagFout(f"Het hoogste factuurnummer voor {jaar} is bereikt.")
            nummer = f"{jaar}-{volgnr:04d}"
            gegevens = dict(gegevens, nummer=nummer, gemaakt=gemaakt)
            cur = con.execute(
                "INSERT INTO facturen (jaar, volgnr, nummer, datum, vervaldatum, klant_id, gegevens, "
                "totaal, credit_van, aanvraag, gemaakt) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (jaar, volgnr, nummer, datum, vervaldatum, klant_id,
                 json.dumps(gegevens, ensure_ascii=False), totaal, credit_van, aanvraag, gemaakt))
            return cur.lastrowid

    @staticmethod
    def _factuur_uit_rij(r) -> dict:
        f = dict(r)
        f["gegevens"] = json.loads(f["gegevens"])
        f["gemaild"] = bool(f["gemaild"])
        f["betaald"] = bool(f["betaald"])
        return f

    _FACTUUR_SQL = ("SELECT f.*, (SELECT c.nummer FROM facturen c WHERE c.credit_van = f.id) "
                    "AS credit_nummer FROM facturen f")

    def factuur(self, factuur_id: int) -> dict | None:
        with self._lees() as con:
            r = con.execute(self._FACTUUR_SQL + " WHERE f.id = ?", (factuur_id,)).fetchone()
        return self._factuur_uit_rij(r) if r else None

    def facturen(self) -> list[dict]:
        with self._lees() as con:
            rijen = con.execute(self._FACTUUR_SQL + " ORDER BY f.jaar DESC, f.volgnr DESC").fetchall()
        return [self._factuur_uit_rij(r) for r in rijen]

    def zet_betaald(self, factuur_id: int, betaald: bool) -> None:
        with self._schrijf() as con:
            cur = con.execute("UPDATE facturen SET betaald = ? WHERE id = ?",
                              (1 if betaald else 0, factuur_id))
            if cur.rowcount == 0:
                raise OpslagFout("Deze factuur bestaat niet.", 404)

    def zet_mailstatus(self, factuur_id: int, gelukt: bool, aan: str, fout: str) -> None:
        with self._schrijf() as con:
            if gelukt:
                con.execute("UPDATE facturen SET gemaild = 1, gemaild_aan = ?, gemaild_op = ?, "
                            "mail_fout = '' WHERE id = ?",
                            (aan, datetime.now().isoformat(timespec="seconds"), factuur_id))
            else:
                con.execute("UPDATE facturen SET mail_fout = ? WHERE id = ?", (fout, factuur_id))
