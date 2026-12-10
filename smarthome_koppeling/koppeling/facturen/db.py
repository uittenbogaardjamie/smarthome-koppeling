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

    _DAG_SQL = ("SELECT d.*, k.naam AS klant_naam, f.nummer AS factuur_nummer, p.naam AS project_naam, p.aannemer AS project_aannemer "
                "FROM dagboek d JOIN klanten k ON k.id = d.klant_id LEFT JOIN facturen f ON f.id = d.factuur_id "
                "LEFT JOIN projecten p ON p.id = d.project_id")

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
        sql += " ORDER BY d.datum, d.id" if open_ else " ORDER BY d.datum DESC, d.id DESC"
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
                "project_id, tot, eenheid, onkosten, bon, gemaakt) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (r["datum"], r["klant_id"], r["werksoort_id"], r["omschrijving"], r["aantal"], r["prijs"],
                 r["tarief"], r["notitie"], r.get("project_id"), r.get("tot"), r.get("eenheid") or "stuk",
                 1 if r.get("onkosten") else 0, r.get("bon"), nu)).lastrowid for r in rijen]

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

    def nieuw_project(self, klant_id: int, naam: str, aannemer: str = "") -> int:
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
                return r["id"]
            if con.execute("SELECT COUNT(*) FROM projecten").fetchone()[0] >= MAX_PROJECTEN:
                raise OpslagFout("Er kunnen geen projecten meer bij. Haal eerst oude projecten weg.")
            return con.execute("INSERT INTO projecten (klant_id, naam, aannemer, klaar, gemaakt) VALUES (?, ?, ?, 0, ?)",
                               (klant_id, naam, aannemer, datetime.now().isoformat(timespec="seconds"))).lastrowid

    def wijzig_project(self, pid: int, naam: str, klaar: bool, aannemer: str | None = None) -> None:
        """aannemer None = laten zoals hij is."""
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

    def zet_mailstatus(self, factuur_id: int, gelukt: bool, aan: str, fout: str) -> None:
        with self._schrijf() as con:
            if gelukt:
                con.execute("UPDATE facturen SET gemaild = 1, gemaild_aan = ?, gemaild_op = ?, "
                            "mail_fout = '' WHERE id = ?",
                            (aan, datetime.now().isoformat(timespec="seconds"), factuur_id))
            else:
                con.execute("UPDATE facturen SET mail_fout = ? WHERE id = ?", (fout, factuur_id))
