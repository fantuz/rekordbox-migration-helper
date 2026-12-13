"""Synthetic rekordbox folders for Library history tests (no real names or paths).

``thirteenth_december`` reproduces, with tiny counts, the pattern measured on a
real library on 2026-12-13: two closing backups, removals received from another
computer before the backups, removals made in an unrecorded morning session, a
burst received at the 16:35 (Zurich) start, one removal made here and one received live.
"""

import os
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

DBID = '4099261264'
LOCAL_DEVICE = 'device-here'
OTHER_DEVICE = 'device-other'

BACKUPS = (
    {
        'name': 'master.backup.20261212.db',
        'close_time': '2026-12-12T21:14:45+00:00',
        'local_update_count': 1107600,
        'last_update_count': 727700,
    },
    {
        'name': 'master.backup.20261213.db',
        'close_time': '2026-12-13T11:39:44+00:00',
        'local_update_count': 1115734,
        'last_update_count': 755237,
    },
)
STARTUP_FILE_TIME = '2026-12-13T15:35:24+00:00'
CAPTURED_AT = '2026-12-13T16:35:00+00:00'


def stamp(text):
    """rekordbox's own text form of a UTC time."""
    value = datetime.fromisoformat(text).astimezone(timezone.utc)
    return value.strftime('%Y-%m-%d %H:%M:%S.') + f'{value.microsecond // 1000:03d} +00:00'


def seconds(text):
    return datetime.fromisoformat(text).timestamp()


# id, title, artist, service, path, removed, rb_local_usn, updated (UTC), usn, expected label
CONTENT = (
    (
        'old',
        'Old Track',
        'Artist O',
        0,
        'D:/music/old.mp3',
        1,
        1000000,
        '2026-11-20T10:00:00+00:00',
        600000,
        ('unknown', 'before_backups'),
    ),
    (
        'r1211',
        'Removed Elsewhere',
        'Artist E',
        0,
        'D:/music/e.mp3',
        1,
        1107700,
        '2026-12-11T14:10:00+00:00',
        700000,
        ('elsewhere', None),
    ),
    (
        'morning1',
        'Morning One',
        'Artist M',
        2,
        '/contents_4099261264/artist m/a/one(2).mp3',
        1,
        1115438,
        '2026-12-13T10:07:00+00:00',
        728000,
        ('unknown', 'start_not_recorded'),
    ),
    (
        'morning2',
        'Morning Two',
        'Artist M',
        2,
        '/contents_4099261264/artist m/a/two(2).mp3',
        1,
        1115600,
        '2026-12-13T10:43:00+00:00',
        740000,
        ('unknown', 'start_not_recorded'),
    ),
    (
        'morning3',
        'Morning Three',
        'Artist M',
        0,
        'C:/Users/here/Music/three.mp3',
        1,
        1115707,
        '2026-12-13T11:19:00+00:00',
        751000,
        ('unknown', 'start_not_recorded'),
    ),
    (
        'burst1',
        'Burst One',
        'Artist B',
        2,
        '/contents_4099261264/artist b/b/one(3).mp3',
        1,
        1115739,
        '2026-12-13T12:15:00+00:00',
        755703,
        ('elsewhere', None),
    ),
    (
        'burst2',
        'Burst Two',
        'Artist B',
        0,
        'C:/Users/there/Music/two.mp3',
        1,
        1115740,
        '2026-12-13T12:37:00+00:00',
        760000,
        ('elsewhere', None),
    ),
    (
        'burst3',
        'Burst Three',
        'Artist B',
        2,
        '/contents_4099261264/artist b/b/three(3).mp3',
        1,
        1115741,
        '2026-12-13T12:51:00+00:00',
        765000,
        ('elsewhere', None),
    ),
    (
        'burst4',
        'Burst Four',
        'Artist B',
        0,
        'E:/music/four.mp3',
        1,
        1115742,
        '2026-12-13T14:22:00+00:00',
        767662,
        ('elsewhere', None),
    ),
    (
        'local',
        'Edited Here',
        'Artist H',
        0,
        'C:/Users/here/Music/edited.mp3',
        0,
        1116100,
        '2026-12-13T15:35:00+00:00',
        768000,
        ('here', None),
    ),
    (
        'raw',
        'Wrong File',
        'Artist R',
        2,
        '/contents_4099261264/other artist/x/other song(2).mp3',
        1,
        1121118,
        '2026-12-13T15:57:15+00:00',
        769041,
        ('here', None),
    ),
    (
        'live',
        'Received Live',
        'Artist L',
        2,
        '/contents_4099261264/artist l/l/live.mp3',
        1,
        1121200,
        '2026-12-13T15:40:00+00:00',
        769042,
        ('elsewhere', None),
    ),
    (
        'keep_raw',
        'Wrong File',
        'Artist R',
        0,
        'C:/Users/here/Music/Artist R - Wrong File.mp3',
        0,
        1100000,
        '2026-10-12T20:34:25+00:00',
        650000,
        ('unknown', 'before_backups'),
    ),
)


def _database(path, rows, registry, dbid=DBID, credentials=True):
    db = sqlite3.connect(path)
    db.executescript('''
        CREATE TABLE djmdProperty(DBID TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE agentRegistry(registry_id TEXT PRIMARY KEY, id_1 TEXT, id_2 TEXT, int_1 INTEGER, int_2 INTEGER,
            str_1 TEXT, str_2 TEXT, date_1 TEXT, date_2 TEXT, text_1 TEXT, text_2 TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE djmdArtist(ID TEXT PRIMARY KEY, Name TEXT, rb_local_deleted INTEGER DEFAULT 0, usn INTEGER,
            rb_local_usn INTEGER, created_at TEXT, updated_at TEXT);
        CREATE TABLE djmdContent(ID TEXT PRIMARY KEY, Title TEXT, ArtistID TEXT, ServiceID INTEGER, FolderPath TEXT,
            OrgFolderPath TEXT, FileNameL TEXT, FileSize INTEGER, Length INTEGER, Rating INTEGER, DeviceID TEXT,
            rb_local_deleted INTEGER, usn INTEGER, rb_local_usn INTEGER, created_at TEXT, updated_at TEXT);
        CREATE TABLE djmdPlaylist(ID TEXT PRIMARY KEY, Name TEXT, Attribute INTEGER, ParentID TEXT,
            rb_local_deleted INTEGER, usn INTEGER, rb_local_usn INTEGER, created_at TEXT, updated_at TEXT);
        CREATE TABLE djmdSongPlaylist(ID TEXT PRIMARY KEY, PlaylistID TEXT, ContentID TEXT, TrackNo INTEGER,
            rb_local_deleted INTEGER, usn INTEGER, rb_local_usn INTEGER, created_at TEXT, updated_at TEXT);
    ''')
    db.execute(
        'INSERT INTO djmdProperty VALUES (?,?,?)',
        (dbid, stamp('2023-12-14T10:00:00+00:00'), stamp('2023-12-14T10:00:00+00:00')),
    )
    for name, (number, date) in registry.items():
        db.execute('INSERT INTO agentRegistry(registry_id,int_1,date_1) VALUES (?,?,?)', (name, number, date))
    if credentials:
        db.execute("INSERT INTO agentRegistry(registry_id,str_1,text_1) VALUES ('agentCredentials','SECRET','SECRET')")
    artists = {}
    for row in rows:
        artist = artists.setdefault(row[2], 'a' + str(len(artists) + 1))
        name = os.path.basename(row[4])
        db.execute(
            'INSERT INTO djmdContent VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (
                row[0],
                row[1],
                artist,
                row[3],
                row[4],
                None,
                name,
                10_000_000,
                300,
                5 if row[0] == 'raw' else 0,
                LOCAL_DEVICE,
                row[5],
                row[8],
                row[6],
                stamp('2024-02-12T10:00:00+00:00'),
                stamp(row[7]),
            ),
        )
    for name, identity in artists.items():
        db.execute(
            'INSERT INTO djmdArtist VALUES (?,?,0,?,?,?,?)',
            (identity, name, 1, 1, stamp('2023-12-14T10:00:00+00:00'), stamp('2023-12-14T10:00:00+00:00')),
        )
    db.commit()
    db.close()


def thirteenth_december(folder, *, with_backups=True, with_sync=True):
    """Write master.db (+ backups and the start-up file) into ``folder``; return the expectations."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    registry = (
        {
            'lastUpdateCount': (769046, None),
            'localUpdateCount': (1130400, None),
            'lastSyncTime': (None, stamp('2026-12-13T15:35:41+00:00')),
        }
        if with_sync
        else {}
    )
    _database(folder / 'master.db', CONTENT, registry, credentials=with_sync)
    if with_backups:
        for facts in BACKUPS:
            path = folder / facts['name']
            limit = facts['local_update_count']
            # A backup holds the rows as they were last written before its close.
            rows = [row for row in CONTENT if row[6] <= limit]
            _database(
                path,
                rows,
                {
                    'lastUpdateCount': (facts['last_update_count'], None),
                    'localUpdateCount': (facts['local_update_count'], None),
                },
            )
            os.utime(path, (seconds(facts['close_time']), seconds(facts['close_time'])))
    startup = folder / 'automixPlaylist6.xml'
    startup.write_text('<automix/>', encoding='utf-8')
    os.utime(startup, (seconds(STARTUP_FILE_TIME), seconds(STARTUP_FILE_TIME)))
    return {
        'labels': {row[0]: row[9] for row in CONTENT if row[5]},
        'backups': [dict(facts) for facts in BACKUPS] if with_backups else [],
        'startup': STARTUP_FILE_TIME,
        'captured_at': CAPTURED_AT,
    }
