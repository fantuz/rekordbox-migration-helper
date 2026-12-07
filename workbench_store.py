"""Private SQLite working state. Never connects to the rekordbox database."""
from contextlib import contextmanager, closing
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4
from metadata_overrides import validate,baseline,comparable
from metadata_concurrency import revision, require_revision
from report_pages import FacetTally
from stems_formats import REPORT_FILTERS
import storage_errors
from stored_json import pack, readable, unpack

_INTERNAL_EDIT = object()


def now():return datetime.now(timezone.utc).isoformat()
def encoded(value):return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def snapshot_record(payload, label, identity=None):
    """Prepare an immutable snapshot before starting a publication transaction."""
    identity = identity or uuid4().hex
    created = now()
    label = str(label).strip()[:160] or 'Library snapshot'
    raw = encoded(dict(payload, id=identity, label=label, saved_at=created))
    return dict(id=identity, label=label, created=created, source_kind=payload.get('source_kind'),
                scope_key=payload.get('scope_key', identity), digest=sha256(raw.encode()).hexdigest(), payload=pack(raw))


# Every INSERT names its columns, so a column that a later release adds does
# not break this release's writes after a rollback.
OVERRIDE_INSERT = 'INSERT OR REPLACE INTO overrides(scope_key,track_id,field,value,baseline,origin,updated) VALUES (?,?,?,?,?,?,?)'
OVERRIDE_HISTORY_INSERT = 'INSERT INTO override_history(id,scope_key,track_id,field,previous,current,created) VALUES (?,?,?,?,?,?,?)'
REVISION_TRIGGERS = {
    name: 'CREATE TRIGGER ' + name + ' AFTER ' + event + ' ON overrides BEGIN\n'
    '  INSERT INTO override_revisions(scope_key,revision) VALUES (' + row + '.scope_key,1)\n'
    '  ON CONFLICT(scope_key) DO UPDATE SET revision=revision+1;\nEND'
    for name, event, row in (('override_insert_revision', 'INSERT', 'NEW'), ('override_update_revision', 'UPDATE', 'NEW'),
                             ('override_delete_revision', 'DELETE', 'OLD'))
}


def write_ahead_log(db, timeout):
    """Switch to WAL once. Connections that open a new file at the same moment can be refused the
    switch without waiting for the busy timeout, so a refusal is retried until it runs out."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            if db.execute('PRAGMA journal_mode').fetchone()[0].lower() != 'wal':
                db.execute('PRAGMA journal_mode=WAL')
            return
        except sqlite3.OperationalError as error:
            if 'locked' not in str(error).lower() or time.monotonic() > deadline:
                raise
            time.sleep(0.01)


def insert_snapshot(db, record):
    db.execute('''INSERT INTO snapshots(id,label,created,source_kind,scope_key,digest,payload)
                  VALUES (:id,:label,:created,:source_kind,:scope_key,:digest,:payload)''', record)


class Store:
    def __init__(self,path,*,timeout=30):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connection(timeout=timeout) as db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS snapshots(id TEXT PRIMARY KEY,label TEXT,created TEXT,source_kind TEXT,scope_key TEXT,digest TEXT,payload TEXT);
              CREATE TABLE IF NOT EXISTS reports(id TEXT PRIMARY KEY,kind TEXT,created TEXT,sources TEXT,summary TEXT);
              CREATE TABLE IF NOT EXISTS report_rows(report_id TEXT,ordinal INTEGER,section TEXT,severity TEXT,track_id TEXT,search_text TEXT,payload TEXT,PRIMARY KEY(report_id,ordinal));
              CREATE INDEX IF NOT EXISTS report_sections ON report_rows(report_id,section,ordinal);
              CREATE TABLE IF NOT EXISTS report_facets(report_id TEXT PRIMARY KEY,facets TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS overrides(scope_key TEXT,track_id TEXT,field TEXT,value TEXT,baseline TEXT,origin TEXT,updated TEXT,PRIMARY KEY(scope_key,track_id,field));
              CREATE TABLE IF NOT EXISTS override_history(id TEXT PRIMARY KEY,scope_key TEXT,track_id TEXT,field TEXT,previous TEXT,current TEXT,created TEXT);
              CREATE TABLE IF NOT EXISTS override_revisions(scope_key TEXT PRIMARY KEY,revision INTEGER NOT NULL);
              CREATE TABLE IF NOT EXISTS catalog_assignments(scope_key TEXT NOT NULL,track_id TEXT NOT NULL,provider TEXT NOT NULL,catalog_track_id TEXT NOT NULL,catalog_release_id TEXT,revision INTEGER NOT NULL,PRIMARY KEY(scope_key,track_id,provider));
              CREATE INDEX IF NOT EXISTS catalog_assignments_scope_provider_id ON catalog_assignments(scope_key,provider,catalog_track_id);
              CREATE TABLE IF NOT EXISTS duplicate_hash_evidence(source TEXT NOT NULL, proof_key TEXT NOT NULL, result TEXT NOT NULL,
                   PRIMARY KEY(source,proof_key)) WITHOUT ROWID;
              CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY,value TEXT);
              CREATE TABLE IF NOT EXISTS mb_batches(id TEXT PRIMARY KEY,snapshot_id TEXT,created TEXT,status TEXT,summary TEXT,sample TEXT);
              CREATE TABLE IF NOT EXISTS mb_results(batch_id TEXT,track_id TEXT,status TEXT,payload TEXT,PRIMARY KEY(batch_id,track_id));
              CREATE TABLE IF NOT EXISTS mb_cache(key TEXT PRIMARY KEY,created REAL,expires REAL,payload TEXT);
              CREATE TABLE IF NOT EXISTS file_status_cache(key TEXT PRIMARY KEY,status TEXT NOT NULL,checked_at REAL NOT NULL);
              CREATE INDEX IF NOT EXISTS file_status_age ON file_status_cache(checked_at);
              CREATE TABLE IF NOT EXISTS file_health_scans(source TEXT PRIMARY KEY,total INTEGER,done INTEGER,checked_at REAL,state TEXT);
              CREATE TABLE IF NOT EXISTS file_health_records(source TEXT,track_id TEXT,title TEXT,artist TEXT,genre TEXT,status TEXT,checked_at REAL,search_text TEXT,PRIMARY KEY(source,track_id));
              CREATE INDEX IF NOT EXISTS file_health_source_status ON file_health_records(source,status);
              CREATE INDEX IF NOT EXISTS file_health_source_artist ON file_health_records(source,artist,track_id);
            ''')
            additions={
                'file_status_cache':{'evidence':'TEXT'},
                'file_health_scans':{'mapping_revision':'TEXT','source_revision':'TEXT',
                    'evidence_revision':'INTEGER NOT NULL DEFAULT 0'},
                'file_health_records':{'providers':'INTEGER NOT NULL DEFAULT 0',
                    'provider_checked':'INTEGER NOT NULL DEFAULT 0','cloud_state':"TEXT NOT NULL DEFAULT 'not_checked'",
                    'logical_size':'INTEGER','observed_location':'TEXT','filename':"TEXT NOT NULL DEFAULT ''",
                    'provider_evidence':"TEXT NOT NULL DEFAULT '[]'",'metadata_sidecar':'INTEGER'},
            }
            for table,columns in additions.items():
                present={row['name'] for row in db.execute('PRAGMA table_info('+table+')')}
                for name,definition in columns.items():
                    if name not in present:
                        try:db.execute('ALTER TABLE '+table+' ADD COLUMN '+name+' '+definition)
                        except sqlite3.OperationalError as error:
                            # Another first request may have completed the same migration.
                            if 'duplicate column name' not in str(error).lower():raise
            db.execute('CREATE INDEX IF NOT EXISTS file_health_cloud_state ON file_health_records(source,cloud_state)')
            if self.stale_triggers(db):
                # Earlier releases created these triggers with positional INSERT statements. They are replaced in
                # one write transaction, checked again inside it: another Store opened at the same time may have
                # replaced them already, and no override is written while a trigger is missing.
                if db.in_transaction:db.commit()
                db.execute('BEGIN IMMEDIATE')
                try:
                    for name in self.stale_triggers(db):
                        db.execute('DROP TRIGGER IF EXISTS '+name)
                        db.execute(REVISION_TRIGGERS[name].replace('CREATE TRIGGER ','CREATE TRIGGER IF NOT EXISTS ',1))
                    db.commit()
                except BaseException:
                    db.rollback();raise

    @staticmethod
    def stale_triggers(db):
        present=dict(db.execute("SELECT name,sql FROM sqlite_schema WHERE type='trigger' AND name LIKE 'override_%_revision'").fetchall())
        return [name for name,sql in REVISION_TRIGGERS.items() if present.get(name)!=sql]

    @contextmanager
    def connection(self, *, timeout=30):
        # On a full or read-only disk, saved work stays readable through a read-only connection.
        with closing(storage_errors.connect(self.path, timeout=timeout, prepare=lambda db: write_ahead_log(db, timeout))) as db:
            db.row_factory = sqlite3.Row
            # Lets SQL read one key of a snapshot payload whichever way it is stored.
            db.create_function('stored_text', 1, readable, deterministic=True)
            with db:
                yield db

    def snapshots(self):
        with self.connection() as db:return [dict(r) for r in db.execute('SELECT id,label,created,source_kind,scope_key,digest FROM snapshots ORDER BY created DESC LIMIT 100')]

    def save_snapshot(self,payload,label):
        record=snapshot_record(payload,label)
        with self.connection() as db:insert_snapshot(db,record)
        return {**{key:record[key] for key in ('id','label','created','digest')},'tracks':len(payload['tracks'])}

    def snapshot(self,identity,decode=None):
        """A private, mutable copy of a saved library; ``decode`` replaces the plain JSON decoder."""
        with self.connection() as db:r=db.execute('SELECT payload FROM snapshots WHERE id=?',(identity,)).fetchone()
        if not r:raise ValueError('Choose a saved Library lab snapshot')
        return (decode or json.loads)(unpack(r[0]))

    def save_report(self,kind,sources,summary,rows,checkpoint=None):
        """``checkpoint(saved, total)`` is called every 2,000 rows; raising there (a Cancel) keeps no part of the report."""
        identity=uuid4().hex;created=now();tally=FacetTally()
        def records():
            for n, row in enumerate(rows):
                if checkpoint and n%2000==0:checkpoint(n,len(rows))
                tally.add(row)
                yield (identity, n, row.get('section', 'info'), row.get('severity', 'info'),
                       str(row.get('track_id', '')), str(row).casefold(), encoded(row))
        # Rows and their counts are written in one transaction: a failed save leaves no part of the report.
        with self.connection() as db:
            db.execute('INSERT INTO reports(id,kind,created,sources,summary) VALUES (?,?,?,?,?)',(identity,kind,created,encoded(sources),encoded(summary)))
            db.executemany('INSERT INTO report_rows(report_id,ordinal,section,severity,track_id,search_text,payload) VALUES (?,?,?,?,?,?,?)', records())
            db.execute('INSERT INTO report_facets(report_id,facets) VALUES (?,?)', (identity, encoded(tally.document(db, identity))))
            # The last chance to stop before the report is committed.
            if checkpoint:checkpoint(len(rows),len(rows))
        return {"id":identity,"kind":kind,"created":created,"summary":summary,"rows":len(rows)}

    def reports(self, exclude_kind=None):
        with self.connection() as db:
            rows=db.execute('SELECT * FROM reports WHERE ? IS NULL OR kind!=? ORDER BY created DESC LIMIT 50',(exclude_kind,exclude_kind))
            return [{**dict(r),'summary':json.loads(r['summary']),'sources':json.loads(r['sources'])} for r in rows]

    def report(self,identity,offset=0,section='',query='',all_rows=False,severity='',validation='',**filters):
        if severity not in ('','info','review','error'):raise ValueError('Choose a supported finding severity')
        if validation not in ('','recognized','corrupt','unsupported','not_checked'):raise ValueError('Choose a supported validation state')
        if set(filters)-set(REPORT_FILTERS):raise ValueError('Choose supported STEMS report filters')
        for field,value in filters.items():
            if value not in ('',*REPORT_FILTERS[field]):raise ValueError('Choose a supported STEMS filter value')
        with self.connection() as db:
            report=db.execute('SELECT * FROM reports WHERE id=?',(identity,)).fetchone()
            if not report:raise ValueError('Report not found')
            where='report_id=?';params=[identity]
            if section:where+=' AND section=?';params.append(section)
            if severity:where+=' AND severity=?';params.append(severity)
            if validation:where+=" AND json_extract(payload,'$.validation')=?";params.append(validation)
            for field,value in filters.items():
                if value:where+=' AND json_extract(payload,?)=?';params.extend(('$.'+field,value))
            if query:where+=' AND instr(search_text,?)>0';params.append(query.casefold())
            count=db.execute('SELECT count(*) FROM report_rows WHERE '+where,params).fetchone()[0]
            sql='SELECT payload FROM report_rows WHERE '+where+' ORDER BY ordinal'
            if not all_rows:sql+=' LIMIT 50 OFFSET ?';params.append(max(0,int(offset)))
            rows=[json.loads(r[0]) for r in db.execute(sql,params)]
            facets=[dict(r) for r in db.execute('SELECT section,count(*) AS count FROM report_rows WHERE report_id=? GROUP BY section',(identity,))]
            validations=[dict(r) for r in db.execute("SELECT json_extract(payload,'$.validation') AS validation,count(*) AS count FROM report_rows WHERE report_id=? AND json_extract(payload,'$.validation') IS NOT NULL GROUP BY validation",(identity,))]
            filter_facets={field:[dict(r) for r in db.execute("SELECT json_extract(payload,?) AS value,count(*) AS count FROM report_rows WHERE report_id=? AND json_extract(payload,?) IS NOT NULL GROUP BY value",('$.'+field,identity,'$.'+field)) if r['value'] in choices] for field,choices in REPORT_FILTERS.items()}
        return {**dict(report),'summary':json.loads(report['summary']),'sources':json.loads(report['sources']),'rows':rows,'total':count,'offset':max(0,int(offset)),'sections':facets,'validations':validations,'severity':severity,'validation':validation,'filter_facets':filter_facets,'filters':filters}

    def overrides(self,scope,db=None):
        if db is None:
            with self.connection() as connection:return self.overrides(scope,connection)
        result={}
        for row in db.execute('SELECT * FROM overrides WHERE scope_key=?',(scope,)):
            result.setdefault(row['track_id'],{})[row['field']]={'value':json.loads(row['value']),'baseline':json.loads(row['baseline']),'origin':row['origin'],'updated':row['updated']}
        return result

    def edit_state(self,scope,history=False,db=None):
        """Return values, revision and optional provenance from one SQLite snapshot."""
        if db is None:
            with self.connection() as connection:
                connection.execute('BEGIN')
                return self.edit_state(scope,history,connection)
        result={'edit_revision':revision(db,scope),'overrides':self.overrides(scope,db)}
        if history:result['history']=self.override_history(scope,db)
        return result

    def save_override(self,scope,track_id,field,value,baseline,origin='manual',*,expected_revision=_INTERNAL_EDIT):
        value=validate(field,value)
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if expected_revision is not _INTERNAL_EDIT:require_revision(db,scope,expected_revision)
            old=db.execute('SELECT value,baseline FROM overrides WHERE scope_key=? AND track_id=? AND field=?',(scope,track_id,field)).fetchone()
            if old is not None and comparable(field,json.loads(old[1]))!=comparable(field,baseline):raise ValueError('Metadata baseline changed; reset this edit and review the current snapshot')
            db.execute(OVERRIDE_HISTORY_INSERT,(uuid4().hex,scope,track_id,field,old[0] if old else None,encoded(value),now()))
            db.execute(OVERRIDE_INSERT,(scope,track_id,field,encoded(value),encoded(baseline),str(origin)[:120],now()))
            state=self.edit_state(scope,db=db)
        return value if expected_revision is _INTERNAL_EDIT else {'value':value,**state}

    def save_bulk(self,snapshot,track_ids,field,value,*,expected_revision=_INTERNAL_EDIT):
        value=validate(field,value);tracks={t['id']:t for t in snapshot['tracks']}
        if not 1<=len(track_ids)<=10000 or any(i not in tracks for i in track_ids):raise ValueError('Choose between 1 and 10,000 tracks in this snapshot')
        scope=snapshot['scope_key'];created=now()
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if expected_revision is not _INTERNAL_EDIT:require_revision(db,scope,expected_revision)
            for identity in sorted(set(track_ids)):
                old=db.execute('SELECT value,baseline FROM overrides WHERE scope_key=? AND track_id=? AND field=?',(scope,identity,field)).fetchone()
                if old is not None and comparable(field,json.loads(old[1]))!=comparable(field,baseline(field,tracks[identity])):raise ValueError('Metadata baseline changed; reset this edit and review the current snapshot')
                db.execute(OVERRIDE_HISTORY_INSERT,(uuid4().hex,scope,identity,field,old[0] if old else None,encoded(value),created))
                db.execute(OVERRIDE_INSERT,(scope,identity,field,encoded(value),encoded(baseline(field,tracks[identity])),'manual normalization',created))
            stamp=revision(db,scope)
        return len(set(track_ids)) if expected_revision is _INTERNAL_EDIT else {'count':len(set(track_ids)),'edit_revision':stamp}

    def clear_override(self,scope,track_id,field,*,expected_revision=_INTERNAL_EDIT):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if expected_revision is not _INTERNAL_EDIT:require_revision(db,scope,expected_revision)
            old=db.execute('SELECT value FROM overrides WHERE scope_key=? AND track_id=? AND field=?',(scope,track_id,field)).fetchone()
            if old:db.execute(OVERRIDE_HISTORY_INSERT,(uuid4().hex,scope,track_id,field,old[0],None,now()))
            db.execute('DELETE FROM overrides WHERE scope_key=? AND track_id=? AND field=?',(scope,track_id,field))
            return self.edit_state(scope,db=db)

    def override_history(self,scope,db=None):
        """Private audit records, including replaced values and resets."""
        if db is None:
            with self.connection() as connection:return self.override_history(scope,connection)
        return [{**dict(row),'previous':json.loads(row['previous']) if row['previous'] is not None else None,
                 'current':json.loads(row['current']) if row['current'] is not None else None}
                for row in db.execute('SELECT * FROM override_history WHERE scope_key=? ORDER BY created,id',(scope,))]

    def setting(self,name,default=None):
        with self.connection() as db:r=db.execute('SELECT value FROM settings WHERE name=?',(name,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_setting(self,name,value):
        with self.connection() as db:db.execute('INSERT OR REPLACE INTO settings(name,value) VALUES (?,?)',(name,encoded(value)))

    def effective(self,snapshot,overrides=None):
        result=deepcopy(snapshot);count=0
        if overrides is None:overrides=self.overrides(snapshot['scope_key'])
        for track in result['tracks']:
            for field,edit in overrides.get(track['id'],{}).items():
                if comparable(field,baseline(field,track))!=comparable(field,edit['baseline']):raise ValueError('Metadata baseline changed; capture again and review the edit for '+track['id']+' / '+field)
                track[field]=edit['value'];count+=1
                if field=='colour':
                    from track_tags import xml_colour
                    track.update(xml_colour(edit['value']))
                    track['color_basis']='Staged local colour override; source metadata is unchanged'
                if field in track.get('raw_tags',{}):track['raw_tags'][field]=edit['value']
        result['metadata_overrides_applied']=count
        return result
