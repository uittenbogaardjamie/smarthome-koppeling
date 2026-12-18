"""Opslag in SQLite (standaardbibliotheek). Altijd SQL met parameters. Overgenomen uit de proef (facturen/app/db.py).

Een definitieve factuur is vast: de database zelf weigert wijzigen en verwijderen
(triggers). Alleen de losse velden 'betaald' en de mailstatus mogen nog veranderen.
"""
from __future__ import annotations

import json
import re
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
-- Werkdagboek (0.4.24): soorten werk met een vaste prijs, en per dag wat er gedaan is. Een dagregel neemt naam, prijs
-- en tarief over op het moment van invullen (een latere prijswijziging verandert oude regels niet). factuur_id is
-- gevuld zodra de regel op een factuur staat; bij een creditfactuur komt hij weer vrij.
CREATE TABLE IF NOT EXISTS werksoorten (
    id        INTEGER PRIMARY KEY,
    naam      TEXT NOT NULL,
    prijs     INTEGER NOT NULL,
    tarief    INTEGER,
    verborgen INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS dagboek (
    id           INTEGER PRIMARY KEY,
    datum        TEXT NOT NULL,
    klant_id     INTEGER NOT NULL REFERENCES klanten(id),
    werksoort_id INTEGER REFERENCES werksoorten(id),
    omschrijving TEXT NOT NULL,
    aantal       INTEGER NOT NULL,
    prijs        INTEGER NOT NULL,
    tarief       INTEGER,
    notitie      TEXT NOT NULL DEFAULT '',
    factuur_id   INTEGER REFERENCES facturen(id),
    gemaakt      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS dagboek_open ON dagboek (klant_id, factuur_id, datum);
-- Projecten (0.4.24): per klant, bijvoorbeeld een bouwplaats of adres. Een dagregel kan bij een project horen; de naam
-- komt dan mee op de factuur. 'klaar' haalt een project uit de keuzelijst zonder iets weg te gooien.
CREATE TABLE IF NOT EXISTS projecten (
    id       INTEGER PRIMARY KEY,
    klant_id INTEGER NOT NULL REFERENCES klanten(id),
    naam     TEXT NOT NULL,
    aannemer TEXT NOT NULL DEFAULT '',
    klaar    INTEGER NOT NULL DEFAULT 0,
    gemaakt  TEXT NOT NULL
);
-- Eigen prijzen per project (0.4.42): staat bij het project eigen_prijzen aan, dan geldt hier de prijs per soort werk;
-- een soort werk zonder rij hier houdt de standaardprijs.
CREATE TABLE IF NOT EXISTS project_prijzen (
    project_id   INTEGER NOT NULL REFERENCES projecten(id),
    werksoort_id INTEGER NOT NULL REFERENCES werksoorten(id),
    prijs        INTEGER NOT NULL,
    PRIMARY KEY (project_id, werksoort_id)
);
-- Bank (Administratie 0.4.55): transacties uit een ingelezen bankafschrift. sleutel voorkomt dubbel inlezen.
-- factuur_id: de factuur die met deze bijschrijving betaald is (hooguit één transactie per factuur).
CREATE TABLE IF NOT EXISTS bank (
    id            INTEGER PRIMARY KEY,
    sleutel       TEXT NOT NULL UNIQUE,
    rekening      TEXT NOT NULL DEFAULT '',
    datum         TEXT NOT NULL,
    bedrag        INTEGER NOT NULL,
    naam          TEXT NOT NULL DEFAULT '',
    tegenrekening TEXT NOT NULL DEFAULT '',
    omschrijving  TEXT NOT NULL DEFAULT '',
    factuur_id    INTEGER REFERENCES facturen(id),
    hoe           TEXT NOT NULL DEFAULT '',
    genegeerd     INTEGER NOT NULL DEFAULT 0,
    ingelezen     TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS bank_een_per_factuur ON bank (factuur_id) WHERE factuur_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS bank_datum ON bank (datum);
-- Onthouden hoe je een afschrijving indeelt (0.4.56): per tegenrekening of per naam (sleutel), de soort kosten en het
-- btw-tarief. Een nieuwe afschrijving van dezelfde winkel krijgt dat vanzelf.
-- Offertes (0.4.57): een eigen nummer per jaar (OF-JJJJ-NNNN), ligt vast zodra hij gemaakt is (net als een factuur).
-- Alleen status, factuur_id en de mailstatus veranderen nog. factuur_id: de factuur die ervan gemaakt is.
CREATE TABLE IF NOT EXISTS offertes (
    id          INTEGER PRIMARY KEY,
    jaar        INTEGER NOT NULL,
    volgnr      INTEGER NOT NULL,
    nummer      TEXT NOT NULL UNIQUE,
    datum       TEXT NOT NULL,
    vervaldatum TEXT NOT NULL,
    klant_id    INTEGER NOT NULL REFERENCES klanten(id),
    gegevens    TEXT NOT NULL,
    totaal      INTEGER NOT NULL,
    aanvraag    TEXT UNIQUE,
    gemaakt     TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    factuur_id  INTEGER REFERENCES facturen(id),
    gemaild     INTEGER NOT NULL DEFAULT 0,
    gemaild_aan TEXT NOT NULL DEFAULT '',
    mail_fout   TEXT NOT NULL DEFAULT '',
    token_hash  TEXT NOT NULL DEFAULT '',
    antwoord_op TEXT,
    UNIQUE (jaar, volgnr)
);
CREATE TRIGGER IF NOT EXISTS offerte_is_vast
BEFORE UPDATE OF jaar, volgnr, nummer, datum, vervaldatum, klant_id, gegevens, totaal, aanvraag, gemaakt ON offertes
BEGIN
    SELECT RAISE(ABORT, 'definitieve offerte');
END;
CREATE TABLE IF NOT EXISTS bank_regels (
    sleutel   TEXT PRIMARY KEY,
    categorie TEXT NOT NULL,
    tarief    INTEGER
);
"""
MAX_PROJECTEN = 2000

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
        con = self._verbind()
        try:
            con.executescript(SCHEMA)
            kolommen = {r["name"] for r in con.execute("PRAGMA table_info(dagboek)").fetchall()}
            if "project_id" not in kolommen:  # dagboek van voor de projecten
                con.execute("ALTER TABLE dagboek ADD COLUMN project_id INTEGER REFERENCES projecten(id)")
            if "tot" not in kolommen:  # werk over meer dagen (0.4.40): laatste dag, leeg = één dag
                con.execute("ALTER TABLE dagboek ADD COLUMN tot TEXT")
            kolommen = {r["name"] for r in con.execute("PRAGMA table_info(projecten)").fetchall()}
            if "aannemer" not in kolommen:  # aannemer per project (0.4.37), bijvoorbeeld Dura
                con.execute("ALTER TABLE projecten ADD COLUMN aannemer TEXT NOT NULL DEFAULT ''")
            if "eigen_prijzen" not in kolommen:  # eigen prijzen per project (0.4.42)
                con.execute("ALTER TABLE projecten ADD COLUMN eigen_prijzen INTEGER NOT NULL DEFAULT 0")
            kolommen = {r["name"] for r in con.execute("PRAGMA table_info(werksoorten)").fetchall()}
            if "project_id" not in kolommen:  # soort werk alleen bij één project (0.4.43); leeg = overal
                con.execute("ALTER TABLE werksoorten ADD COLUMN project_id INTEGER REFERENCES projecten(id)")
            if "eenheid" not in kolommen:  # eenheid (0.4.45): stuk, m, m2 of uur
                con.execute("ALTER TABLE werksoorten ADD COLUMN eenheid TEXT NOT NULL DEFAULT 'stuk'")
            if "soort" not in kolommen:  # dienst of product (0.4.50)
                con.execute("ALTER TABLE werksoorten ADD COLUMN soort TEXT NOT NULL DEFAULT 'dienst'")
            kolommen = {r["name"] for r in con.execute("PRAGMA table_info(dagboek)").fetchall()}
            if "eenheid" not in kolommen:  # eenheid van de soort werk bij het opschrijven (0.4.45)
                con.execute("ALTER TABLE dagboek ADD COLUMN eenheid TEXT NOT NULL DEFAULT 'stuk'")
            if "onkosten" not in kolommen:  # onkosten (0.4.51): op een eigen factuur, eventueel met een bon
                con.execute("ALTER TABLE dagboek ADD COLUMN onkosten INTEGER NOT NULL DEFAULT 0")
                con.execute("ALTER TABLE dagboek ADD COLUMN bon TEXT")
            if "volgorde" not in kolommen:  # 15-12: zelf verschuiven binnen een dag (pijltjes); leeg = vanzelf
                con.execute("ALTER TABLE dagboek ADD COLUMN volgorde INTEGER")
            if "bouwnr" not in kolommen:  # bouwnummer als eigen vakje (15-12, betere invoer voor de factuur)
                con.execute("ALTER TABLE dagboek ADD COLUMN bouwnr TEXT NOT NULL DEFAULT ''")
                self._eenheid_uit_namen(con)  # één keer, bij dezelfde update
            if "adres" not in {r["name"] for r in con.execute("PRAGMA table_info(projecten)").fetchall()}:  # 15-12
                con.execute("ALTER TABLE projecten ADD COLUMN adres TEXT NOT NULL DEFAULT ''")
            kolommen = {r["name"] for r in con.execute("PRAGMA table_info(bank)").fetchall()}
            if "categorie" not in kolommen:  # 0.4.56: soort kosten ('' = nog niet ingedeeld) en btw-tarief
                con.execute("ALTER TABLE bank ADD COLUMN categorie TEXT NOT NULL DEFAULT ''")
                con.execute("ALTER TABLE bank ADD COLUMN tarief INTEGER")
            kolommen = {r["name"] for r in con.execute("PRAGMA table_info(facturen)").fetchall()}
            if "herinnerd_op" not in kolommen:  # Administratie: laatste betalingsherinnering (geen deel van de vaste factuur)
                con.execute("ALTER TABLE facturen ADD COLUMN herinnerd_op TEXT")
                con.execute("ALTER TABLE facturen ADD COLUMN herinneringen INTEGER NOT NULL DEFAULT 0")
            kolommen = {r["name"] for r in con.execute("PRAGMA table_info(klanten)").fetchall()}
            if "btw_id" not in kolommen:  # nodig bij btw verlegd (0.4.27)
                con.execute("ALTER TABLE klanten ADD COLUMN btw_id TEXT NOT NULL DEFAULT ''")
            if "particulier" not in kolommen:  # 0.4.54: een klant kan zelf een particulier zijn
                con.execute("ALTER TABLE klanten ADD COLUMN particulier INTEGER NOT NULL DEFAULT 0")
        finally:
            con.close()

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
                "INSERT INTO klanten (naam, adres, postcode, plaats, email, btw_id, verborgen, particulier) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (k["naam"], k["adres"], k["postcode"], k["plaats"], k["email"], k.get("btw_id", ""),
                 1 if k.get("verborgen") else 0, 1 if k.get("particulier") else 0))
            return cur.lastrowid

    def wijzig_klant(self, klant_id: int, k: dict) -> None:
        with self._schrijf() as con:
            cur = con.execute(
                "UPDATE klanten SET naam = ?, adres = ?, postcode = ?, plaats = ?, email = ?, btw_id = ?, "
                "verborgen = ?, particulier = ? WHERE id = ?",
                (k["naam"], k["adres"], k["postcode"], k["plaats"], k["email"], k.get("btw_id", ""),
                 1 if k.get("verborgen") else 0, 1 if k.get("particulier") else 0, klant_id))
            if cur.rowcount == 0:
                raise OpslagFout("Deze klant bestaat niet (meer).", 404)

    def verwijder_klant(self, klant_id: int) -> None:
        with self._schrijf() as con:
            n = con.execute("SELECT COUNT(*) FROM facturen WHERE klant_id = ?",
                            (klant_id,)).fetchone()[0]
            if n:
                raise OpslagFout("Deze klant heeft facturen en kan daarom niet weg. "
                                 "Je kunt hem wel verbergen.")
            n = con.execute("SELECT COUNT(*) FROM offertes WHERE klant_id = ?", (klant_id,)).fetchone()[0]
            if n:
                raise OpslagFout("Deze klant heeft offertes en kan daarom niet weg. Je kunt hem wel verbergen.")
            n = con.execute("SELECT COUNT(*) FROM dagboek WHERE klant_id = ?", (klant_id,)).fetchone()[0]
            if n:
                raise OpslagFout("Deze klant staat in het werkdagboek en kan daarom niet weg. "
                                 "Je kunt hem wel verbergen.")
            self._ruim_projectsoorten(con, "SELECT id FROM projecten WHERE klant_id = ?", (klant_id,))
            con.execute("DELETE FROM project_prijzen WHERE project_id IN (SELECT id FROM projecten WHERE klant_id = ?)",
                        (klant_id,))
            con.execute("DELETE FROM projecten WHERE klant_id = ?", (klant_id,))
            cur = con.execute("DELETE FROM klanten WHERE id = ?", (klant_id,))
            if cur.rowcount == 0:
                raise OpslagFout("Deze klant bestaat niet (meer).", 404)

    # ---------- facturen ----------
    def maak_factuur(self, jaar: int, datum: str, vervaldatum: str, klant_id: int,
                     gegevens: dict, totaal: int, credit_van: int | None = None,
                     aanvraag: str | None = None, dagboek: list[int] | None = None) -> int:
        """Kent het nummer toe en bewaart de factuur in één transactie.

        Doorlopend per jaar, zonder gaten, nooit dubbel. Komt dezelfde 'aanvraag'
        (bijv. twee keer op de knop gedrukt) nog eens binnen, dan krijg je de
        al gemaakte factuur terug in plaats van een tweede.

        dagboek: ids van open dagregels van deze klant; die krijgen in dezelfde transactie deze factuur. Staat er één
        al op een factuur of hoort hij bij een andere klant, dan komt er geen factuur. Bij een creditfactuur komen de
        dagregels van de oude factuur weer vrij.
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
            fid = cur.lastrowid
            if dagboek:
                for did in dagboek:
                    c = con.execute("UPDATE dagboek SET factuur_id = ? WHERE id = ? AND klant_id = ? "
                                    "AND factuur_id IS NULL", (fid, did, klant_id))
                    if c.rowcount != 1:
                        raise OpslagFout("Een van de dagen uit het werkdagboek staat al op een factuur. "
                                         "Ga terug naar het dagboek en probeer het opnieuw.")
            if credit_van is not None:
                con.execute("UPDATE dagboek SET factuur_id = NULL WHERE factuur_id = ?", (credit_van,))
            return fid

    # ---------- werkdagboek ----------
    def werksoorten(self) -> list[dict]:
        with self._lees() as con:
            rijen = con.execute(
                "SELECT w.*, (SELECT COUNT(*) FROM dagboek d WHERE d.werksoort_id = w.id) AS gebruikt "
                "FROM werksoorten w ORDER BY w.verborgen, w.naam COLLATE NOCASE").fetchall()
        return [dict(r) for r in rijen]

    def werksoort(self, wid: int) -> dict | None:
        with self._lees() as con:
            r = con.execute("SELECT * FROM werksoorten WHERE id = ?", (wid,)).fetchone()
        return dict(r) if r else None

    def nieuwe_werksoort(self, w: dict) -> int:
        with self._schrijf() as con:
            if con.execute("SELECT COUNT(*) FROM werksoorten").fetchone()[0] >= 200:
                raise OpslagFout("Er kunnen geen soorten werk meer bij.")
            self._project_bestaat(con, w.get("project_id"))
            return con.execute("INSERT INTO werksoorten (naam, prijs, tarief, verborgen, project_id, eenheid, soort) "
                               "VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (w["naam"], w["prijs"], w["tarief"], 1 if w["verborgen"] else 0,
                                w.get("project_id"), w.get("eenheid") or "stuk", w.get("soort") or "dienst")).lastrowid

    def wijzig_werksoort(self, wid: int, w: dict) -> None:
        with self._schrijf() as con:
            self._project_bestaat(con, w.get("project_id"))
            c = con.execute("UPDATE werksoorten SET naam = ?, prijs = ?, tarief = ?, verborgen = ?, project_id = ?, "
                            "eenheid = ?, soort = ? WHERE id = ?",
                            (w["naam"], w["prijs"], w["tarief"], 1 if w["verborgen"] else 0, w.get("project_id"),
                             w.get("eenheid") or "stuk", w.get("soort") or "dienst", wid))
            if c.rowcount == 0:
                raise OpslagFout("Dit soort werk bestaat niet (meer).", 404)
            if w.get("project_id") is not None:  # alleen bij één project: geen eigen prijzen bij andere projecten
                con.execute("DELETE FROM project_prijzen WHERE werksoort_id = ?", (wid,))

    @staticmethod
    def _project_bestaat(con, pid) -> None:
        if pid is not None and not con.execute("SELECT 1 FROM projecten WHERE id = ?", (pid,)).fetchone():
            raise OpslagFout("Dit project bestaat niet (meer).", 422)

    @staticmethod
    def _ruim_projectsoorten(con, waar: str, args: tuple) -> None:
        """Project weg: zijn eigen soorten werk ook. Staat er een in het dagboek, dan blijft hij, verborgen en los."""
        ids = [r[0] for r in con.execute(f"SELECT id FROM werksoorten WHERE project_id IN ({waar})", args)]
        for wid in ids:
            if con.execute("SELECT 1 FROM dagboek WHERE werksoort_id = ?", (wid,)).fetchone():
                con.execute("UPDATE werksoorten SET verborgen = 1, project_id = NULL WHERE id = ?", (wid,))
            else:
                con.execute("DELETE FROM project_prijzen WHERE werksoort_id = ?", (wid,))
                con.execute("DELETE FROM werksoorten WHERE id = ?", (wid,))

    def verwijder_werksoort(self, wid: int) -> None:
        with self._schrijf() as con:
            if con.execute("SELECT COUNT(*) FROM dagboek WHERE werksoort_id = ?", (wid,)).fetchone()[0]:
                raise OpslagFout("Dit soort werk staat al in het dagboek en kan daarom niet weg. "
                                 "Je kunt het wel verbergen.")
            con.execute("DELETE FROM project_prijzen WHERE werksoort_id = ?", (wid,))
            if con.execute("DELETE FROM werksoorten WHERE id = ?", (wid,)).rowcount == 0:
                raise OpslagFout("Dit soort werk bestaat niet (meer).", 404)

    _DAG_SQL = ("SELECT d.*, k.naam AS klant_naam, f.nummer AS factuur_nummer, p.naam AS project_naam, p.aannemer AS project_aannemer, p.adres AS project_adres "
                "FROM dagboek d JOIN klanten k ON k.id = d.klant_id LEFT JOIN facturen f ON f.id = d.factuur_id "
                "LEFT JOIN projecten p ON p.id = d.project_id")

    @staticmethod
    def _eenheid_uit_namen(con) -> None:
        """15-12 (Jamie): 'Keuken monteren per m1' wordt 'Keuken monteren' met eenheid m. Alleen als de eenheid nog
        stuk is of al klopt, en als er nog geen soort werk met die kale naam is. Prijzen en dagboek blijven gelijk."""
        from .api import PER_EENHEID, PER_IN_NAAM  # noqa: PLC0415 (api importeert db)
        rijen = con.execute("SELECT id, naam, eenheid FROM werksoorten").fetchall()
        namen = {r["naam"].strip().lower() for r in rijen}
        for r in rijen:
            m = PER_IN_NAAM.search(r["naam"])
            if not m:
                continue
            eenheid = PER_EENHEID[m.group(1).lower()]
            kaal = r["naam"][:m.start()].strip(" -–,")
            if not kaal or (r["eenheid"] or "stuk") not in ("stuk", eenheid) or kaal.lower() in namen:
                continue
            con.execute("UPDATE werksoorten SET naam = ?, eenheid = ? WHERE id = ?", (kaal, eenheid, r["id"]))
            namen.add(kaal.lower())

    _DAG_PLEK = ("CASE WHEN d.werksoort_id IS NOT NULL THEN 0 WHEN lower(d.omschrijving) LIKE 'korting%' OR lower(d.omschrijving) LIKE 'afkoop%' THEN 3 "
                 "WHEN lower(d.omschrijving) LIKE 'meerwerk%' THEN 2 ELSE 1 END")

    def zet_dagvolgorde(self, ids: list[int]) -> None:
        """Pijltjes (15-12): de open regels van één dag, klant en project in deze volgorde."""
        with self._schrijf() as con:
            rijen = [con.execute("SELECT id, datum, klant_id, project_id, factuur_id FROM dagboek WHERE id = ?",
                                 (i,)).fetchone() for i in ids]
            if any(r is None for r in rijen):
                raise OpslagFout("Een van deze regels bestaat niet (meer). Ververs het dagboek.", 404)
            if any(r["factuur_id"] is not None for r in rijen):
                raise OpslagFout("Een van deze regels staat al op een factuur. Ververs het dagboek.")
            if len({(r["datum"], r["klant_id"], r["project_id"]) for r in rijen}) != 1:
                raise OpslagFout("Je kunt alleen regels van dezelfde dag en hetzelfde project verschuiven.")
            for plek, i in enumerate(ids):
                con.execute("UPDATE dagboek SET volgorde = ? WHERE id = ?", (plek, i))

    def dagregels(self, open_: bool, klant_id: int | None = None, max_: int = 500,
                  project_id: int | None = None) -> list[dict]:
        """open_=True: alles wat nog niet op een factuur staat (oudste eerst). False: de laatst gefactureerde.
        project_id: alleen de regels van dat project."""
        sql = self._DAG_SQL + (" WHERE d.factuur_id IS NULL" if open_ else " WHERE d.factuur_id IS NOT NULL")
        args: list = []
        if klant_id is not None:
            sql += " AND d.klant_id = ?"
            args.append(klant_id)
        if project_id is not None:
            sql += " AND d.project_id = ?"
            args.append(project_id)
        # binnen een dag: eerst wat je zelf met de pijltjes zette, anders het aangetikte werk, dan iets anders, meerwerk
        # en korting (Jamie 15-12); zo staat het ook op de factuur
        sql += (" ORDER BY d.datum, d.volgorde IS NULL, d.volgorde, " + self._DAG_PLEK + ", d.id") if open_ \
            else " ORDER BY d.datum DESC, d.id DESC"
        sql += " LIMIT ?"
        args.append(max_)
        with self._lees() as con:
            return [dict(r) for r in con.execute(sql, args).fetchall()]

    def nieuwe_dagregel(self, r: dict) -> int:
        return self.nieuwe_dagregels([r])[0]

    def nieuwe_dagregels(self, rijen: list[dict]) -> list[int]:
        """Eén of meer dagregels in één keer (0.4.42: meer handelingen op een dag, per btw-tarief een regel)."""
        with self._schrijf() as con:
            if con.execute("SELECT COUNT(*) FROM dagboek WHERE factuur_id IS NULL").fetchone()[0] + len(rijen) > 1000:
                raise OpslagFout("Er staan te veel dagen open. Maak eerst een factuur.")
            nu = datetime.now().isoformat(timespec="seconds")
            return [con.execute(
                "INSERT INTO dagboek (datum, klant_id, werksoort_id, omschrijving, aantal, prijs, tarief, notitie, "
                "project_id, tot, eenheid, onkosten, bon, bouwnr, gemaakt) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (r["datum"], r["klant_id"], r["werksoort_id"], r["omschrijving"], r["aantal"], r["prijs"],
                 r["tarief"], r["notitie"], r.get("project_id"), r.get("tot"), r.get("eenheid") or "stuk",
                 1 if r.get("onkosten") else 0, r.get("bon"), r.get("bouwnr") or "", nu)).lastrowid for r in rijen]

    def bon_in_gebruik(self, naam: str) -> bool:
        with self._lees() as con:
            return con.execute("SELECT 1 FROM dagboek WHERE bon = ? LIMIT 1", (naam,)).fetchone() is not None

    def verwijder_dagregel(self, did: int) -> None:
        with self._schrijf() as con:
            r = con.execute("SELECT factuur_id FROM dagboek WHERE id = ?", (did,)).fetchone()
            if not r:
                raise OpslagFout("Deze regel bestaat niet (meer).", 404)
            if r["factuur_id"] is not None:
                raise OpslagFout("Deze dag staat al op een factuur en kan niet meer weg. "
                                 "Klopt er iets niet? Maak dan een creditfactuur.")
            con.execute("DELETE FROM dagboek WHERE id = ?", (did,))

    # ---------- projecten ----------
    _PROJECT_SQL = ("SELECT p.*, k.naam AS klant_naam, "
                    "(SELECT COUNT(*) FROM dagboek d WHERE d.project_id = p.id) AS gebruikt, "
                    "(SELECT COUNT(*) FROM dagboek d WHERE d.project_id = p.id AND d.factuur_id IS NULL) AS open "
                    "FROM projecten p JOIN klanten k ON k.id = p.klant_id")

    def projecten(self) -> list[dict]:
        with self._lees() as con:
            rijen = con.execute(self._PROJECT_SQL + " ORDER BY p.klaar, k.naam COLLATE NOCASE, "
                                "p.naam COLLATE NOCASE").fetchall()
        return [dict(r) for r in rijen]

    def project(self, pid: int) -> dict | None:
        with self._lees() as con:
            r = con.execute(self._PROJECT_SQL + " WHERE p.id = ?", (pid,)).fetchone()
        return dict(r) if r else None

    def nieuw_project(self, klant_id: int, naam: str, aannemer: str = "", adres: str = "") -> int:
        """Bestaat er bij deze klant al een project met deze naam (hoofdletters tellen niet), dan dat project
        (weer uit 'klaar' gehaald) in plaats van een tweede; een ingevulde aannemer komt er dan bij."""
        with self._schrijf() as con:
            if not con.execute("SELECT 1 FROM klanten WHERE id = ?", (klant_id,)).fetchone():
                raise OpslagFout("Kies een klant.", 422)
            r = con.execute("SELECT id FROM projecten WHERE klant_id = ? AND naam = ? COLLATE NOCASE",
                            (klant_id, naam)).fetchone()
            if r:
                con.execute("UPDATE projecten SET klaar = 0 WHERE id = ?", (r["id"],))
                if aannemer:
                    con.execute("UPDATE projecten SET aannemer = ? WHERE id = ?", (aannemer, r["id"]))
                if adres:
                    con.execute("UPDATE projecten SET adres = ? WHERE id = ?", (adres, r["id"]))
                return r["id"]
            if con.execute("SELECT COUNT(*) FROM projecten").fetchone()[0] >= MAX_PROJECTEN:
                raise OpslagFout("Er kunnen geen projecten meer bij. Haal eerst oude projecten weg.")
            return con.execute("INSERT INTO projecten (klant_id, naam, aannemer, adres, klaar, gemaakt) "
                               "VALUES (?, ?, ?, ?, 0, ?)",
                               (klant_id, naam, aannemer, adres, datetime.now().isoformat(timespec="seconds"))).lastrowid

    def wijzig_project(self, pid: int, naam: str, klaar: bool, aannemer: str | None = None,
                       adres: str | None = None) -> None:
        """aannemer/adres None = laten zoals hij is."""
        with self._schrijf() as con:
            r = con.execute("SELECT klant_id FROM projecten WHERE id = ?", (pid,)).fetchone()
            if not r:
                raise OpslagFout("Dit project bestaat niet (meer).", 404)
            if con.execute("SELECT 1 FROM projecten WHERE klant_id = ? AND naam = ? COLLATE NOCASE AND id != ?",
                           (r["klant_id"], naam, pid)).fetchone():
                raise OpslagFout("Deze klant heeft al een project met die naam.")
            con.execute("UPDATE projecten SET naam = ?, klaar = ? WHERE id = ?", (naam, 1 if klaar else 0, pid))
            if aannemer is not None:
                con.execute("UPDATE projecten SET aannemer = ? WHERE id = ?", (aannemer, pid))
            if adres is not None:
                con.execute("UPDATE projecten SET adres = ? WHERE id = ?", (adres, pid))

    def project_prijzen(self, pid: int) -> dict[int, int]:
        with self._lees() as con:
            return {r["werksoort_id"]: r["prijs"] for r in
                    con.execute("SELECT werksoort_id, prijs FROM project_prijzen WHERE project_id = ?", (pid,))}

    def alle_project_prijzen(self) -> dict[int, dict[int, int]]:
        uit: dict[int, dict[int, int]] = {}
        with self._lees() as con:
            for r in con.execute("SELECT project_id, werksoort_id, prijs FROM project_prijzen"):
                uit.setdefault(r["project_id"], {})[r["werksoort_id"]] = r["prijs"]
        return uit

    def zet_eigen_prijzen(self, pid: int, aan: bool, prijzen: dict[int, int] | None) -> None:
        """aan: vinkje 'eigen prijzen'. prijzen: None = laten staan; anders vervangt dit de lijst van het project.
        Uitzetten bewaart de prijzen, zodat ze terugkomen als je het vinkje weer aanzet."""
        with self._schrijf() as con:
            if not con.execute("SELECT 1 FROM projecten WHERE id = ?", (pid,)).fetchone():
                raise OpslagFout("Dit project bestaat niet (meer).", 404)
            con.execute("UPDATE projecten SET eigen_prijzen = ? WHERE id = ?", (1 if aan else 0, pid))
            if prijzen is not None:
                bestaand = {r[0] for r in con.execute("SELECT id FROM werksoorten")}
                if set(prijzen) - bestaand:
                    raise OpslagFout("Een van die soorten werk bestaat niet (meer).", 422)
                con.execute("DELETE FROM project_prijzen WHERE project_id = ?", (pid,))
                con.executemany("INSERT INTO project_prijzen (project_id, werksoort_id, prijs) VALUES (?, ?, ?)",
                                [(pid, wid, prijs) for wid, prijs in prijzen.items()])

    def verwijder_project(self, pid: int) -> None:
        with self._schrijf() as con:
            # Staat het al op een factuur, dan blijft het (het dagboek van die factuur noemt het nog). Open dagen
            # blijven gewoon in het dagboek staan, alleen zonder project.
            if con.execute("SELECT COUNT(*) FROM dagboek WHERE project_id = ? AND factuur_id IS NOT NULL",
                           (pid,)).fetchone()[0]:
                raise OpslagFout("Dit project staat al op een factuur en kan daarom niet weg. "
                                 "Zet het op klaar, dan staat het niet meer in de keuzelijst.")
            if not con.execute("SELECT 1 FROM projecten WHERE id = ?", (pid,)).fetchone():
                raise OpslagFout("Dit project bestaat niet (meer).", 404)
            con.execute("UPDATE dagboek SET project_id = NULL WHERE project_id = ? AND factuur_id IS NULL", (pid,))
            self._ruim_projectsoorten(con, "?", (pid,))
            con.execute("DELETE FROM project_prijzen WHERE project_id = ?", (pid,))
            if con.execute("DELETE FROM projecten WHERE id = ?", (pid,)).rowcount == 0:
                raise OpslagFout("Dit project bestaat niet (meer).", 404)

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

    def factuur_bij_aanvraag(self, aanvraag: str) -> int | None:
        with self._lees() as con:
            r = con.execute("SELECT id FROM facturen WHERE aanvraag = ?", (aanvraag,)).fetchone()
        return r["id"] if r else None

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

    # ---------- bank (0.4.55) ----------
    def bank_erbij(self, txs: list[dict]) -> list[int]:
        """Nieuwe transacties; die er al zijn (zelfde sleutel) slaan we over. -> id's van de nieuwe."""
        nu = datetime.now().isoformat(timespec="seconds")
        nieuw = []
        with self._schrijf() as con:
            for t in txs:
                cur = con.execute(
                    "INSERT OR IGNORE INTO bank (sleutel, rekening, datum, bedrag, naam, tegenrekening, omschrijving, "
                    "ingelezen) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (t["sleutel"], t["rekening"], t["datum"], t["bedrag"], t["naam"], t["tegenrekening"],
                     t["omschrijving"], nu))
                if cur.rowcount:
                    nieuw.append(cur.lastrowid)
        return nieuw

    def bank_lijst(self, soort: str = "bij", max_: int = 300) -> list[dict]:
        waar = {"bij": "WHERE b.bedrag > 0", "af": "WHERE b.bedrag < 0"}.get(soort, "")
        with self._lees() as con:
            rijen = con.execute(
                "SELECT b.*, f.nummer AS factuur_nummer FROM bank b LEFT JOIN facturen f ON f.id = b.factuur_id "
                f"{waar} ORDER BY ((b.bedrag < 0 AND b.categorie = '') OR "
                "(b.bedrag > 0 AND b.factuur_id IS NULL AND b.genegeerd = 0)) DESC, "  # eerst wat nog moet (Jamie)
                "b.datum DESC, b.id DESC LIMIT ?", (max_,)).fetchall()
        return [dict(r) for r in rijen]

    def bank_tx(self, tid: int) -> dict | None:
        with self._lees() as con:
            r = con.execute("SELECT * FROM bank WHERE id = ?", (tid,)).fetchone()
        return dict(r) if r else None

    def bank_tellingen(self) -> dict:
        with self._lees() as con:
            r = con.execute(
                "SELECT COUNT(*) AS alle, SUM(bedrag > 0 AND factuur_id IS NULL AND genegeerd = 0) AS open_bij, "
                "MAX(datum) AS laatste, MAX(ingelezen) AS ingelezen FROM bank").fetchone()
        return {"alle": r["alle"] or 0, "open_bij": r["open_bij"] or 0, "laatste": r["laatste"],
                "ingelezen": r["ingelezen"]}

    def open_voor_bank(self) -> list[dict]:
        """Facturen die nog betaald kunnen worden: niet betaald, positief, geen creditfactuur, niet gecrediteerd,
        nog niet aan een banktransactie gekoppeld."""
        with self._lees() as con:
            rijen = con.execute(
                "SELECT f.id, f.nummer, f.datum, f.vervaldatum, f.totaal, f.gegevens FROM facturen f "
                "WHERE f.betaald = 0 AND f.totaal > 0 AND f.credit_van IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM facturen c WHERE c.credit_van = f.id) "
                "AND NOT EXISTS (SELECT 1 FROM bank b WHERE b.factuur_id = f.id) "
                "ORDER BY f.datum, f.volgnr").fetchall()
        uit = []
        for r in rijen:
            g = json.loads(r["gegevens"])
            uit.append({"id": r["id"], "nummer": r["nummer"], "datum": r["datum"], "vervaldatum": r["vervaldatum"],
                        "totaal": r["totaal"], "klant": (g.get("klant") or {}).get("naam", "")})
        return uit

    def bank_koppel(self, tid: int, factuur_id: int, hoe: str) -> None:
        """Koppel een bijschrijving aan een factuur en zet die op betaald (één transactie)."""
        with self._schrijf() as con:
            t = con.execute("SELECT bedrag, factuur_id FROM bank WHERE id = ?", (tid,)).fetchone()
            if not t:
                raise OpslagFout("Deze transactie bestaat niet.", 404)
            if t["bedrag"] <= 0:
                raise OpslagFout("Alleen een bijschrijving kan een factuur betalen.")
            if t["factuur_id"] is not None:
                raise OpslagFout("Deze transactie is al gekoppeld. Haal die koppeling eerst weg.")
            f = con.execute("SELECT betaald, totaal, credit_van FROM facturen WHERE id = ?", (factuur_id,)).fetchone()
            if not f:
                raise OpslagFout("Deze factuur bestaat niet.", 404)
            if f["totaal"] <= 0 or f["credit_van"] is not None:
                raise OpslagFout("Een creditfactuur kun je niet aan een bijschrijving koppelen.")
            if con.execute("SELECT 1 FROM bank WHERE factuur_id = ?", (factuur_id,)).fetchone():
                raise OpslagFout("Deze factuur is al aan een andere betaling gekoppeld.")
            con.execute("UPDATE bank SET factuur_id = ?, hoe = ?, genegeerd = 0 WHERE id = ?", (factuur_id, hoe, tid))
            con.execute("UPDATE facturen SET betaald = 1 WHERE id = ?", (factuur_id,))

    def bank_ontkoppel(self, tid: int) -> None:
        with self._schrijf() as con:
            t = con.execute("SELECT factuur_id FROM bank WHERE id = ?", (tid,)).fetchone()
            if not t:
                raise OpslagFout("Deze transactie bestaat niet.", 404)
            if t["factuur_id"] is None:
                return
            con.execute("UPDATE bank SET factuur_id = NULL, hoe = '' WHERE id = ?", (tid,))
            con.execute("UPDATE facturen SET betaald = 0 WHERE id = ?", (t["factuur_id"],))

    @staticmethod
    def regel_sleutel(t: dict) -> str:
        if t.get("tegenrekening"):
            return "r:" + t["tegenrekening"]
        naam = re.sub(r"[^0-9a-z]+", " ", (t.get("naam") or "").lower()).strip()
        naam = re.sub(r"\s+\d+$", "", naam)[:40]  # 'Albert Heijn 1234' -> 'albert heijn'
        return "n:" + naam if naam else ""

    def bank_deel_in(self, tid: int, categorie: str, tarief: int | None, onthoud: bool) -> int:
        """Zet de soort kosten van een afschrijving. onthoud: ook voor de nog niet ingedeelde van dezelfde winkel, en
        voortaan vanzelf. categorie '' = weer leeg. -> aantal aangepaste transacties."""
        with self._schrijf() as con:
            t = con.execute("SELECT * FROM bank WHERE id = ?", (tid,)).fetchone()
            if not t:
                raise OpslagFout("Deze transactie bestaat niet.", 404)
            if t["bedrag"] >= 0:
                raise OpslagFout("Alleen een afschrijving kun je als kosten indelen.")
            con.execute("UPDATE bank SET categorie = ?, tarief = ? WHERE id = ?", (categorie, tarief, tid))
            n = 1
            sleutel = self.regel_sleutel(dict(t))
            if onthoud and sleutel:
                if categorie:
                    con.execute("INSERT INTO bank_regels (sleutel, categorie, tarief) VALUES (?, ?, ?) "
                                "ON CONFLICT(sleutel) DO UPDATE SET categorie = excluded.categorie, "
                                "tarief = excluded.tarief", (sleutel, categorie, tarief))
                else:
                    con.execute("DELETE FROM bank_regels WHERE sleutel = ?", (sleutel,))
                if categorie:
                    for r in con.execute("SELECT id, naam, tegenrekening FROM bank WHERE bedrag < 0 "
                                         "AND categorie = '' AND id != ?", (tid,)).fetchall():
                        if self.regel_sleutel(dict(r)) == sleutel:
                            con.execute("UPDATE bank SET categorie = ?, tarief = ? WHERE id = ?",
                                        (categorie, tarief, r["id"]))
                            n += 1
        return n

    def bank_regels_toepassen(self, ids: list[int]) -> int:
        """Nieuwe afschrijvingen indelen volgens wat je eerder koos."""
        if not ids:
            return 0
        n = 0
        with self._schrijf() as con:
            regels = {r["sleutel"]: (r["categorie"], r["tarief"])
                      for r in con.execute("SELECT * FROM bank_regels").fetchall()}
            if not regels:
                return 0
            for tid in ids:
                t = con.execute("SELECT id, bedrag, naam, tegenrekening, categorie FROM bank WHERE id = ?",
                                (tid,)).fetchone()
                if t and t["bedrag"] < 0 and not t["categorie"]:
                    regel = regels.get(self.regel_sleutel(dict(t)))
                    if regel:
                        con.execute("UPDATE bank SET categorie = ?, tarief = ? WHERE id = ?", (*regel, tid))
                        n += 1
        return n

    def bank_van_jaar(self, jaar: int) -> list[dict]:
        with self._lees() as con:
            return [dict(r) for r in con.execute("SELECT b.*, f.nummer AS factuur_nummer FROM bank b LEFT JOIN facturen f "
                                                 "ON f.id = b.factuur_id WHERE b.datum BETWEEN ? AND ? ORDER BY b.datum, b.id",
                                                 (f"{jaar}-01-01", f"{jaar}-12-31")).fetchall()]

    def jaren(self) -> list[int]:
        with self._lees() as con:
            r1 = [r[0] for r in con.execute("SELECT DISTINCT jaar FROM facturen").fetchall()]
            r2 = [int(r[0]) for r in con.execute("SELECT DISTINCT substr(datum, 1, 4) FROM bank").fetchall() if r[0]]
        return sorted(set(r1 + r2), reverse=True)

    # ---------- offertes (0.4.57) ----------
    def maak_offerte(self, jaar: int, datum: str, geldig_tot: str, klant_id: int, gegevens: dict, totaal: int,
                     aanvraag: str | None) -> int:
        gemaakt = datetime.now().isoformat(timespec="seconds")
        with self._schrijf() as con:
            if aanvraag:
                r = con.execute("SELECT id FROM offertes WHERE aanvraag = ?", (aanvraag,)).fetchone()
                if r:
                    return r["id"]
            r = con.execute("SELECT MAX(volgnr) FROM offertes WHERE jaar = ?", (jaar,)).fetchone()
            volgnr = (r[0] or 0) + 1
            if volgnr > MAX_VOLGNR:
                raise OpslagFout("Er kunnen dit jaar geen offertes meer bij.")
            nummer = f"OF-{jaar}-{volgnr:04d}"
            cur = con.execute(
                "INSERT INTO offertes (jaar, volgnr, nummer, datum, vervaldatum, klant_id, gegevens, totaal, aanvraag, "
                "gemaakt) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (jaar, volgnr, nummer, datum, geldig_tot, klant_id, json.dumps(gegevens), totaal, aanvraag, gemaakt))
            return cur.lastrowid

    @staticmethod
    def _offerte_uit_rij(r) -> dict:
        o = dict(r)
        o["gegevens"] = json.loads(o["gegevens"])
        o["gemaild"] = bool(o["gemaild"])
        return o

    _OFFERTE_SQL = "SELECT o.*, f.nummer AS factuur_nummer FROM offertes o LEFT JOIN facturen f ON f.id = o.factuur_id"

    def offerte(self, oid: int) -> dict | None:
        with self._lees() as con:
            r = con.execute(self._OFFERTE_SQL + " WHERE o.id = ?", (oid,)).fetchone()
        return self._offerte_uit_rij(r) if r else None

    def offertes(self) -> list[dict]:
        with self._lees() as con:
            rijen = con.execute(self._OFFERTE_SQL + " ORDER BY o.jaar DESC, o.volgnr DESC").fetchall()
        return [self._offerte_uit_rij(r) for r in rijen]

    def zet_offerte_status(self, oid: int, status: str) -> None:
        with self._schrijf() as con:
            r = con.execute("SELECT factuur_id FROM offertes WHERE id = ?", (oid,)).fetchone()
            if not r:
                raise OpslagFout("Deze offerte bestaat niet.", 404)
            if r["factuur_id"] is not None and status != "geaccepteerd":
                raise OpslagFout("Van deze offerte is al een factuur gemaakt; hij blijft geaccepteerd.")
            con.execute("UPDATE offertes SET status = ? WHERE id = ?", (status, oid))

    def zet_offerte_token(self, oid: int, token_hash: str) -> None:
        with self._schrijf() as con:
            con.execute("UPDATE offertes SET token_hash = ? WHERE id = ?", (token_hash, oid))

    def offerte_antwoord(self, oid: int, status: str) -> bool:
        """Antwoord van de klant via de link: alleen als hij nog open staat. -> True als het gezet is."""
        with self._schrijf() as con:
            cur = con.execute("UPDATE offertes SET status = ?, antwoord_op = ? WHERE id = ? AND status = 'open'",
                              (status, datetime.now().isoformat(timespec="seconds"), oid))
            return cur.rowcount == 1

    def offerte_gefactureerd(self, oid: int, factuur_id: int) -> None:
        with self._schrijf() as con:
            con.execute("UPDATE offertes SET factuur_id = ?, status = 'geaccepteerd' WHERE id = ? AND factuur_id IS NULL",
                        (factuur_id, oid))

    def zet_offerte_mailstatus(self, oid: int, gelukt: bool, aan: str, fout: str) -> None:
        with self._schrijf() as con:
            if gelukt:
                con.execute("UPDATE offertes SET gemaild = 1, gemaild_aan = ?, mail_fout = '' WHERE id = ?", (aan, oid))
            else:
                con.execute("UPDATE offertes SET mail_fout = ? WHERE id = ?", (fout, oid))

    def bank_negeer(self, tid: int, negeer: bool) -> None:
        with self._schrijf() as con:
            cur = con.execute("UPDATE bank SET genegeerd = ? WHERE id = ? AND factuur_id IS NULL",
                              (1 if negeer else 0, tid))
            if cur.rowcount == 0:
                if not con.execute("SELECT 1 FROM bank WHERE id = ?", (tid,)).fetchone():
                    raise OpslagFout("Deze transactie bestaat niet.", 404)
                raise OpslagFout("Deze transactie is gekoppeld. Haal die koppeling eerst weg.")

    def zet_herinnerd(self, factuur_id: int) -> None:
        with self._schrijf() as con:
            con.execute("UPDATE facturen SET herinnerd_op = ?, herinneringen = herinneringen + 1 WHERE id = ?",
                        (datetime.now().isoformat(timespec="seconds"), factuur_id))

    def zet_mailstatus(self, factuur_id: int, gelukt: bool, aan: str, fout: str) -> None:
        with self._schrijf() as con:
            if gelukt:
                con.execute("UPDATE facturen SET gemaild = 1, gemaild_aan = ?, gemaild_op = ?, "
                            "mail_fout = '' WHERE id = ?",
                            (aan, datetime.now().isoformat(timespec="seconds"), factuur_id))
            else:
                con.execute("UPDATE facturen SET mail_fout = ? WHERE id = ?", (fout, factuur_id))
