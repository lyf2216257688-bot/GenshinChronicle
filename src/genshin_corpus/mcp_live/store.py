"""Small study state and indexed, content-addressed research history."""

from ..evidence_io import digest, require
from ..mcp_offline.study import load, put


DEFAULT_LIMITS = {"queries": 5, "reads": 32, "operations": 96}
MAX_SAFE_INTEGER = 2**53 - 1
HISTORY_PAGE = 32


class Exhausted(ValueError):
    def __init__(self, dimension, budget):
        super().__init__(f"Study {dimension} budget exhausted")
        self.detail = {"code": "budget_exhausted", "dimension": dimension, "budget": budget}


def limits_from(args, *, grant=False):
    key = "add" if grant else "budget"
    if key not in args:
        return DEFAULT_LIMITS.copy()
    values = args[key]
    require(isinstance(values, dict) and values and values.keys() <= DEFAULT_LIMITS.keys(),
            "Invalid study budget")
    for dimension, value in values.items():
        minimum = 0 if not grant and dimension == "reads" else 1
        require((value is None and dimension == "operations") or
                (type(value) is int and minimum <= value <= MAX_SAFE_INTEGER), "Invalid study budget value")
    return values if grant else {**DEFAULT_LIMITS, **values}


def budget_view(limits, used):
    return {key: {"limit": limit, "used": used[key], "remaining": None if limit is None else limit - used[key]}
            for key, limit in limits.items()}


def upgrade_state(state, operations):
    return {**{key: state[key] for key in ("release", "question", "current")},
            "version": 2, "limits": DEFAULT_LIMITS.copy(), "last_packet_read_count": len(state["reads"]),
            "used": {"queries": len(state["groups"]), "reads": len(state["reads"]), "operations": operations}}


def init_store(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS live_history(
            study TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, seq INTEGER NOT NULL, ref TEXT NOT NULL,
            PRIMARY KEY(study, kind, key), UNIQUE(study, kind, seq));
        CREATE TABLE IF NOT EXISTS live_candidates(
            study TEXT NOT NULL, handle TEXT NOT NULL, query TEXT NOT NULL, rank INTEGER NOT NULL,
            PRIMARY KEY(study, handle, query));
        CREATE TABLE IF NOT EXISTS live_read_candidates(
            study TEXT NOT NULL, handle TEXT NOT NULL, ref TEXT NOT NULL, PRIMARY KEY(study, handle));
        CREATE TABLE IF NOT EXISTS live_reads(
            study TEXT NOT NULL, read_ref TEXT NOT NULL, receipt_id TEXT NOT NULL, fragment_id TEXT NOT NULL,
            handle TEXT NOT NULL, scope TEXT NOT NULL, chunk_id TEXT NOT NULL, seq INTEGER NOT NULL, ref TEXT NOT NULL,
            PRIMARY KEY(study, read_ref), UNIQUE(study, seq), UNIQUE(study, receipt_id),
            UNIQUE(study, handle, scope), UNIQUE(study, fragment_id));
        CREATE INDEX IF NOT EXISTS live_reads_by_chunk ON live_reads(study, chunk_id);
        CREATE TABLE IF NOT EXISTS live_citations(
            study TEXT NOT NULL, evidence TEXT NOT NULL, number INTEGER NOT NULL, first_packet TEXT NOT NULL,
            PRIMARY KEY(study, evidence), UNIQUE(study, number));
        CREATE TABLE IF NOT EXISTS live_deliveries(
            study TEXT NOT NULL, id TEXT NOT NULL, ref TEXT NOT NULL, PRIMARY KEY(study, id));
    """)


class History:
    def __init__(self, db, study, binding):
        self.db, self.study, self.binding = db, study, binding

    def address(self, kind, key):
        return digest([self.binding, self.study, kind, key])

    def get(self, kind, key):
        row = self.db.execute(
            "SELECT ref FROM live_history WHERE study=? AND kind=? AND key=?", (self.study, kind, key)).fetchone()
        return load(self.db, row[0]) if row else None

    def add(self, kind, key, value):
        self.db.execute(
            "INSERT INTO live_history VALUES (?,?,?,(SELECT coalesce(max(seq),0)+1 FROM live_history "
            "WHERE study=? AND kind=?),?) ON CONFLICT(study,kind,key) DO NOTHING",
            (self.study, kind, key, self.study, kind, put(self.db, value)))

    def update(self, kind, key, value):
        self.db.execute("UPDATE live_history SET ref=? WHERE study=? AND kind=? AND key=?",
                        (put(self.db, value), self.study, kind, key))

    def list(self, kind, *, offset=0, limit=None, values=False):
        rows = self.db.execute(
            "SELECT key,ref FROM live_history WHERE study=? AND kind=? AND seq>? ORDER BY seq LIMIT ?",
            (self.study, kind, offset, -1 if limit is None else limit)).fetchall()
        return {key: load(self.db, ref) if values else None for key, ref in rows}

    def read_refs(self, offset, limit):
        return [row[0] for row in self.db.execute(
            "SELECT read_ref FROM live_reads WHERE study=? AND seq>? ORDER BY seq LIMIT ?",
            (self.study, offset, limit))]

    def reads(self, *, since=0, limit=-1, scope=None):
        return self.db.execute(
            "SELECT receipt_id,ref FROM live_reads WHERE study=? AND seq>? AND (scope=? OR ? IS NULL) "
            "ORDER BY seq DESC LIMIT ?", (self.study, since, scope, scope, limit)).fetchall()[::-1]

    def receipt(self, field, value):
        require(field in {"read_ref", "receipt_id", "fragment_id"}, "Invalid read index")
        row = self.db.execute(
            f"SELECT ref FROM live_reads WHERE study=? AND {field}=?", (self.study, value)).fetchone()
        require(row is not None, "Foreign read receipt")
        return load(self.db, row[0])

    def read_for_handle(self, handle, scope):
        return self.db.execute("SELECT receipt_id,ref FROM live_reads WHERE study=? AND handle=? AND scope=?",
                               (self.study, handle, scope)).fetchone()

    def add_read(self, receipt, seq):
        rid = receipt["receipt_id"]
        fragment, = receipt["fragments"]
        self.db.execute("INSERT INTO live_reads VALUES (?,?,?,?,?,?,?,?,?)",
                        (self.study, self.address("read", rid), rid, fragment["fragment_id"], receipt["handle"],
                         receipt["scope"], receipt["chunk_id"], seq, put(self.db, receipt)))

    def scopes(self, chunk):
        return [row[0] for row in self.db.execute(
            "SELECT scope FROM live_reads WHERE study=? AND chunk_id=? ORDER BY seq", (self.study, chunk))]

    def index_candidates(self, query, ranked, handles):
        self.db.executemany("INSERT INTO live_candidates VALUES (?,?,?,?)",
                            ((self.study, handles[item["chunk_id"]], query, rank)
                             for rank, item in enumerate(ranked["candidates"], 1)))

    def candidate(self, handle, query=None):
        row = self.db.execute("SELECT query,rank FROM live_candidates WHERE study=? AND handle=? AND "
                              "(query=? OR ? IS NULL) ORDER BY rowid LIMIT 1",
                              (self.study, handle, query, query)).fetchone()
        return row

    def add_read_candidate(self, handle, candidate):
        row = self.db.execute("SELECT ref FROM live_read_candidates WHERE study=? AND handle=?",
                              (self.study, handle)).fetchone()
        if row is None:
            base = {k: candidate[k] for k in ("chunk", "source", "chunk_id")}
            self.db.execute("INSERT INTO live_read_candidates VALUES (?,?,?)", (self.study, handle, put(self.db, base)))

    def read_candidate(self, handle, rank):
        row = self.db.execute("SELECT ref FROM live_read_candidates WHERE study=? AND handle=?",
                              (self.study, handle)).fetchone()
        require(row is not None, "Missing verified candidate for receipt")
        return {**load(self.db, row[0]), "reranking": {"final_rank": rank}}

    def citation(self, key, packet):
        row = self.db.execute("SELECT number FROM live_citations WHERE study=? AND evidence=?",
                              (self.study, key)).fetchone()
        if row:
            return f"S{row[0]:06d}"
        number, = self.db.execute("SELECT coalesce(max(number),0)+1 FROM live_citations WHERE study=?",
                                  (self.study,)).fetchone()
        self.db.execute("INSERT INTO live_citations VALUES (?,?,?,?)", (self.study, key, number, packet))
        return f"S{number:06d}"

    def first_packet(self, citation):
        number = int(citation[1:])
        require(citation == f"S{number:06d}" and 0 < number <= MAX_SAFE_INTEGER, "Unknown study citation")
        row = self.db.execute("SELECT first_packet FROM live_citations WHERE study=? AND number=?",
                              (self.study, number)).fetchone()
        require(row is not None, "Unknown study citation")
        return row[0]
