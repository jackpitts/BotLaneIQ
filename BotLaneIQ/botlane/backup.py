"""Validated, offline backup restore. Invoke before the app/database is opened."""
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from urllib.parse import quote

def restore_backup(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if source == destination:
        raise ValueError("Il backup e il database di destinazione coincidono.")
    if not source.is_file() or source.stat().st_size > 1_000_000_000:
        raise ValueError("Backup assente o troppo grande.")
    with source.open("rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            raise ValueError("Il file non è un backup SQLite.")
    with sqlite3.connect("file:" + quote(str(source), safe="/:") + "?mode=ro", uri=True) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"players","pools","observations","mastery","settings"} <= tables:
            raise ValueError("Il backup non contiene un archivio personale BotLane IQ.")
        if db.execute("PRAGMA user_version").fetchone()[0] not in (1, 2, 3):
            raise ValueError("Versione del backup non supportata.")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        from .personal_store import BASE_SCHEMA, CONTEXT_MIGRATION
        with sqlite3.connect(":memory:") as reference:
            reference.executescript(BASE_SCHEMA)
            checked_tables = ["players", "pools", "observations", "mastery", "settings"]
            if version >= 2:
                reference.execute("ALTER TABLE observations ADD COLUMN synthetic INTEGER NOT NULL DEFAULT 0")
                reference.execute("CREATE TABLE import_log (player_id TEXT NOT NULL REFERENCES players(id) ON DELETE CASCADE, match_id TEXT NOT NULL, status TEXT NOT NULL, reason TEXT, recorded_at INTEGER NOT NULL, PRIMARY KEY(player_id,match_id))")
                checked_tables.append("import_log")
            if version >= 3:
                reference.execute(CONTEXT_MIGRATION)
            for table in checked_tables:
                expected = {r[1]: (r[2].upper(), r[3], r[5]) for r in reference.execute("PRAGMA table_info("+table+")")}
                actual = {r[1]: (r[2].upper(), r[3], r[5]) for r in db.execute("PRAGMA table_info("+table+")")}
                if any(actual.get(name) != definition for name, definition in expected.items()):
                    raise ValueError("Schema del backup non valido: " + table)
                wanted_fk = {tuple(r[2:8]) for r in reference.execute("PRAGMA foreign_key_list("+table+")")}
                found_fk = {tuple(r[2:8]) for r in db.execute("PRAGMA foreign_key_list("+table+")")}
                if not wanted_fk <= found_fk:
                    raise ValueError("Relazioni del backup non valide: " + table)
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("Il backup contiene riferimenti a profili mancanti.")
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Il backup non supera il controllo di integrità.")
        if db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type IN ('trigger','view')").fetchone()[0]:
            raise ValueError("Il file contiene oggetti non previsti nel backup.")
        destination.parent.mkdir(parents=True,exist_ok=True)
        for suffix in ("-wal","-shm"):
            if Path(str(destination)+suffix).exists():
                raise ValueError("Chiudi tutte le istanze dell'app prima del ripristino.")
        fd,name=tempfile.mkstemp(prefix="restore-",suffix=".sqlite",dir=destination.parent)
        os.close(fd)
        temp=Path(name)
        try:
            with sqlite3.connect(temp) as out:
                db.backup(out)
            if destination.exists():
                old=destination.with_suffix(".before-restore.sqlite")
                shutil.copy2(destination,old)
            os.replace(temp,destination)
        finally:
            temp.unlink(missing_ok=True)
    return str(destination)

