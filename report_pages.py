"""Pages, counts and downloads of saved Library lab reports.

A page reads only the rows it shows. Counts come from facets stored with the report.
A report saved before facets existed gets them the first time it is read.
Every answer is the same as reading all rows, sorting them in Python and taking a slice.
"""

from collections import Counter
from contextlib import closing
import json
import sqlite3
from uuid import uuid4

from report_limits import REPORT_MAX_OFFSET, REPORT_PAGE_SIZE
from stems_formats import REPORT_FILTERS

SEVERITIES = ('info', 'review', 'error')
VALIDATIONS = ('recognized', 'corrupt', 'unsupported', 'not_checked')
SORTS = ('section', 'severity', 'validation', 'title', 'artist', 'detail', 'track_id', *REPORT_FILTERS)
FACETS_VERSION = 1
# A download is sent in pieces of about this many characters.
PIECE = 64 * 1024
# Stored rows are parsed and written in groups of about this many characters. One call for a group
# is about a quarter faster than one call per row, and a group stays small.
GROUP = 16 * 1024
ROW_TEXT = json.JSONEncoder(ensure_ascii=False, indent=2)
# One json_extract with several paths parses a payload once and returns one JSON array.
FACET_PATHS = ('$.validation', *('$.' + field for field in REPORT_FILTERS))
SECTION_GROUPS = 'SELECT section,count(*) AS count FROM report_rows WHERE report_id=? GROUP BY section'
VALIDATION_GROUPS = (
    "SELECT json_extract(payload,'$.validation') AS validation,count(*) AS count FROM report_rows "
    "WHERE report_id=? AND json_extract(payload,'$.validation') IS NOT NULL GROUP BY validation"
)


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def sort_key(pair, ascending):
    """The key result_order.ordered gives a row value, in SQLite's order.

    pair is json_extract(payload,path,path): the JSON array '[X,X]' that holds the value's text X twice.
    It works on every SQLite with JSON1; the -> operator, which gives X alone, needs SQLite 3.38.
    A missing or empty value sorts last in both directions. SQLite puts a BLOB after all text,
    and NULL before everything, so it becomes a BLOB in ascending order and NULL in descending order.
    """
    if pair is None:
        key = ''
    else:
        half = (len(pair) - 3) // 2
        text = pair[1 : 1 + half]
        if text[:1] == '"' and '\\' not in text and pair[1 + half : 2 + half] == ',':
            key = text[1:-1].casefold()
        else:
            value = json.loads(pair)[0]
            key = '' if value is None else str(value).casefold()
    if key:
        return key
    return b'' if ascending else None


def sorted_by(field, direction, where, mirrored=False):
    """SQL and leading parameters for rows in result_order.ordered order, without NULLS LAST (SQLite 3.30)."""
    order = direction.upper()
    if mirrored:
        order = 'ASC' if order == 'DESC' else 'DESC'
    sql = (
        'report_sort_key(json_extract(payload,?,?),?) AS k FROM report_rows WHERE '
        + where
        + ' ORDER BY k '
        + order
        + (', ordinal DESC' if mirrored else ', ordinal')
    )
    path = '$.' + field
    return sql, (path, path, direction == 'asc')


def open_reader(path, **options):
    db = sqlite3.connect(path, timeout=30, **options)
    db.row_factory = sqlite3.Row
    db.create_function('report_sort_key', 2, sort_key, deterministic=True)
    return db


def text_groups(counts, name):
    """Counts in SQLite's BINARY order, which is Python's order for text; a missing value comes first."""
    ordered = sorted(counts.items(), key=lambda item: (item[0] is not None, item[0] or ''))
    return [{name: value, 'count': count} for value, count in ordered]


def sql_groups(db, sql, identity, name):
    return [{name: row[0], 'count': row[1]} for row in db.execute(sql, (identity,))]


def facets_document(rows, sections, severities, validations, filters):
    return {
        'version': FACETS_VERSION,
        'rows': rows,
        'sections': sections,
        'severities': {value: severities.get(value, 0) for value in SEVERITIES},
        'validations': validations,
        'filter_facets': {
            field: [{'value': value, 'count': count} for value, count in sorted(filters[field].items())]
            for field in REPORT_FILTERS
        },
    }


class FacetTally:
    """Counts of one report, gathered while its rows are written."""

    def __init__(self):
        self.rows = 0
        self.sections = Counter()
        self.severities = Counter()
        self.validations = Counter()
        self.filters = {field: Counter() for field in REPORT_FILTERS}
        # SQLite keeps a section or validation that is not text in its own form. SQLite then counts those.
        self.text_only = True

    def add(self, row):
        self.rows += 1
        section = row.get('section', 'info')
        if section is None or isinstance(section, str):
            self.sections[section] += 1
        else:
            self.text_only = False
        severity = row.get('severity', 'info')
        if isinstance(severity, str) and severity in SEVERITIES:
            self.severities[severity] += 1
        validation = row.get('validation')
        if isinstance(validation, str):
            self.validations[validation] += 1
        elif validation is not None:
            self.text_only = False
        for field, choices in REPORT_FILTERS.items():
            value = row.get(field)
            if isinstance(value, str) and value in choices:
                self.filters[field][value] += 1

    def document(self, db, identity):
        """Called inside the transaction that wrote the rows."""
        if self.text_only:
            sections = text_groups(self.sections, 'section')
            validations = text_groups(self.validations, 'validation')
        else:
            sections = sql_groups(db, SECTION_GROUPS, identity, 'section')
            validations = sql_groups(db, VALIDATION_GROUPS, identity, 'validation')
        return facets_document(self.rows, sections, self.severities, validations, self.filters)


def compute_facets(db, identity):
    """Facets of a report saved without them, in one pass over its rows."""
    rows = 0
    sections = Counter()
    severities = Counter()
    validations = Counter()
    filters = {field: Counter() for field in REPORT_FILTERS}
    choices = list(REPORT_FILTERS.items())
    text_only = True
    cursor = db.cursor()
    cursor.row_factory = None
    paths = ','.join('?' for _ in FACET_PATHS)
    sql = 'SELECT section,severity,json_extract(payload,' + paths + ') FROM report_rows WHERE report_id=?'
    for section, severity, values in cursor.execute(sql, (*FACET_PATHS, identity)):
        rows += 1
        # The section and severity columns hold text or NULL.
        sections[section] += 1
        if severity in SEVERITIES:
            severities[severity] += 1
        validation, *values = json.loads(values)
        if isinstance(validation, str):
            validations[validation] += 1
        elif validation is not None:
            text_only = False
        for (field, allowed), value in zip(choices, values):
            if isinstance(value, str) and value in allowed:
                filters[field][value] += 1
    validations = (
        text_groups(validations, 'validation')
        if text_only
        else sql_groups(db, VALIDATION_GROUPS, identity, 'validation')
    )
    return facets_document(rows, text_groups(sections, 'section'), severities, validations, filters)


def keep_facets(path, identity, facets):
    """Store facets computed for an earlier report. A busy or read-only database leaves them for a later reading."""
    try:
        with closing(sqlite3.connect(path, timeout=0.2)) as db, db:
            db.execute(
                'INSERT OR REPLACE INTO report_facets(report_id,facets) SELECT ?,? WHERE EXISTS (SELECT 1 FROM reports WHERE id=?)',
                (identity, compact(facets), identity),
            )
    except sqlite3.OperationalError:
        pass


def load_facets(db, path, identity):
    row = db.execute('SELECT facets FROM report_facets WHERE report_id=?', (identity,)).fetchone()
    if row:
        facets = json.loads(row[0])
        if facets.get('version') == FACETS_VERSION:
            return facets
    facets = compute_facets(db, identity)
    keep_facets(path, identity, facets)
    return facets


def read_request(args):
    """Validate a report request in the order the earlier reading did."""
    severity = args.get('severity', '')
    validation = args.get('validation', '')
    if severity not in ('', *SEVERITIES):
        raise ValueError('Choose a supported finding severity')
    if validation not in ('', *VALIDATIONS):
        raise ValueError('Choose a supported validation state')
    filters = {field: args.get(field, '') for field in REPORT_FILTERS}
    for field, value in filters.items():
        if value not in ('', *REPORT_FILTERS[field]):
            raise ValueError('Choose a supported STEMS filter value')
    return {
        'section': args.get('section', ''),
        'query': args.get('q', ''),
        'severity': severity,
        'validation': validation,
        'filters': filters,
    }


def read_order(args):
    sort = args.get('sort', '')
    direction = args.get('direction', 'asc')
    if sort not in ('', *SORTS) or direction not in ('asc', 'desc'):
        raise ValueError('Choose a supported collection sort')
    try:
        offset = max(0, int(args.get('offset', 0)))
    except (TypeError, ValueError, OverflowError):
        raise ValueError('Choose a valid page offset') from None
    if offset > REPORT_MAX_OFFSET:
        raise ValueError('Choose a valid page offset')
    return sort, direction, offset


def selection(identity, request):
    where = 'report_id=?'
    params = [identity]
    if request['section']:
        where += ' AND section=?'
        params.append(request['section'])
    if request['severity']:
        where += ' AND severity=?'
        params.append(request['severity'])
    if request['validation']:
        where += " AND json_extract(payload,'$.validation')=?"
        params.append(request['validation'])
    for field, value in request['filters'].items():
        if value:
            where += ' AND json_extract(payload,?)=?'
            params.extend(('$.' + field, value))
    if request['query']:
        where += ' AND instr(search_text,?)>0'
        params.append(request['query'].casefold())
    return where, params


def matching(db, facets, request, where, params):
    """How many rows match. One filter without a search is read from the facets."""
    used = [
        (name, value)
        for name, value in (
            ('section', request['section']),
            ('severity', request['severity']),
            ('validation', request['validation']),
            *request['filters'].items(),
        )
        if value
    ]
    if request['query'] or len(used) > 1:
        return db.execute('SELECT count(*) FROM report_rows WHERE ' + where, params).fetchone()[0]
    if not used:
        return facets['rows']
    name, value = used[0]
    if name == 'severity':
        return facets['severities'][value]
    if name == 'section':
        groups, key = facets['sections'], 'section'
    elif name == 'validation':
        groups, key = facets['validations'], 'validation'
    else:
        groups, key = facets['filter_facets'][name], 'value'
    return next((group['count'] for group in groups if group[key] == value), 0)


def page_rows(db, identity, request, where, params, total, sort, direction, offset):
    count = min(REPORT_PAGE_SIZE, total - offset)
    if count <= 0:
        return []
    # A page in the second half is read from the end, so no page passes over more than half the rows.
    mirrored = offset + count > total - offset
    skip = total - offset - count if mirrored else offset
    if sort:
        sql, leading = sorted_by(sort, direction, where, mirrored)
        found = [
            row[0]
            for row in db.execute('SELECT ordinal,' + sql + ' LIMIT ? OFFSET ?', (*leading, *params, count, skip))
        ]
        if mirrored:
            found.reverse()
        marks = ','.join('?' for _ in found)
        payloads = dict(
            db.execute(
                'SELECT ordinal,payload FROM report_rows WHERE report_id=? AND ordinal IN (' + marks + ')',
                (identity, *found),
            ).fetchall()
        )
        return [json.loads(payloads[ordinal]) for ordinal in found]
    if where == 'report_id=?':
        first, last = db.execute(
            'SELECT min(ordinal),max(ordinal) FROM report_rows WHERE report_id=?', (identity,)
        ).fetchone()
        if first == 0 and last == total - 1:
            rows = db.execute(
                'SELECT payload FROM report_rows WHERE report_id=? AND ordinal>=? AND ordinal<? ORDER BY ordinal',
                (identity, offset, offset + count),
            )
            return [json.loads(row[0]) for row in rows]
    order = ' ORDER BY ordinal DESC' if mirrored else ' ORDER BY ordinal'
    rows = [
        json.loads(row[0])
        for row in db.execute(
            'SELECT payload FROM report_rows WHERE ' + where + order + ' LIMIT ? OFFSET ?', (*params, count, skip)
        )
    ]
    if mirrored:
        rows.reverse()
    return rows


def read_report(db, path, identity, args):
    """The head of a report request: everything except the rows, in the earlier key order."""
    request = read_request(args)
    report = db.execute('SELECT * FROM reports WHERE id=?', (identity,)).fetchone()
    if not report:
        raise ValueError('Report not found')
    sort, direction, offset = read_order(args)
    facets = load_facets(db, path, identity)
    where, params = selection(identity, request)
    total = matching(db, facets, request, where, params)
    head = {
        **dict(report),
        'summary': json.loads(report['summary']),
        'sources': json.loads(report['sources']),
        'rows': None,
        'total': total,
        'offset': offset,
        'sections': facets['sections'],
        'validations': facets['validations'],
        'severity': request['severity'],
        'validation': request['validation'],
        'filter_facets': facets['filter_facets'],
        'filters': request['filters'],
        'sort': sort,
        'direction': direction,
        'sort_scope': 'collection',
        'file_status_basis': 'Last saved File health scan; unchecked tracks sort last',
    }
    return head, request, where, params


def report_page(path, identity, args):
    with closing(open_reader(path)) as db:
        db.execute('BEGIN')
        head, request, where, params = read_report(db, path, identity, args)
        head['rows'] = page_rows(
            db, identity, request, where, params, head['total'], head['sort'], head['direction'], head['offset']
        )
        return head


def report_download(path, identity, args):
    """The whole matching report as the earlier download wrote it, in pieces.

    Returns the open connection, which the caller closes when the response ends, and the pieces.
    """
    db = open_reader(path, check_same_thread=False)
    try:
        db.execute('BEGIN')
        head, _request, where, params = read_report(db, path, identity, args)
    except BaseException:
        db.close()
        raise
    while True:
        marker = uuid4().hex
        text = json.dumps({**head, 'rows': marker}, ensure_ascii=False, indent=2)
        parts = text.split('"' + marker + '"')
        if len(parts) == 2:
            break
    before, after = parts
    if head['sort']:
        sql, leading = sorted_by(head['sort'], head['direction'], where)
        sql = 'SELECT payload,' + sql
        params = (*leading, *params)
    else:
        sql = 'SELECT payload FROM report_rows WHERE ' + where + ' ORDER BY ordinal'

    def pieces():
        try:
            cursor = db.cursor()
            cursor.row_factory = None
            buffer = [before]
            size = len(before)
            separator = '[\n'
            group = []
            grouped = 0
            for payload, *_key in cursor.execute(sql, params):
                group.append(payload)
                grouped += len(payload)
                if grouped >= GROUP:
                    text = indented_rows(group)
                    buffer += (separator, text)
                    separator = ',\n'
                    size += len(text)
                    group = []
                    grouped = 0
                    if size >= PIECE:
                        yield ''.join(buffer).encode()
                        buffer = []
                        size = 0
            if group:
                buffer += (separator, indented_rows(group))
                separator = ',\n'
            buffer.append('[]' if separator == '[\n' else '\n  ]')
            buffer.append(after)
            yield ''.join(buffer).encode()
        finally:
            db.close()

    return db, pieces()


def indented_rows(payloads):
    """Stored rows as the earlier download wrote them inside "rows", without the brackets around them."""
    text = ROW_TEXT.encode(json.loads('[' + ','.join(payloads) + ']'))
    # The list is written as '[\n  {...},\n  {...}\n]'. In the download its rows sit one level deeper.
    return '  ' + text[2:-2].replace('\n', '\n  ')
