"""SQLite serializado en un hilo; nunca bloquea el bucle de comunicaciones."""
import csv
import io
import json
import sqlite3
import threading
import time


class Storage:
    def __init__(self, database):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(database, check_same_thread=False, timeout=1)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, kind TEXT, started REAL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS samples (run TEXT, sequence INTEGER, payload TEXT, PRIMARY KEY(run,sequence))')
        self.db.commit()

    def new_run(self, run, kind):
        with self.lock, self.db:
            self.db.execute('INSERT INTO runs VALUES (?,?,?)', (run, kind, time.time()))

    def write(self, run, row):
        payload = json.dumps(row, allow_nan=False)
        with self.lock, self.db:
            self.db.execute('INSERT INTO samples VALUES (?,?,?)', (run, row['sequence'], payload))

    def probe(self):
        # Una transaccion real de escritura: SELECT 1 no detecta un disco lleno.
        with self.lock, self.db:
            self.db.execute('CREATE TABLE IF NOT EXISTS health (id INTEGER PRIMARY KEY, at REAL)')
            self.db.execute('INSERT OR REPLACE INTO health VALUES (1,?)', (time.time(),))

    def export(self, kind):
        with self.lock:
            latest = self.db.execute('SELECT id FROM runs WHERE kind=? ORDER BY started DESC LIMIT 1', (kind,)).fetchone()
            rows = [] if latest is None else [json.loads(r[0]) for r in self.db.execute(
                'SELECT payload FROM samples WHERE run=? ORDER BY sequence', latest)]
        if not rows:
            raise ValueError('No hay mediciones guardadas para este registro')
        output = io.StringIO(newline='')
        fields = dict.fromkeys(key for row in rows for key in row)
        for field in ('gdx_tc_k_c', 'gdx_tc_age_s'):
            fields.setdefault(field)
        writer = csv.DictWriter(output, fieldnames=list(fields))
        writer.writeheader()
        writer.writerows(rows)
        return output.getvalue().encode('utf-8-sig')

    def close(self):
        with self.lock:
            self.db.close()
