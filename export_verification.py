"""Read completed exports against expectations frozen from the original inputs.

This reader does not call either writer or trust their validation summaries.
Bookkeeping timestamps and update counters are excluded from semantic checks.
"""
from collections import Counter
from contextlib import closing
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
import ntpath
from pathlib import Path
import re
import shutil
import sqlite3
from urllib.parse import quote, unquote, urlsplit
import zipfile
from user_message import UserMessage, UserText

from lxml import etree

BOOKKEEPING={'created_at','updated_at','rb_local_usn','usn','rb_local_synced','rb_local_deleted'}
# Tables that no planned change touches keep their deletion flags as compared values.
UNCHANGED_BOOKKEEPING=BOOKKEEPING-{'rb_local_deleted'}
NAMED={'artist':('ArtistID','djmdArtist'),'album':('AlbumID','djmdAlbum'),'genre':('GenreID','djmdGenre'),
       'label':('LabelID','djmdLabel'),'composer':('ComposerID','djmdArtist')}
XML_FIELDS={'title':'Name','artist':'Artist','album':'Album','genre':'Genre','year':'Year','rating':'Rating','comment':'Comments','colour':'Colour','label':'Label','composer':'Composer'}
CONTENT_FIELDS={'title':'Title','year':'ReleaseYear','rating':'Rating','comment':'Commnt'}
HOT_NUMBERS=dict(zip((1,2,3,5,*range(6,18)),range(16)))
# Red, Green and Blue verified against rekordbox's own XML (#231), independently of the writer.
# This reader's own copies of the grid rules of #255, kept apart from the engine's merge.
PROOF_KINDS=('identical_bytes','same_file')
GRID_PREFIX='pqtz-timing-v1:'
MAX_CARRIED_TEMPO=100_000
AUTO_LABELS={'cue(auto)','1.1bars'}
RECORDED_TIME=re.compile(r'^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)\s*(Z|[+-]\d{2}:?\d{2})$')
CUE_INDEX_RGB={1:('48','90','255'),5:('80','180','255'),9:('0','224','255'),14:('31','163','146'),
               22:('40','226','20'),36:('255','140','0'),42:('230','40','40'),49:('222','68','207'),
               56:('180','50','255'),60:('170','114','255'),62:('100','115','255')}


def digest(value):
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=lambda b:bytes(b).hex(),separators=(',',':')).encode()).hexdigest()


def node(element):
    return [element.tag,dict(element.attrib),[node(c) for c in element if isinstance(c.tag,str)]]


def reference_path(value):
    """Compare decoded locations independently of the writer's playlist index."""
    from export_references import decoded_path
    try:
        path = decoded_path(value)
    except ValueError:
        return None
    if ntpath.splitdrive(path)[0]:
        return ntpath.normcase(ntpath.normpath(path))
    # A POSIX filename can contain a literal backslash, unlike a Windows path.
    return unquote(urlsplit(value).path) if value.lower().startswith('file:') else value


def expected_native_uri(path):
    """Build the expected authority, drive and path independently of the XML writer."""
    if path:
        drive, tail = ntpath.splitdrive(path)
        if not drive and path.startswith('/'):
            return 'file://localhost' + quote(path, safe='/:')
        tail = tail.replace('\\', '/')
        if re.fullmatch(r'[A-Za-z]:', drive) and tail.startswith('/'):
            return 'file://localhost/' + drive + quote(tail, safe='/:')
        if drive.startswith(('//', '\\\\')) and tail.startswith('/') and len(tail) > 1:
            parts = drive[2:].replace('\\', '/').split('/')
            if (len(parts) == 2 and parts[1] and re.fullmatch(r'[\w.-]+', parts[0])
                    and parts[0].lower() not in ('.', '..', 'localhost')):
                return 'file://' + parts[0] + quote('/' + parts[1] + tail, safe='/')
    raise UserMessage('Independent XML verification found a keeper without a playlist location')


def xml_state(path, transform=None, mapping=None, replacement_location=None):
    with Path(path).open('rb') as stream:
        return xml_stream_state(stream, transform, mapping, replacement_location)


def xml_stream_state(stream, transform, mapping, replacement_location):
    tracks={};playlists=[];declared=None;source_locations={};references=[];children=[];product=None;stray=0;root=None
    location_index = None
    mapping = mapping or {}
    for _,element in etree.iterparse(stream,events=('end',),resolve_entities=False,no_network=True,huge_tree=True):
        parent=element.getparent()
        if parent is not None and parent.getparent() is None:
            children.append(element.tag)
            if element.tag=='PRODUCT':product=node(element)
        if parent is not None and parent.tag=='COLLECTION' and element.tag!='TRACK':stray+=1
        if element.tag=='TRACK' and parent is not None and parent.tag=='COLLECTION':
            identity=element.get('TrackID')
            if not identity or identity in source_locations:raise UserMessage('Independent XML verification found missing or repeated track IDs')
            # Save the original location before applying any planned changes to the track.
            source_locations[identity] = element.get('Location')
            selected=transform(identity,element) if transform else (identity,element)
            if selected:
                identity,element_value=selected
                if identity in tracks:raise ValueError('Independent XML verification found repeated surviving IDs')
                tracks[identity]=digest(node(element_value))
            element.clear()
            while element.getprevious() is not None:del parent[0]
        elif element.tag=='COLLECTION':
            declared=element.get('Entries');element.clear()
        elif element.tag=='PLAYLISTS':
            for reference in element.iter('TRACK'):
                playlist = next(reference.iterancestors('NODE'), None)
                kind = playlist.get('KeyType', '0') if playlist is not None else '0'
                key = reference.get('Key')
                if kind == '0':
                    identity = mapping.get(key, key)
                    if identity != key:
                        reference.set('Key', identity)
                elif kind == '1':
                    if location_index is None:
                        location_index = {}
                        for track_id, uri in source_locations.items():
                            decoded = reference_path(uri)
                            if decoded is not None:
                                location_index.setdefault(decoded, []).append(track_id)
                    matching = location_index.get(reference_path(key), ())
                    if len(matching) != 1:
                        raise UserMessage('Independent XML verification found a missing or ambiguous playlist location')
                    source = matching[0]
                    identity = mapping.get(source, source)
                    if replacement_location:
                        target = replacement_location(source, identity, source_locations)
                        if target is not None:
                            reference.set('Key', target)
                else:
                    raise UserMessage('Independent XML verification found an unsupported playlist key type')
                references.append(identity)
            playlists.append(digest(node(element)));element.clear()
        if element.getparent() is None:
            if element.getroottree().docinfo.doctype:raise ValueError('Independent XML verification rejects DTD declarations')
            root=[element.tag,dict(element.attrib)]
    return {'tracks':tracks,'playlists':playlists,'declared':declared,'source_ids':sorted(source_locations),'references':references,
            'root':root,'children':children,'product':product,'stray':stray}


def planned_document(catalog, state):
    """Freeze the root, its children and PRODUCT that an export of ``state`` consists of.

    The export keeps one PLAYLISTS element per source PLAYLISTS and nothing else
    from the source root. PRODUCT names the rekordbox version recorded at import.
    """
    product=etree.Element('PRODUCT',Name='rekordbox',Version=str(catalog.metadata.get('version','7.2.19')),Company='AlphaTheta')
    state.update(root=['DJ_PLAYLISTS',{'Version':'1.0.0'}],children=['PRODUCT','COLLECTION',*['PLAYLISTS']*len(state['playlists'])],
                 product=node(product),stray=0)


def xml_edits(element, fields):
    for field,value in fields.items():
        attr=XML_FIELDS[field]
        if field=='year' and value is None:element.attrib.pop(attr,None)
        elif field=='colour':element.set(attr,'0x'+value[1:] if value else '')
        else:element.set(attr,str(value*51 if field=='rating' else value))


def input_marks(path, wanted):
    """Colour and type of each input POSITION_MARK of the wanted tracks, by slot, start and end in milliseconds.

    Also returns the wanted tracks' input attributes in document order. The
    first mark at a slot and time counts, as it does on import.
    """
    marks={};attributes={}
    # An early break from lxml's iterator does not always close a file that
    # lxml opened itself. Own the stream so both that path and errors close it.
    with Path(path).open('rb') as source:
        for _,element in etree.iterparse(source,events=('end',),resolve_entities=False,no_network=True,huge_tree=True):
            parent=element.getparent()
            if element.tag=='TRACK' and parent is not None and parent.tag=='COLLECTION':
                identity=element.get('TrackID')
                if identity in wanted:
                    attributes[identity]=dict(element.attrib);found=marks[identity]={}
                    for mark in element.iter('POSITION_MARK'):
                        try:
                            key=(int(mark.get('Num','-1')),round(float(mark.get('Start'))*1000),
                                 round(float(mark.get('End'))*1000) if mark.get('End') is not None else -1)
                        except (TypeError,ValueError):continue
                        found.setdefault(key,{name:mark.get(name) for name in ('Red','Green','Blue','Type') if mark.get(name) is not None})
                element.clear()
                while element.getprevious() is not None:del parent[0]
            elif element.tag=='COLLECTION':break
    return marks,attributes


def input_tempos(path, wanted):
    """The TEMPO entries and AverageBpm of the wanted input tracks, read by this reader (#255)."""
    found={}
    with Path(path).open('rb') as source:
        for _,element in etree.iterparse(source,events=('end',),resolve_entities=False,no_network=True,huge_tree=True):
            parent=element.getparent()
            if element.tag=='TRACK' and parent is not None and parent.tag=='COLLECTION':
                identity=element.get('TrackID')
                if identity in wanted:
                    entries=element.findall('TEMPO')
                    if len(entries)>MAX_CARRIED_TEMPO:
                        raise ValueError("A donor's beat grid in the XML exceeds the size limit")
                    found[identity]=([dict(t.attrib) for t in entries],element.get('AverageBpm'))
                element.clear()
                while element.getprevious() is not None:del parent[0]
            elif element.tag=='COLLECTION':break
    return found


def carried_grids(results):
    """Keepers whose merge result, as the engine planned it, carries a donor's beat grid (#255)."""
    return {keeper:result['grid']['track'] for keeper,result in results.items()
            if result.get('grid',{}).get('track',keeper)!=keeper}


def recorded_time(value):
    """This reader's reading of a recorded time, such as ``2026-12-18 10:00:00.000 +00:00``, else None.

    A date alone or a time without a zone is unknown.
    """
    found=RECORDED_TIME.match(str(value or '').strip())
    if not found:return None
    zone=found.group(3)
    zone='+00:00' if zone=='Z' else zone if ':' in zone else zone[:3]+':'+zone[3:]
    try:return datetime.fromisoformat(found.group(1)+'T'+found.group(2)+zone)
    except ValueError:return None


def _automatic(cue):
    return (cue.get('Comment') or '').strip().casefold() in AUTO_LABELS


def _timing(cue):
    end=cue.get('OutMsec')
    return cue['Kind'],cue.get('InMsec'),end if end is not None and end>=0 else -1


def _chains(catalog, decisions):
    chains={}
    for pair_id,choice in decisions.items():
        if choice.get('action')!='merge':continue
        pair=catalog.pairs[pair_id];keeper=choice['keeper']
        chains.setdefault(keeper,[]).append((pair_id,pair['b'] if keeper==pair['a'] else pair['a'],choice))
    return chains


def planned_grids(catalog, decisions, results):
    """Which donor's beat grid each keeper takes, decided by this reader on its own (#255).

    It reads the staged decisions in order, each one's stored proof, the saved grids, cue times and
    creation times recorded at import, and the cue plan, but never the grid the engine's merge chose.
    A donor gives its grid when it gives the keeper cues, the grids differ by more than 1 ms, its grid
    box is ticked and its proof is of an accepted kind and still the catalog's current one. The
    keeper's own manual cues keep its grid; its automatic cues don't. An earlier donor's cues on
    another grid keep the current grid unless the newest donor wins and this donor is newer than each
    of those donors: by the last cue edit when both record one, otherwise by creation time.
    """
    current=getattr(catalog,'file_proofs',None)
    def grid_of(identity):
        return catalog.tracks[identity].get('grid_sha256') or ''
    def apart(first,second):
        relation=getattr(catalog,'grid_relations',{}).get('~'.join(sorted((first,second))))
        if not grid_of(first).startswith(GRID_PREFIX) or not grid_of(second).startswith(GRID_PREFIX):return False
        return (grid_of(first)!=grid_of(second) or bool(relation)) and (relation or {}).get('kind')!='close'
    def last_edit(identity):
        # Only updated_at of manual native cue rows counts as an edit.
        times=[found for c in catalog.cues.get(identity,()) if c.get('representation')!='xml' and not _automatic(c)
               for found in (recorded_time(c.get('updated_at')),) if found]
        return max(times) if times else None
    def later(first,second):
        a,b=last_edit(first),last_edit(second)
        if not (a and b):a,b=(recorded_time(catalog.tracks[i].get('created_at')) for i in (first,second))
        return bool(a and b and a>b)
    planned={}
    for keeper,chain in _chains(catalog,decisions).items():
        final=results.get(keeper,{}).get('cues',[])
        grid=keeper;earlier=set()
        for pair_id,donor,choice in chain:
            proof=choice.get('file_proof')
            proven=(isinstance(proof,dict) and proof.get('kind') in PROOF_KINDS and isinstance(proof.get('sha256'),str)
                    and (current is None or current.get(pair_id)==proof))
            gives=any(str(c.get('ContentID'))==donor for c in final)
            if gives and proven and choice.get('grid','donor')=='donor' and apart(grid,donor):
                own_times={_timing(c) for c in catalog.cues.get(donor,())}
                others=[c for c in final if str(c.get('ContentID'))!=donor and _timing(c) not in own_times]
                # The keeper's own manual cues, read from the inputs with this reader's own label rule.
                keeper_cues=[c for c in catalog.cues.get(keeper,()) if not _automatic(c) and _timing(c) not in own_times]
                displaced={str(c['ContentID']) for c in others
                           if str(c.get('ContentID')) in earlier and grid_of(str(c['ContentID']))!=grid_of(donor)}
                newer=all(later(donor,source) for source in displaced)
                if not keeper_cues and (not displaced or (choice.get('donor_rule')=='newest' and newer)):
                    grid=donor
            earlier.add(donor)
        if grid!=keeper:planned[keeper]=grid
    return planned


def planned_keeper_cues(catalog, decisions, results, grids):
    """The cue plan of each keeper that takes a donor's grid, without the keeper's own automatic cues.

    Those cues were placed on the keeper's grid. Each gives way to the donor's cue of the same kind,
    which comes with the donor's grid, so the reader expects it gone when the donor has a cue of that
    kind, unless the donor has one at the same slot and time (#255).
    """
    planned={}
    for keeper,chain in _chains(catalog,decisions).items():
        if keeper not in grids:continue
        donors={donor for _,donor,_ in chain}
        given=catalog.cues.get(grids[keeper],())
        times={_timing(c) for c in given};kinds={c['Kind'] for c in given}
        final=results.get(keeper,{}).get('cues',[])
        planned[keeper]=[c for c in final if not (str(c.get('ContentID')) not in donors and _automatic(c)
                                                     and _timing(c) not in times and c['Kind'] in kinds)]
    return planned


def check_cue_plan(catalog, decisions, results, keeper_cues):
    """Check each merged keeper's cue plan against the inputs, with this reader's own label rule (#255).

    Every manual cue the keeper had must still be there, at its slot and times, and every hot cue slot
    that the keeper or one of its donors filled must still be filled.
    """
    for keeper,chain in _chains(catalog,decisions).items():
        planned=keeper_cues.get(keeper,results.get(keeper,{}).get('cues',[]))
        times={_timing(c) for c in planned}
        if any(_timing(c) not in times for c in catalog.cues.get(keeper,()) if not _automatic(c)):
            raise UserMessage('Independent verification failed: the merge plan of track {track} loses a manual cue',track=keeper)
        filled={c['Kind'] for identity in (keeper,*(donor for _,donor,_ in chain)) for c in catalog.cues.get(identity,()) if c['Kind']!=0}
        if filled-{c['Kind'] for c in planned}:
            raise UserMessage('Independent verification failed: the merge plan of track {track} leaves a hot cue slot empty',track=keeper)


def expected_grid(element,entries,bpm):
    """Replace the planned track's TEMPO list and BPM with the donor's."""
    for old in element.findall('TEMPO'):element.remove(old)
    for index,attrs in enumerate(entries):element.insert(index,etree.Element('TEMPO',attrs))
    if bpm is not None:element.set('AverageBpm',bpm)


def xml_cues(element,result,keeper,marks):
    """Expected marks; colour and type come from the input mark at the same slot and time (#205),
    else a confirmed palette index gives the colour (#231)."""
    element.set('Rating',str(result['rating']*51))
    for old in list(element.findall('POSITION_MARK')):element.remove(old)
    for cue in result['cues']:
        end=cue.get('OutMsec');end=end if end is not None and end>=0 else -1
        number=HOT_NUMBERS.get(cue['Kind'],-1);key=(number,cue['InMsec'],end)
        source=next((marks[track][key] for track in (str(cue.get('ContentID')),keeper,*result.get('donors',()))
                     if key in marks.get(track,{})),{})
        loop='4' if end>=0 else '0'
        attrs={'Name':cue.get('Comment') or '', 'Type':source['Type'] if (source.get('Type')=='4')==(end>=0) and source.get('Type') else loop,
               'Start':f"{cue['InMsec']/1000:.3f}",'Num':str(number)}
        if end>=0:attrs['End']=f'{end/1000:.3f}'
        if all(name in source for name in ('Red','Green','Blue')):attrs.update({name:source[name] for name in ('Red','Green','Blue')})
        elif type(cue.get('ColorTableIndex')) is int and cue['ColorTableIndex'] in CUE_INDEX_RGB:
            attrs.update(zip(('Red','Green','Blue'),CUE_INDEX_RGB[cue['ColorTableIndex']]))
        etree.SubElement(element,'POSITION_MARK',**attrs)


# Native columns of a track the XML must carry when it is rebuilt from master.db (#206).
# Kept apart from the writer, so a field the writer drops is still expected here.
TRACK_NAMES={'Composer':('ComposerID','djmdArtist'),'Remixer':('RemixerID','djmdArtist'),'Label':('LabelID','djmdLabel')}
TRACK_NUMBERS={'TrackNumber':'TrackNo','DiscNumber':'DiscNo'}
TRACK_KINDS={1:'MP3 File',3:'MP4 File',4:'M4A File',5:'FLAC File',11:'WAV File',12:'AIFF File'}


def native_track_attributes(db):
    """Return a reader of a rebuilt track's names, colour, numbers and kind; the replaced XML donor fills what master.db lacks."""
    from urllib.parse import unquote
    from track_tags import native_colour,editable_colour
    tables=schema(db)
    names={table:{str(r['ID']):r.get('Name') for r in rows(db,table)} for table in ('djmdArtist','djmdLabel') if table in tables}
    colours={str(r['ID']):r for r in rows(db,'djmdColor')} if 'djmdColor' in tables else None
    def suffix(location):
        name=unquote(str(location or '')).replace('\\','/').split('/')[-1]
        return name.split('.')[-1].lower() if '.' in name else ''
    def read(row,location,donor):
        values={attr:names.get(table,{}).get(str(row.get(column))) if row.get(column) not in (None,'') else None
                for attr,(column,table) in TRACK_NAMES.items()}
        colour=editable_colour(native_colour(row['ColorID'],colours.get(str(row['ColorID'])))) if colours is not None and row.get('ColorID') not in (None,'') else None
        values['Colour']='0x'+colour[1:] if colour else None
        for attr,column in TRACK_NUMBERS.items():
            values[attr]=row.get(column) if isinstance(row.get(column),int) and row.get(column)>0 else None
        values['Kind']=TRACK_KINDS.get(row.get('FileType'))
        for attr in values:
            if not values[attr] and donor and attr in donor and (attr!='Kind' or suffix(donor.get('Location'))==suffix(location)):
                values[attr]=donor[attr]
        return {attr:value for attr,value in values.items() if value is not None}
    return read


def rows(db, table, active=True):
    quoted='"'+table.replace('"','""')+'"'
    columns={r[1] for r in db.execute('PRAGMA table_info('+quoted+')')}
    cursor=db.execute('SELECT * FROM '+quoted+(' WHERE coalesce(rb_local_deleted,0)=0' if active and 'rb_local_deleted' in columns else ''))
    names=[c[0] for c in cursor.description]
    return (dict(zip(names,row)) for row in cursor)


def schema(db):
    return {r[0]:[c[1] for c in db.execute('PRAGMA table_info("'+r[0].replace('"','""')+'")')]
            for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}


def cue_value(cue):
    return {key:cue.get(key) for key in ('ID','Kind','InMsec','OutMsec','Comment','Color')}


class StoredValues:
    """Give planned values the form SQLite stores in a source table.

    A scratch table repeats each source column's declared type and default, so
    a planned row receives the same type affinity and defaults as a written
    one. Integer 1 planned for a VARCHAR column is expected as text '1'. A cue
    restored from the serialized cache takes the declared default of every
    column its cache entry lacks. Only declarations are copied.
    """
    def __init__(self,db):
        self.db=db;self.scratch=sqlite3.connect(':memory:');self.columns={}

    def close(self):
        self.scratch.close()

    @staticmethod
    def quoted(name):
        return '"'+name.replace('"','""')+'"'

    def declare(self,table):
        info=list(self.db.execute('PRAGMA table_info('+self.quoted(table)+')'))
        names=[column[1] for column in info]
        if names:
            try:
                self.scratch.execute('CREATE TABLE '+self.quoted(table)+'('+','.join(
                    self.quoted(name)+' '+(kind or '')+('' if default is None else ' DEFAULT ('+default+')')
                    for _,name,kind,_,default,*_ in info)+')')
                declared=[column[1] for column in self.scratch.execute('PRAGMA table_info('+self.quoted(table)+')')]
            except sqlite3.Error:declared=None
            if declared!=names:raise ValueError('Independent verification cannot reproduce the column declarations of '+table)
        self.columns[table]=names
        return names

    def row(self,table,values):
        """Return every column of one planned row. An undeclared table leaves the values as planned."""
        names=self.columns[table] if table in self.columns else self.declare(table)
        if not names:return dict(values)
        fields=[name for name in names if name in values];target=self.quoted(table)
        try:
            self.scratch.execute('DELETE FROM '+target)
            self.scratch.execute('INSERT INTO '+target+(' ('+','.join(map(self.quoted,fields))+') VALUES ('+','.join('?'*len(fields))+')'
                                                      if fields else ' DEFAULT VALUES'),[values[name] for name in fields])
            stored=self.scratch.execute('SELECT * FROM '+target).fetchone()
        except (sqlite3.Error,OverflowError):
            raise ValueError('Independent verification cannot establish the stored form of a planned '+table+' row') from None
        return dict(zip(names,stored))


def native_state(db, mapping=None, results=None, edits=None, relocations=None):
    """Hash active metadata and relation multisets, preserving playlist order fields."""
    from export_references import decoded_path
    from track_tags import native_colour,editable_colour
    expected=mapping is not None
    mapping=mapping or {};results=results or {};edits=edits or {};relocations=relocations or {}
    tables=schema(db)
    names={table:{str(r['ID']):r.get('Name') for r in rows(db,table)}
           for table in {table for _,table in NAMED.values()} if table in tables}
    keys={str(r['ID']):r.get('ScaleName') for r in rows(db,'djmdKey')} if 'djmdKey' in tables else {}
    colors={str(r['ID']):r for r in rows(db,'djmdColor')} if 'djmdColor' in tables else {}
    uuids={str(r['ID']):r.get('UUID') for r in rows(db,'djmdContent')}
    cue_rows={str(r['ID']):r for r in rows(db,'djmdCue',active=False)} if expected and results and 'djmdCue' in tables else {}
    if expected and results and 'contentCue' in tables:
        for row in rows(db,'contentCue',active=False):
            for cue in json.loads(row.get('Cues') or '[]'):
                cue_rows.setdefault(str(cue.get('ID')),cue)
    selected={};merged={};additions={}
    if expected:
        with closing(StoredValues(db)) as stored:
            for keeper,result in results.items():
                selected[keeper]=[]
                for cue in result['cues']:
                    original=deepcopy(cue_rows.get(str(cue.get('ID')),{}))
                    if not original:raise ValueError('Independent verification cannot establish the original native cue')
                    original.update({k:v for k,v in cue.items() if k in tables.get('djmdCue',[]) and k not in ('ID','UUID','ContentUUID','ContentID','created_at','rb_local_usn','usn')})
                    original.update(ContentID=keeper,rb_local_deleted=0)
                    if 'ContentUUID' in tables.get('djmdCue',[]):original['ContentUUID']=uuids[keeper]
                    selected[keeper].append(stored.row('djmdCue',original))
                merged[keeper]=stored.row('djmdContent',{'Rating':result['rating'],'CueUpdated':1})
            additions=planned_lookups(db,tables,edits,stored)
    checks={};unchanged={};lookups={}
    for table,columns in tables.items():
        if table.startswith('sqlite_'):continue
        if table not in ('djmdContent','djmdCue','djmdPlaylist','contentCue') and table.casefold() != 'hotcuebanklistcue' and not any(k in columns for k in ('ContentID','ContentID1','ContentID2')):
            entries=whole_rows(db,table)
            if table not in LOOKUPS:unchanged[table]=Counter(full for _,full,_ in entries)
            elif expected:
                lookups[table]={'rows':Counter(full for _,full,_ in entries),'ids':sorted({identity for identity,_,_ in entries}),
                                'added':Counter(additions.get(table,[]))}
            else:lookups[table]=entries
            continue
        values=Counter()
        source=list(rows(db,table)) if expected and results and table in ('djmdCue','contentCue') else rows(db,table)
        if expected and results and table=='djmdCue':
            source=[r for r in source if str(r.get('ContentID')) not in mapping and str(r.get('ContentID')) not in results]
            source.extend(c for cues in selected.values() for c in cues)
        if expected and results and table=='contentCue':
            source=[r for r in source if str(r.get('ContentID')) not in mapping and str(r.get('ContentID')) not in results]
            source.extend({'ContentID':keeper,'Cues':json.dumps(cues),'rb_cue_count':len(cues)} for keeper,cues in selected.items())
        for raw in source:
            row=dict(raw);identity=str(row.get('ID'))
            if table=='djmdContent':
                if expected and identity in mapping:continue
                fields=edits.get(identity,{})
                if expected:
                    if identity in results:
                        row['Rating']=merged[identity].get('Rating',results[identity]['rating'])
                        if 'CueUpdated' in row:row['CueUpdated']=merged[identity]['CueUpdated']
                    if identity in relocations:row['FolderPath']=decoded_path(relocations[identity])
                    for field,column in CONTENT_FIELDS.items():
                        if field in fields:row[column]=0 if field=='year' and fields[field] is None else fields[field]
                for field,(column,lookup) in NAMED.items():
                    row['@'+field]=(fields[field] or None) if expected and field in fields else names.get(lookup,{}).get(str(row.get(column)))
                    if field in fields:row.pop(column,None)
                row['@key']=keys.get(str(row.get('KeyID')))
                row['@colour']=fields['colour'] if expected and 'colour' in fields else editable_colour(native_colour(row.get('ColorID'),colors.get(str(row.get('ColorID')))))
                if 'colour' in fields:row.pop('ColorID',None)
            elif table=='contentCue':
                row={'ContentID':str(row.get('ContentID')),'rb_cue_count':row.get('rb_cue_count'),
                     'cues':sorted(digest(cue_value(c)) for c in json.loads(row.get('Cues') or '[]'))}
            elif expected:
                old=str(row.get('ContentID'))
                if old in mapping:
                    if table in ('contentFile','djmdMixerParam'):continue
                    row['ContentID']=mapping[old]
                    if 'ContentUUID' in row:row['ContentUUID']=uuids[mapping[old]]
                for key in ('ContentID1','ContentID2'):
                    if str(row.get(key)) in mapping:row[key]=mapping[str(row[key])]
            ignored=BOOKKEEPING|({'UUID'} if table=='djmdCue' else set())
            values[digest({k:v for k,v in row.items() if k not in ignored})]+=1
        checks[table]=values
    return {'schema':tables,'tables':checks,'unchanged':unchanged,'lookups':lookups}


LOOKUPS={table for _,table in NAMED.values()}
# Planned field values that the native writer may add as lookup rows. Their IDs and UUIDs are generated.
GENERATED=('ID','UUID')


def whole_rows(db, table):
    """Return (ID, row digest, digest without generated identities) for every row, deleted ones included."""
    entries=[]
    for raw in rows(db,table,active=False):
        row=dict(raw)
        # The writer advances only this update counter in the registry.
        if table=='agentRegistry' and row.get('registry_id')=='localUpdateCount':row.pop('int_1',None)
        kept={k:v for k,v in row.items() if k not in UNCHANGED_BOOKKEEPING}
        entries.append((str(row.get('ID')),digest(kept),digest({k:v for k,v in kept.items() if k not in GENERATED}) if table in LOOKUPS else None))
    return entries


def planned_lookups(db, tables, edits, stored):
    """Return digests of the lookup rows that planned named values add.

    A value adds one row to its table when no active row there has exactly that
    name. The row holds the name, is active, is no compilation and takes the
    declared default of every other column.
    """
    additions={}
    for table in sorted(LOOKUPS&tables.keys()):
        wanted={fields[field] for fields in edits.values() for field,(_,lookup) in NAMED.items() if lookup==table and fields.get(field)}
        if not wanted:continue
        existing={r.get('Name') for r in rows(db,table)}
        for name in sorted(wanted-existing):
            row=stored.row(table,{'Name':name,'rb_local_deleted':0,'Compilation':0})
            additions.setdefault(table,[]).append(digest({k:v for k,v in row.items() if k not in UNCHANGED_BOOKKEEPING and k not in GENERATED}))
    return additions


def native_difference(expected, actual):
    """Return why a written database differs from the frozen expectations, or None when it matches."""
    if actual['schema']!=expected['schema']:return 'database schema differs'
    for table,values in expected['tables'].items():
        if actual['tables'].get(table)!=values:return 'metadata, cues or ordered references differ in '+table
    for table,values in expected['unchanged'].items():
        if actual['unchanged'].get(table)!=values:return 'rows that no planned change touches differ in '+table
    for table,plan in expected['lookups'].items():
        remaining=Counter(plan['rows']);added=Counter();identities=[]
        for identity,full,reduced in actual['lookups'].get(table,[]):
            if remaining[full]:remaining[full]-=1
            else:added[reduced]+=1;identities.append(identity)
        if +remaining or added!=plan['added'] or len(set(identities))!=len(identities) or set(identities)&set(plan['ids']):
            return 'original rows or planned additions differ in '+table
    return None


class ExportExpectations:
    def __init__(self,catalog,mapping,results,edits,relocations,kind,folder,grids=None,keeper_cues=None):
        from engine import analysis_dat_index,open_master,restored_grid_beats
        self.folder=Path(folder);self.xml=None;self.native=None
        self.edits=deepcopy(edits);self.original=Path(catalog.metadata['zip_path'])
        source=self.folder/'.verify-source.db'
        try:
            with zipfile.ZipFile(self.original) as archive:
                self.members={r.filename:(r.CRC,r.file_size) for r in archive.infolist()}
                if len(self.members)!=len(archive.infolist()):raise ValueError('Independent verification rejects duplicate archive members')
                with archive.open('master.db') as src,source.open('wb') as dst:shutil.copyfileobj(src,dst,2*1024**2)
                with closing(open_master(source.resolve())) as db:
                    if kind in ('zip','pair'):
                        self.native=native_state(db,mapping,results,edits,relocations)
                        try:manifest=archive.read('contents.xml')
                        except KeyError:
                            # Expectations are frozen before either writer runs, so an incomplete backup is met here first.
                            from file_workflow import NO_CONTENTS
                            raise ValueError(NO_CONTENTS) from None
                        self.contents=etree.fromstring(manifest,etree.XMLParser(resolve_entities=False,no_network=True))
                        count=sum(self.native['tables']['djmdContent'].values())
                        for value in self.contents.iter('VALUE'):
                            if value.get('name')=='CONTENT_NUM':value.set('val',str(count))
                        self.contents=digest(node(self.contents))
                    if kind in ('xml','pair'):
                        wanted={*mapping,*results,*(str(c.get('ContentID')) for r in results.values() for c in r['cues'])}
                        marks,donors=input_marks(Path(catalog.metadata['xml_path']),wanted)
                        index=analysis_dat_index(archive.infolist())
                        # Decided by this reader from the decisions, not taken from the engine's merge result.
                        carried=dict(grids or {})
                        tempos=input_tempos(Path(catalog.metadata['xml_path']),set(carried.values())) if carried else {}
                        grids={}
                        for keeper,giver in carried.items():
                            # The donor's own XML TEMPO list, else the grid of its analysis file with its native BPM.
                            entries,bpm=tempos.get(giver,([],None))
                            if not entries:
                                entries=[{'Inizio':f'{ms/1000:.3f}','Bpm':f'{tempo/100:.2f}','Metro':'4/4','Battito':str(beat)}
                                         for beat,tempo,ms in restored_grid_beats(archive,index,catalog.tracks[giver].get('analysis_path'))]
                                found=db.execute('SELECT BPM FROM djmdContent WHERE ID=?',(giver,)).fetchone()
                                bpm=f'{(found[0] or 0)/100:.2f}' if found else None
                            if not entries:
                                raise UserMessage('The beat grid of track {track} could not be read from the inputs',track=giver)
                            grids[keeper]=(entries,bpm)
                        # A keeper that takes a donor's grid loses its own automatic cues, as this reader plans it.
                        expected={keeper:{**results[keeper],'cues':cues} for keeper,cues in (keeper_cues or {}).items() if keeper in results}
                        def transform(identity,element):
                            keeper=mapping.get(identity,identity)
                            if identity in mapping:return None
                            if keeper in results:xml_cues(element,expected.get(keeper,results[keeper]),keeper,marks)
                            if keeper in grids:expected_grid(element,*grids[keeper])
                            if keeper in relocations:element.set('Location',relocations[keeper])
                            xml_edits(element,edits.get(keeper,{}))
                            return keeper,element
                        def native_location(identity):
                            track = catalog.tracks[identity]
                            return (relocations.get(identity) or track.get('xml_location') or
                                    expected_native_uri(track.get('original_path') or track.get('current_path')))
                        def replacement_location(source, keeper, original):
                            if keeper in relocations:
                                return relocations[keeper]
                            if source == keeper:
                                return None  # Retain the original spelling, including URI escapes.
                            if keeper not in original:
                                return native_location(keeper)
                            if not original[keeper]:
                                raise UserMessage('Independent XML verification found a keeper without a playlist location')
                            return original[keeper]
                        self.xml=xml_state(Path(catalog.metadata['xml_path']),transform,mapping,replacement_location)
                        planned_document(catalog,self.xml)
                        # Missing native keepers and native-only playlist references
                        # are reconstructed from the original database and grids.
                        wanted={mapping.get(i,i) for i in self.xml['source_ids']}|set(self.xml['references'])
                        track_attributes=native_track_attributes(db)
                        for identity in wanted-self.xml['tracks'].keys():
                            if identity not in catalog.tracks:raise ValueError('Independent verification found an unknown playlist reference')
                            cursor=db.execute('''SELECT c.*,a.Name AS Artist,al.Name AS Album,g.Name AS Genre,k.ScaleName AS Tonality
                                FROM djmdContent c LEFT JOIN djmdArtist a ON a.ID=c.ArtistID
                                LEFT JOIN djmdAlbum al ON al.ID=c.AlbumID LEFT JOIN djmdGenre g ON g.ID=c.GenreID
                                LEFT JOIN djmdKey k ON k.ID=c.KeyID WHERE c.ID=?''',(identity,))
                            names=[c[0] for c in cursor.description];row=dict(zip(names,cursor.fetchone()))
                            track=catalog.tracks[identity];location=native_location(identity)
                            attrs={'TrackID':identity,'Name':row['Title'] or '', 'Artist':row['Artist'] or '', 'Album':row['Album'] or '', 'Genre':row['Genre'] or '',
                                   'AverageBpm':f"{(row['BPM'] or 0)/100:.2f}",'Rating':(row['Rating'] or 0)*51,
                                   'DateAdded':(row['StockDate'] or '')[:10],'Location':location,'Comments':row['Commnt'] or '',
                                   'PlayCount':row['DJPlayCount'] or 0,'SampleRate':row['SampleRate'] or 0,'BitRate':row['BitRate'] or 0,'Tonality':row['Tonality'] or ''}
                            for attr,column in (('Size','FileSize'),('TotalTime','Length')):
                                if row[column] is not None:attrs[attr]=row[column]
                            if row.get('ReleaseYear'):attrs['Year']=row['ReleaseYear']
                            # The XML track a native-only keeper replaces is its first donor in the input order.
                            donor=next((donors[i] for i in donors if mapping.get(i)==identity),None)
                            attrs.update(track_attributes(row,location,donor))
                            element=etree.Element('TRACK',{k:str(v) for k,v in attrs.items()})
                            if identity not in grids:
                                for beat,bpm,ms in restored_grid_beats(archive,index,track.get('analysis_path')):
                                    etree.SubElement(element,'TEMPO',Inizio=f'{ms/1000:.3f}',Bpm=f'{bpm/100:.2f}',Metro='4/4',Battito=str(beat))
                            xml_cues(element,expected.get(identity) or results.get(identity,{'cues':catalog.cues[identity],'rating':row['Rating'] or 0}),identity,marks)
                            if identity in grids:expected_grid(element,*grids[identity])
                            xml_edits(element,edits.get(identity,{}));self.xml['tracks'][identity]=digest(node(element))
        finally:source.unlink(missing_ok=True)
        self.expectation_sha256=digest({'xml':self.xml,'native':self.native})

    def check(self,kind,path,progress):
        from engine import open_master
        progress(99,UserText('Independently verifying written {kind}',kind=kind.upper()))
        if kind=='xml':
            actual=xml_state(path)
            if actual['tracks']!=self.xml['tracks']:
                raise ValueError('Independent XML verification failed: track metadata, references, cues or grids differ from the frozen plan')
            if actual['playlists']!=self.xml['playlists'] or actual['references']!=self.xml['references']:
                raise ValueError('Independent XML verification failed: playlist hierarchy, order or references differ')
            if actual['declared']!=str(len(actual['tracks'])):
                raise ValueError('Independent XML verification failed: collection count differs')
            if (actual['root'],actual['children'],actual['stray'])!=(self.xml['root'],self.xml['children'],self.xml['stray']):
                raise ValueError('Independent XML verification failed: the document holds elements outside PRODUCT, COLLECTION tracks and PLAYLISTS')
            if actual['product']!=self.xml['product']:
                raise ValueError('Independent XML verification failed: PRODUCT differs from the planned rekordbox version')
            checks=['track_ids','metadata','file_references','cue_labels_positions_colours','tempo_grids','playlist_hierarchy_and_order','document_root_and_product']
        else:
            target=self.folder/'.verify-readback.db'
            try:
                with zipfile.ZipFile(path) as archive:
                    members={r.filename:(r.CRC,r.file_size) for r in archive.infolist()}
                    if len(members)!=len(archive.infolist()) or members.keys()!=self.members.keys():
                        raise ValueError('Independent ZIP verification failed: archive members differ')
                    if any(members[k]!=v for k,v in self.members.items() if k not in ('master.db','contents.xml')):
                        raise ValueError('Independent ZIP verification failed: an unrelated archive member changed')
                    contents=etree.fromstring(archive.read('contents.xml'),etree.XMLParser(resolve_entities=False,no_network=True))
                    if digest(node(contents))!=self.contents:raise ValueError('Independent ZIP verification failed: contents manifest differs')
                    with archive.open('master.db') as src,target.open('wb') as dst:shutil.copyfileobj(src,dst,2*1024**2)
                with closing(open_master(target.resolve())) as db:actual=native_state(db,edits=self.edits)
                difference=native_difference(self.native,actual)
                if difference:raise ValueError('Independent ZIP verification failed: '+difference)
            finally:target.unlink(missing_ok=True)
            checks=['active_track_ids','metadata','file_references','cue_rows_and_serialized_cues','playlist_hierarchy_and_order','content_relations','unchanged_tables_and_lookup_rows','archive_member_directory']
        return {'status':'passed','basis':'original inputs and frozen review decisions','expectation_sha256':self.expectation_sha256,'checks':checks}


def xml_only_cue_keepers(results):
    """Return the keepers whose staged merge result holds a cue known only from the collection XML."""
    return [keeper for keeper, result in results.items()
            if any(cue.get('representation') == 'xml' for cue in result['cues'])]


def keeper_titles(catalog, keepers, limit):
    """Return one-line titles of the first keepers, or the track ID where no title is recorded."""
    names = []
    for keeper in keepers[:limit]:
        title = catalog.tracks.get(keeper, {}).get('title')
        names.append(' '.join(str(title or keeper).split())[:100] or str(keeper))
    return names


def xml_only_cue_merges(catalog, decisions):
    """Return the staged merges that a native backup export refuses for an XML-only cue.

    ``pairs`` lists the pair IDs in staging order and ``keepers`` the keeper
    tracks that ``require_native_merge_cues`` counts. Both are read from the same
    ``decision_map`` result as that refusal. Every merge into an affected keeper
    is included, so undoing ``pairs`` removes the refusal and never leaves part
    of a keeper's group staged.
    """
    from engine import decision_map
    _, results = decision_map(catalog, decisions)
    keepers = xml_only_cue_keepers(results)
    affected = set(keepers)
    pairs = [pair for pair, choice in decisions.items()
             if choice['action'] == 'merge' and choice['keeper'] in affected]
    return {'pairs': pairs, 'keepers': keepers}


def carried_grid_merges(catalog, decisions):
    """The staged merges whose proof gives a keeper a donor's beat grid, which a native export refuses (#255).

    ``keepers`` are those the engine's plan or this reader's own decision gives a donor's grid, and
    ``pairs`` every staged merge into them that holds a proof, so keeping the keeper's grid in all of
    them lifts the refusal.
    """
    from engine import decision_map
    _, results = decision_map(catalog, decisions)
    keepers = sorted({*carried_grids(results), *planned_grids(catalog, decisions, results)})
    affected = set(keepers)
    pairs = [pair for pair, choice in decisions.items() if choice['action'] == 'merge'
             and choice['keeper'] in affected and choice.get('file_proof') and choice.get('grid') != 'keeper']
    return {'pairs': pairs, 'keepers': keepers}


def require_native_merge_cues(catalog, results, kind):
    """Reject staged cues that lack native seek fields before opening the archive."""
    if kind not in ('pair', 'zip'):
        return
    affected = xml_only_cue_keepers(results)
    if not affected:
        return

    names = keeper_titles(catalog, affected, 3)
    count = len(affected)
    noun = 'track' if count == 1 else 'tracks'
    raise ValueError(
        f'Native backup export cannot write XML-only cues on {count:,} staged keeper {noun} '
        f'({", ".join(names)}). Choose XML only or undo the affected merges.'
    )


def require_native_merge_grids(catalog, results, kind, planned=None):
    """Reject staged merges that carry a donor's beat grid: the native writer does not write analysis files (#255).

    A keeper counts when the engine's plan or this reader's own decision gives it a donor's grid.
    """
    if kind not in ('pair', 'zip'):
        return
    affected = sorted({*carried_grids(results), *(planned or {})})
    if not affected:
        return
    count = len(affected)
    noun = 'track' if count == 1 else 'tracks'
    raise ValueError(
        f"Native backup export cannot carry a donor's beat grid on {count:,} staged keeper {noun} "
        f"({', '.join(keeper_titles(catalog, affected, 3))}). Choose XML only, or stage these merges "
        "keeping the keeper's grid."
    )


def freeze(catalog,decisions,relocations,kind,folder):
    from engine import decision_map
    from metadata_overrides import plan
    mapping,results=decision_map(catalog,deepcopy(decisions))
    require_native_merge_cues(catalog, results, kind)
    grids=planned_grids(catalog, deepcopy(decisions), results)
    require_native_merge_grids(catalog, results, kind, grids)
    keeper_cues=planned_keeper_cues(catalog, deepcopy(decisions), results, grids)
    check_cue_plan(catalog, decisions, results, keeper_cues)
    return ExportExpectations(catalog,deepcopy(mapping),deepcopy(results),deepcopy(plan(catalog,mapping)),deepcopy(relocations),kind,folder,
                              grids,deepcopy(keeper_cues))

