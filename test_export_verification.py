"""Real encrypted exports must survive an independent, source-based reader."""
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,mock
import json
import re
import sqlite3
import zipfile

from lxml import etree

from engine import Catalog,export_xml,parse_xml
from export_verification import StoredValues,input_marks
from file_workflow import prepare_export,list_exports
from native_export import mutable_copy,export_native,rewrite_archive
from test_asset_formats import anlz_file,pqtz_section


class ExportInputLifetimeTests(TestCase):
    def test_input_marks_close_early_and_keep_cues_and_attributes(self):
        with TemporaryDirectory() as tmp:
            source=Path(tmp)/'source.xml'
            source.write_bytes(b'<DJ_PLAYLISTS><COLLECTION>'
                               b'<TRACK TrackID="one" Name="First"><POSITION_MARK Num="4" Start="1.5" Red="17"/></TRACK>'
                               b'</COLLECTION><PLAYLISTS><NODE/></PLAYLISTS></DJ_PLAYLISTS>')
            with mock.patch('export_verification.etree.iterparse', wraps=etree.iterparse) as parse:
                marks,attributes=input_marks(source, {'one'})
            self.assertEqual(marks, {'one':{(4,1500,-1):{'Red':'17'}}})
            self.assertEqual(attributes, {'one':{'TrackID':'one','Name':'First'}})
            self.assertTrue(parse.call_args.args[0].closed)

    def test_input_marks_close_when_parser_fails_before_collection_end(self):
        with TemporaryDirectory() as tmp:
            source=Path(tmp)/'broken.xml'
            source.write_bytes(b'<DJ_PLAYLISTS><COLLECTION><TRACK>')
            with mock.patch('export_verification.etree.iterparse', wraps=etree.iterparse) as parse:
                with self.assertRaises(etree.XMLSyntaxError):
                    input_marks(source, {'one'})
            self.assertTrue(parse.call_args.args[0].closed)


class ExportFixture(TestCase):
    # Compact declarations for most checks. RekordboxDeclarationTests repeats
    # the column types, defaults and indexes of a rekordbox 7 master.db.
    CUE_UPDATED='INTEGER'
    CUE_COLUMNS=''
    SCHEMA=''

    def setUp(self):
        tmp=TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.master=self.root/'original.db';self.backup=self.root/'source.zip';self.xml=self.root/'source.xml'
        with closing(mutable_copy(self.master)) as db:
            db.executescript('''
              CREATE TABLE djmdContent(ID TEXT PRIMARY KEY,UUID TEXT,Title TEXT,ArtistID TEXT,AlbumID TEXT,GenreID TEXT,KeyID TEXT,
                FileSize INTEGER,Length INTEGER,BPM INTEGER,Rating INTEGER,StockDate TEXT,Commnt TEXT,DJPlayCount INTEGER,
                SampleRate INTEGER,BitRate INTEGER,FolderPath TEXT,OrgFolderPath TEXT,ServiceID INTEGER,CueUpdated '''+self.CUE_UPDATED+''',
                rb_local_deleted INTEGER,rb_local_usn INTEGER,rb_local_synced INTEGER,updated_at TEXT,ReleaseYear INTEGER);
              CREATE TABLE agentRegistry(registry_id TEXT,int_1 INTEGER,updated_at TEXT);
              INSERT INTO agentRegistry VALUES('localUpdateCount',0,'old');
              CREATE TABLE djmdArtist(ID TEXT,Name TEXT,UUID TEXT,rb_local_deleted INTEGER,rb_local_usn INTEGER,updated_at TEXT);
              CREATE TABLE djmdAlbum(ID TEXT,Name TEXT,UUID TEXT,rb_local_deleted INTEGER,rb_local_usn INTEGER,updated_at TEXT);
              CREATE TABLE djmdGenre(ID TEXT,Name TEXT,UUID TEXT,rb_local_deleted INTEGER,rb_local_usn INTEGER,updated_at TEXT);
              CREATE TABLE djmdKey(ID TEXT,ScaleName TEXT);
              INSERT INTO djmdArtist VALUES('artist','DJ','artist-uuid',0,0,'old');
              INSERT INTO djmdAlbum VALUES('album','Album','album-uuid',0,0,'old');
              INSERT INTO djmdGenre VALUES('genre','House','genre-uuid',0,0,'old');
              INSERT INTO djmdKey VALUES('key','Am');
              CREATE TABLE djmdCue(ID TEXT,ContentID TEXT,ContentUUID TEXT,UUID TEXT,Kind INTEGER,InMsec INTEGER,OutMsec INTEGER,
                Comment TEXT,Color INTEGER,rb_local_deleted INTEGER,rb_local_usn INTEGER,rb_local_synced INTEGER,updated_at TEXT,created_at TEXT'''+self.CUE_COLUMNS+''');
              CREATE TABLE contentCue(ID TEXT,ContentID TEXT,Cues TEXT,rb_cue_count INTEGER,UUID TEXT,rb_local_deleted INTEGER,
                rb_local_usn INTEGER,updated_at TEXT,created_at TEXT);
              CREATE TABLE djmdPlaylist(ID TEXT,Name TEXT,ParentID TEXT,Seq INTEGER,rb_local_deleted INTEGER);
              INSERT INTO djmdPlaylist VALUES('mix','Night set','root',1,0);
              CREATE TABLE djmdSongPlaylist(ID TEXT,ContentID TEXT,ContentUUID TEXT,PlaylistID TEXT,TrackNo INTEGER,
                rb_local_deleted INTEGER,rb_local_usn INTEGER,rb_local_synced INTEGER,updated_at TEXT);
            '''+self.SCHEMA)
            cues={}
            for identity,n in (('a',1),('b',2)):
                path='D:/Music/'+identity+'.wav'
                db.execute('INSERT INTO djmdContent VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (identity,identity+'-uuid','Song '+identity,'artist','album','genre','key',100,180,12800,4,'2026-01-01','Private '+identity,
                     5,44100,320,path,path,0,0,0,0,1,'old',2000))
                db.execute('''INSERT INTO djmdCue (ID,ContentID,ContentUUID,UUID,Kind,InMsec,OutMsec,Comment,Color,rb_local_deleted,
                    rb_local_usn,rb_local_synced,updated_at,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    ('cue-'+identity,identity,identity+'-uuid','cue-uuid-'+identity,n,n*1000,-1,'Label '+identity,0xFF0000,0,0,1,'old','old'))
                cursor=db.execute('SELECT * FROM djmdCue WHERE ContentID=?',(identity,));cue=dict(zip([c[0] for c in cursor.description],cursor.fetchone()))
                cues[identity]=[cue]
                db.execute('INSERT INTO contentCue VALUES (?,?,?,?,?,?,?,?,?)',('cache-'+identity,identity,json.dumps([cue]),1,'cache-uuid-'+identity,0,0,'old','old'))
            for n,identity in enumerate(('b','a','b'),1):
                db.execute('INSERT INTO djmdSongPlaylist VALUES (?,?,?,?,?,?,?,?,?)',(str(n),identity,identity+'-uuid','mix',n,0,0,1,'old'))
            db.commit()
        self.write_backup()
        self.xml.write_text('''<DJ_PLAYLISTS><PRODUCT Version="7.0"/><COLLECTION Entries="2">
          <TRACK TrackID="a" Name="Song a" Artist="DJ" Genre="House" Year="2000" Rating="204" Location="file://localhost/D:/Music/a.wav">
            <TEMPO Inizio="0.000" Bpm="128.00" Metro="4/4" Battito="1"/><POSITION_MARK Name="Label a" Type="0" Start="1.000" Num="0"/>
          </TRACK><TRACK TrackID="b" Name="Song b" Location="file://localhost/D:/Music/b.wav"/>
          </COLLECTION><PLAYLISTS><NODE Type="0" Name="ROOT" Count="1"><NODE Type="1" Name="Night set" Entries="3">
          <TRACK Key="b"/><TRACK Key="a"/><TRACK Key="b"/></NODE></NODE></PLAYLISTS></DJ_PLAYLISTS>''',encoding='utf-8')
        c=Catalog.__new__(Catalog);c.policy='newest';c.source_cue_conflicts=defaultdict(list);c.cues=cues
        c.tracks={i:{'track_id':i,'title':'Song '+i,'artist':'DJ','rating':4,'october_xml':True,'date_added':'2026-01-01',
                     'last_played':None,'play_count':5,'current_path':'D:/Music/'+i+'.wav','original_path':'D:/Music/'+i+'.wav',
                     'xml_location':'file://localhost/D:/Music/'+i+'.wav','analysis_path':None} for i in ('a','b')}
        c.pairs={'a~b':{'a':'a','b':'b'}}
        c.metadata={'xml_path':str(self.xml),'zip_path':str(self.backup),'version':'7.0','export_target':'windows',
                    'field_overrides':{'a':{'title':'Reviewed title','genre':'Techno','year':2020}}}
        self.catalog=c;self.originals=(self.backup.read_bytes(),self.xml.read_bytes())

    def write_backup(self):
        with zipfile.ZipFile(self.backup,'w') as archive:
            archive.write(self.master,'master.db');archive.writestr('contents.xml','<ROOT><VALUE name="CONTENT_NUM" val="2"/></ROOT>');archive.writestr('artwork/a.jpg',b'original asset')

    def prepare(self,kind='pair',decisions=None,relocations=None,**kwargs):
        return prepare_export(self.catalog,decisions or {},relocations or {},{'id':'synthetic'},self.root/'exports','a'*32,kind,lambda *_:None,**kwargs)


class LocationPlaylistTests(ExportFixture):
    def setUp(self):
        super().setUp()
        self.a = self.catalog.tracks['a']['xml_location']
        self.b = self.catalog.tracks['b']['xml_location']
        tree = etree.parse(str(self.xml))
        root = tree.find('PLAYLISTS/NODE')
        root.set('Count', '2')
        folder = etree.SubElement(root, 'NODE', Name='Nested', Type='0', Count='1')
        by_location = etree.SubElement(folder, 'NODE', Name='By location', Type='1', KeyType='1', Entries='3')
        for key in (self.b, self.a, self.b):
            etree.SubElement(by_location, 'TRACK', Key=key)
        tree.write(str(self.xml))
        self.originals = self.backup.read_bytes(), self.xml.read_bytes()

    def test_paired_export_updates_only_moved_references_and_preserves_spelling(self):
        alternate = 'file:///d:/music/%62.wav'
        tree = etree.parse(str(self.xml))
        tree.find('.//NODE[@KeyType="1"]/TRACK').set('Key', alternate)
        tree.write(str(self.xml))
        original = self.xml.read_bytes()
        moved = 'file://localhost/E:/Live/Mix%20%23%CE%94.wav'
        result = self.prepare('pair', relocations={'a': moved})
        output = Path(result['directory']) / 'edited-collection.xml'
        for validation in result['validation'].values():
            self.assertEqual(validation['independent_verification']['status'], 'passed')
        self.assertEqual(parse_xml(output, lambda *_: None)[1], ['b', 'a', 'b'] * 2)
        self.assertEqual(etree.parse(str(output)).xpath('//PLAYLISTS//TRACK/@Key'),
                         ['b', 'a', 'b', alternate, moved, self.b])
        self.assertEqual((self.backup.read_bytes(), self.xml.read_bytes()), (self.originals[0], original))

    def test_merge_and_move_preserve_repeated_location_and_id_entries(self):
        moved = 'file://localhost/E:/Keeper.wav'
        result = self.prepare('xml', {'a~b': {'action': 'merge', 'keeper': 'a'}}, {'a': moved})
        output = Path(result['directory']) / 'edited-collection.xml'
        self.assertEqual(etree.parse(str(output)).xpath('//PLAYLISTS//TRACK/@Key'), ['a'] * 3 + [moved] * 3)
        self.assertEqual(parse_xml(output, lambda *_: None)[1], ['a'] * 6)
        self.assertEqual((self.backup.read_bytes(), self.xml.read_bytes()), self.originals)

    def test_posix_case_distinct_locations_keep_their_own_ids_in_paired_export(self):
        tree = etree.parse(str(self.xml))
        for identity, name in [('a', 'Mix'), ('b', 'mix')]:
            path = f'/Volumes/Music/{name}.wav'
            uri = 'file://localhost' + path
            tree.find(f"COLLECTION/TRACK[@TrackID='{identity}']").set('Location', uri)
            for item in tree.findall('.//NODE[@KeyType="1"]/TRACK'):
                if item.get('Key') == self.catalog.tracks[identity]['xml_location']:
                    item.set('Key', uri)
            self.catalog.tracks[identity].update(original_path=path, current_path=path, xml_location=uri)
        with closing(mutable_copy(self.master)) as db:
            db.executemany('UPDATE djmdContent SET FolderPath=?, OrgFolderPath=? WHERE ID=?',
                           [(t['current_path'], t['original_path'], i) for i, t in self.catalog.tracks.items()])
            db.commit()
        self.write_backup()
        self.catalog.metadata['export_target'] = 'macos'
        tree.write(str(self.xml))
        result = self.prepare('pair')
        output = Path(result['directory']) / 'edited-collection.xml'
        self.assertEqual(parse_xml(output, lambda *_: None)[1], ['b', 'a', 'b'] * 2)

    def rebuild_native_keeper(self, path, target='windows'):
        tree = etree.parse(str(self.xml))
        collection = tree.find('COLLECTION')
        collection.remove(collection.find("TRACK[@TrackID='b']"))
        collection.set('Entries', '1')
        for item in tree.findall('.//NODE[@KeyType="1"]/TRACK'):
            item.set('Key', self.a)
        tree.write(str(self.xml))
        self.catalog.tracks['b'].update(october_xml=False, xml_location=None, original_path=path, current_path=path)
        with closing(mutable_copy(self.master)) as db:
            db.execute("UPDATE djmdContent SET FolderPath=?, OrgFolderPath=? WHERE ID='b'", (path, path))
            db.commit()
        self.write_backup()
        self.catalog.metadata['export_target'] = target
        originals = self.backup.read_bytes(), self.xml.read_bytes()
        result = self.prepare('xml', {'a~b': {'action': 'merge', 'keeper': 'b'}})
        self.assertEqual((self.backup.read_bytes(), self.xml.read_bytes()), originals)
        output = Path(result['directory']) / 'edited-collection.xml'
        tree = etree.parse(str(output))
        return tree.xpath('//COLLECTION/TRACK/@Location'), tree.xpath('//PLAYLISTS//TRACK/@Key')

    def test_location_donor_can_merge_into_rebuilt_native_only_keeper(self):
        self.assertEqual(self.rebuild_native_keeper('D:/Music/b.wav'), ([self.b], ['b'] * 3 + [self.b] * 3))

    def test_rebuilt_drive_letter_path_preserves_escaped_filename(self):
        uri = 'file://localhost/D:/Music/A%20%23%25.wav'
        self.assertEqual(self.rebuild_native_keeper(r'D:\Music\A #%.wav'), ([uri], ['b'] * 3 + [uri] * 3))

    def test_rebuilt_unc_path_keeps_server_as_uri_authority(self):
        uri = 'file://nas/share/mix.wav'
        self.assertEqual(self.rebuild_native_keeper('//nas/share/mix.wav'), ([uri], ['b'] * 3 + [uri] * 3))

    def test_rebuilt_backslash_unc_path_keeps_server_and_share(self):
        uri = 'file://nas/DJ%20sets/Mix%20%231.wav'
        self.assertEqual(self.rebuild_native_keeper(r'\\nas\DJ sets\Mix #1.wav'), ([uri], ['b'] * 3 + [uri] * 3))

    def test_rebuilt_posix_backslash_remains_part_of_the_filename(self):
        uri = 'file://localhost/Volumes/My%20Drive/A%5CB.wav'
        self.assertEqual(self.rebuild_native_keeper(r'/Volumes/My Drive/A\B.wav', 'macos'),
                         ([uri], ['b'] * 3 + [uri] * 3))

    def test_unc_localhost_cannot_be_silently_rebuilt_as_a_local_path(self):
        with self.assertRaisesRegex(ValueError, 'Independent XML verification.*playlist location'):
            self.rebuild_native_keeper('//localhost/share/mix.wav')
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_reader_refuses_wrong_local_uri_in_both_collection_and_playlist(self):
        # Even internally consistent output must retain the network authority in the input.
        with mock.patch('engine.restored_playlist_uri', return_value='file://localhost/D:/nas/share/mix.wav'):
            with self.assertRaisesRegex(ValueError, 'Independent XML verification failed'):
                self.rebuild_native_keeper('//nas/share/mix.wav')
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_wrapped_location_reference_uses_nearest_playlist_node(self):
        tree = etree.parse(str(self.xml))
        node = tree.find('.//NODE[@KeyType="1"]')
        wrapper = etree.Element('ITEMS')
        node.insert(0, wrapper)
        wrapper.append(node.find('TRACK'))
        tree.write(str(self.xml))
        moved = 'file://localhost/E:/Library/new.wav'
        result = self.prepare('xml', relocations={'b': moved})
        output = Path(result['directory']) / 'edited-collection.xml'
        self.assertEqual(etree.parse(str(output)).xpath('//PLAYLISTS//TRACK/@Key'),
                         ['b', 'a', 'b', moved, self.a, moved])

    def test_location_playlist_before_collection_fails_at_import_and_export(self):
        tree = etree.parse(str(self.xml))
        tree.getroot().append(tree.find('COLLECTION'))
        tree.write(str(self.xml))
        with self.assertRaisesRegex(ValueError, 'playlist location'):
            parse_xml(self.xml, lambda *_: None)
        with self.assertRaisesRegex(ValueError, 'playlist location'):
            export_xml(self.catalog, {}, {}, self.root / 'direct.xml', lambda *_: None)
        with self.assertRaisesRegex(ValueError, 'Independent XML verification.*playlist location'):
            self.prepare('xml')
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_missing_ambiguous_and_unsupported_keys_block_writer_and_reader(self):
        for kind, key in [('1', 'b'), ('1', 'file:///missing.wav'), ('1', self.a), ('9', 'b')]:
            with self.subTest(kind=kind, key=key):
                tree = etree.fromstring(self.originals[1])
                node = tree.find('.//NODE[@KeyType="1"]')
                node.set('KeyType', kind)
                node.find('TRACK').set('Key', key)
                if key == self.a:
                    tree.find("COLLECTION/TRACK[@TrackID='b']").set('Location', self.a)
                self.xml.write_bytes(etree.tostring(tree))
                with self.assertRaisesRegex(ValueError, 'playlist'):
                    export_xml(self.catalog, {}, {}, self.root / 'direct.xml', lambda *_: None)
                with self.assertRaisesRegex(ValueError, 'Independent XML verification.*playlist'):
                    self.prepare('xml')
                self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_ambiguous_destination_blocks_export(self):
        with self.assertRaisesRegex(ValueError, 'playlist'):
            self.prepare('xml', relocations={'a': self.b})
        self.assertEqual(list_exports(self.root / 'exports'), [])

    def test_independent_reader_rejects_wrong_but_resolvable_location_after_write(self):
        def wrong_item(catalog, decisions, relocations, destination, progress):
            result = export_xml(catalog, decisions, relocations, destination, progress)
            tree = etree.parse(str(destination))
            tree.find('.//NODE[@KeyType="1"]/TRACK').set('Key', self.a)
            tree.write(str(destination))
            return result
        with self.assertRaisesRegex(ValueError, 'Independent XML verification failed: playlist'):
            self.prepare('xml', xml_writer=wrong_item)
        self.assertEqual(list_exports(self.root / 'exports'), [])
        self.assertEqual((self.backup.read_bytes(), self.xml.read_bytes()), self.originals)


class IndependentExportTests(ExportFixture):
    def test_both_written_formats_pass_for_real_metadata_and_relocations(self):
        result=self.prepare(relocations={'a':'file://localhost/E:/DJ/a.wav'})
        self.assertEqual(set(result['validation']),{'xml','zip'})
        for value in result['validation'].values():
            self.assertEqual(value['independent_verification']['status'],'passed')
            self.assertEqual(len(value['independent_verification']['expectation_sha256']),64)
        self.assertEqual((self.backup.read_bytes(),self.xml.read_bytes()),self.originals)

    def test_backup_without_contents_manifest_is_refused_before_any_export_work(self):
        from file_workflow import NO_CONTENTS,require_contents
        with zipfile.ZipFile(self.backup,'w') as archive:archive.write(self.master,'master.db')
        originals=(self.backup.read_bytes(),self.xml.read_bytes())
        self.assertIn('contents.xml',NO_CONTENTS)
        # The export request asks this before it starts a job. An import made before the parts
        # were recorded is looked up in the archive; a recorded "present" is used as it is.
        with self.assertRaises(ValueError) as refused:require_contents(self.catalog.metadata)
        self.assertEqual(str(refused.exception),NO_CONTENTS)
        with mock.patch('file_workflow.zipfile.ZipFile',side_effect=AssertionError('archive opened')):
            self.assertFalse(require_contents({'backup_parts':{'contents_xml':True},'zip_path':str(self.backup)}))
        # A recorded "missing" is looked up again (1.3.19 to 1.3.22 recorded it wrongly, #204)
        # and kept when the archive really lacks the manifest or is gone. A backup that is gone is named so.
        for path,message in ((str(self.backup),NO_CONTENTS),
                             (str(self.root/'moved.zip'),'The source ZIP file has moved or is unavailable. Restore its recorded location.')):
            stale={'backup_parts':{'contents_xml':False},'zip_path':path}
            with self.assertRaises(ValueError) as refused:require_contents(stale)
            self.assertEqual((str(refused.exception),stale['backup_parts']['contents_xml']),(message,False))
        # The verifier and the writer say the same if they are reached without that request, and nothing is published.
        for kind in ('pair','zip'):
            with self.assertRaises(ValueError) as refused:self.prepare(kind)
            self.assertEqual(str(refused.exception),NO_CONTENTS)
        from native_export import export_native
        (self.root/'direct').mkdir()
        with self.assertRaises(ValueError) as refused:export_native(self.catalog,{},{},self.root/'direct'/'edited-library.zip',lambda *_:None)
        self.assertEqual(str(refused.exception),NO_CONTENTS)
        self.assertEqual(list_exports(self.root/'exports'),[])
        self.assertEqual(self.prepare('xml')['validation']['independent_verification']['status'],'passed')
        self.assertEqual((self.backup.read_bytes(),self.xml.read_bytes()),originals)

    def test_xml_only_cue_blocks_native_verification_but_survives_xml_export(self):
        original_xml = etree.parse(str(self.xml))
        donor = original_xml.find(".//COLLECTION/TRACK[@TrackID='b']")
        etree.SubElement(donor, 'POSITION_MARK', Name='XML only', Type='0', Start='3.500', Num='2')
        original_xml.write(str(self.xml), encoding='utf-8')
        self.catalog.cues['b'].append({
            'ID': 'xml:b:2:3.500', 'ContentID': 'b', 'Kind': 3, 'InMsec': 3500,
            'OutMsec': -1, 'Comment': 'XML only', 'representation': 'xml',
        })
        originals = (self.backup.read_bytes(), self.xml.read_bytes())
        decisions = {'a~b': {'action': 'merge', 'keeper': 'a'}}

        with mock.patch('export_verification.ExportExpectations',
                        side_effect=AssertionError('native expectations opened the archive')):
            for kind in ('pair', 'zip'):
                with self.subTest(kind=kind), self.assertRaisesRegex(
                    ValueError, r'XML-only cues on 1 staged keeper track \(Song a\).*Choose XML only or undo'
                ):
                    self.prepare(kind, decisions=decisions)
        self.assertEqual(list_exports(self.root / 'exports'), [])

        result = self.prepare('xml', decisions=decisions)
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        exported = etree.parse(str(Path(result['directory']) / 'edited-collection.xml'))
        cue = exported.find(".//COLLECTION/TRACK[@TrackID='a']/POSITION_MARK[@Name='XML only']")
        self.assertIsNotNone(cue)
        self.assertEqual((cue.get('Num'), cue.get('Start')), ('2', '3.500'))
        self.assertEqual((self.backup.read_bytes(), self.xml.read_bytes()), originals)

    def test_merge_cue_labels_and_repeated_playlist_references_pass(self):
        result=self.prepare(decisions={'a~b':{'action':'merge','keeper':'a'}})
        folder=Path(result['directory']);tree=etree.parse(str(folder/'edited-collection.xml'))
        self.assertEqual([e.get('Key') for e in tree.findall('.//PLAYLISTS//TRACK')],['a','a','a'])
        self.assertEqual({e.get('Name') for e in tree.findall('.//POSITION_MARK')},{'Label a','Label b'})
        self.assertEqual((self.backup.read_bytes(),self.xml.read_bytes()),self.originals)

    def remove_b_from_xml(self):
        self.catalog.tracks['b']['october_xml']=False
        tree=etree.parse(str(self.xml));collection=tree.find('COLLECTION');collection.remove(collection.findall('TRACK')[1]);collection.set('Entries','1');tree.write(str(self.xml),encoding='utf-8')

    def attach_grid(self,data,prefix='share'):
        path='/PIONEER/USBANLZ/P001/00000001/ANLZ0000.DAT'
        self.catalog.tracks['b']['analysis_path']=path
        with zipfile.ZipFile(self.backup,'a') as archive:
            archive.writestr(prefix+path,data)

    def test_native_only_playlist_track_is_reconstructed_from_source(self):
        self.remove_b_from_xml()
        result=self.prepare('xml')
        self.assertEqual(result['validation']['playlist_tracks_recovered'],1)
        self.assertEqual(result['validation']['independent_verification']['status'],'passed')

    def test_restored_tempo_uses_effective_milliseconds_and_native_summary_bpm(self):
        self.remove_b_from_xml()
        self.attach_grid(anlz_file(pqtz_section(((3,12495,257),(4,12501,737)),shift=-7)))
        originals=(self.backup.read_bytes(),self.xml.read_bytes())
        result=self.prepare('xml')
        tree=etree.parse(str(Path(result['directory'])/'edited-collection.xml'))
        track=tree.find('.//COLLECTION/TRACK[@TrackID="b"]')
        self.assertEqual(track.get('AverageBpm'),'128.00')
        self.assertEqual([(t.get('Inizio'),t.get('Bpm'),t.get('Battito')) for t in track.findall('TEMPO')],
                         [('0.250','124.95','3'),('0.730','125.01','4')])
        self.assertEqual(result['validation']['independent_verification']['status'],'passed')
        self.assertEqual((self.backup.read_bytes(),self.xml.read_bytes()),originals)

    def test_verification_rejects_restored_tempo_with_header_shift_dropped(self):
        self.remove_b_from_xml()
        self.attach_grid(anlz_file(pqtz_section(((1,12800,257),),shift=-7)))
        def drop_shift(c,d,r,path,p):
            result=export_xml(c,d,r,path,p)
            tree=etree.parse(str(path))
            tree.find('.//COLLECTION/TRACK[@TrackID="b"]/TEMPO').set('Inizio','0.257')
            tree.write(str(path),encoding='utf-8')
            return result
        with self.assertRaisesRegex(ValueError,'Independent XML verification'):
            self.prepare('xml',xml_writer=drop_shift)
        self.assertEqual(list_exports(self.root/'exports'),[])

    def test_beats_before_the_audio_start_are_left_out_of_xml_and_counted(self):
        # #278: rekordbox keeps beats that a negative header shift puts before zero. The XML
        # export leaves those out and says so, instead of refusing the whole grid.
        self.remove_b_from_xml()
        self.attach_grid(anlz_file(pqtz_section(((1,12800,2),(2,12800,471),(3,12800,940)),shift=-7)))
        originals=(self.backup.read_bytes(),self.xml.read_bytes())
        result=self.prepare('xml')
        tree=etree.parse(str(Path(result['directory'])/'edited-collection.xml'))
        track=tree.find('.//COLLECTION/TRACK[@TrackID="b"]')
        self.assertEqual([(t.get('Inizio'),t.get('Battito')) for t in track.findall('TEMPO')],
                         [('0.464','2'),('0.933','3')])
        self.assertEqual(result['validation']['grid_beats_omitted'],{'beats':1,'tracks':['b']})
        self.assertEqual(result['validation']['independent_verification']['status'],'passed')
        self.assertEqual((self.backup.read_bytes(),self.xml.read_bytes()),originals)

    def test_verification_rejects_a_restored_beat_before_the_audio_start(self):
        self.remove_b_from_xml()
        self.attach_grid(anlz_file(pqtz_section(((1,12800,2),(2,12800,471)),shift=-7)))
        def keep_preroll(c,d,r,path,p):
            result=export_xml(c,d,r,path,p)
            tree=etree.parse(str(path))
            first=tree.find('.//COLLECTION/TRACK[@TrackID="b"]/TEMPO')
            first.addprevious(etree.Element('TEMPO',Inizio='-0.005',Bpm='128.00',Metro='4/4',Battito='1'))
            tree.write(str(path),encoding='utf-8')
            return result
        with self.assertRaisesRegex(ValueError,'Independent XML verification'):
            self.prepare('xml',xml_writer=keep_preroll)
        self.assertEqual(list_exports(self.root/'exports'),[])

    def test_ambiguous_archive_dat_stops_restoration(self):
        self.remove_b_from_xml()
        self.attach_grid(anlz_file(pqtz_section(shift=-7)))
        self.attach_grid(anlz_file(pqtz_section()),prefix='other')
        with self.assertRaisesRegex(ValueError,'Multiple analysis DAT'):
            self.prepare('xml')
        self.assertEqual(list_exports(self.root/'exports'),[])

    def test_xml_mutations_after_writer_validation_are_blocked(self):
        mutations={
          'playlist_order':lambda t:t.find('.//PLAYLISTS//TRACK').set('Key','a'),
          'path':lambda t:t.find('.//COLLECTION/TRACK').set('Location','file://localhost/Z:/wrong.wav'),
          'cue_label':lambda t:t.find('.//POSITION_MARK').set('Name','Wrong label'),
          'metadata':lambda t:t.find('.//COLLECTION/TRACK').set('Name','Wrong title'),
          'grid':lambda t:t.find('.//TEMPO').set('Bpm','140.00'),
          'stray_root_track':lambda t:t.getroot().append(etree.Element('TRACK',TrackID='999',Location='file://localhost/C:/evil.mp3')),
          'stray_root_element':lambda t:t.getroot().insert(1,etree.Element('NOTES')),
          'stray_collection_element':lambda t:t.find('COLLECTION').append(etree.Element('NOTES')),
          'product_version':lambda t:t.find('PRODUCT').set('Version','6.0.0'),
          'product_extra':lambda t:t.find('PRODUCT').set('Comment','Changed'),
          'root_version':lambda t:t.getroot().set('Version','9.9.9'),
        }
        for name,mutate in mutations.items():
            with self.subTest(mutation=name):
                def writer(c,d,r,path,p):
                    result=export_xml(c,d,r,path,p);tree=etree.parse(str(path));mutate(tree);tree.write(str(path),encoding='utf-8');return result
                with self.assertRaisesRegex(ValueError,'Independent XML verification failed'):
                    self.prepare('xml',xml_writer=writer)
                self.assertEqual(list_exports(self.root/'exports'),[])
                self.assertEqual(list((self.root/'exports').iterdir()),[])

    def add_unrelated_rows(self):
        """Add tables without a content relation, a second registry entry and an artist named only as a remixer."""
        with closing(mutable_copy(self.master)) as db:
            db.executescript('''
              CREATE TABLE djmdMyTag(ID TEXT,Seq INTEGER,Name TEXT,Attribute INTEGER,ParentID TEXT,UUID TEXT,rb_local_deleted INTEGER,rb_local_usn INTEGER,updated_at TEXT);
              INSERT INTO djmdMyTag VALUES('tag',1,'Warm-up',0,'root','tag-uuid',0,0,'old');
              CREATE TABLE djmdHistory(ID TEXT,Seq INTEGER,Name TEXT,Attribute INTEGER,ParentID TEXT,DateCreated TEXT,UUID TEXT,rb_local_deleted INTEGER,rb_local_usn INTEGER,updated_at TEXT);
              INSERT INTO djmdHistory VALUES('history',1,'2026-01-01',0,'root','2026-01-01','history-uuid',0,0,'old');
              INSERT INTO agentRegistry VALUES('localDatabaseVersion',7,'old');
              INSERT INTO djmdArtist VALUES('remixer','Remixer','remixer-uuid',0,0,'old');
              ALTER TABLE djmdContent ADD COLUMN RemixerID TEXT;
              UPDATE djmdContent SET RemixerID='remixer' WHERE ID='b';''')
            db.commit()
        self.write_backup();self.originals=(self.backup.read_bytes(),self.xml.read_bytes())

    def test_unrelated_tables_and_planned_lookup_rows_pass(self):
        with closing(mutable_copy(self.master)) as db:db.execute('ALTER TABLE djmdContent ADD COLUMN ComposerID TEXT');db.commit()
        self.add_unrelated_rows()
        self.catalog.metadata['field_overrides']['b']={'artist':'New artist','composer':'New artist','genre':'Techno'}
        result=self.prepare(decisions={'a~b':{'action':'merge','keeper':'a'}})
        for value in result['validation'].values():
            self.assertEqual(value['independent_verification']['status'],'passed')
        self.assertIn('unchanged_tables_and_lookup_rows',result['validation']['zip']['independent_verification']['checks'])
        self.assertIn('document_root_and_product',result['validation']['xml']['independent_verification']['checks'])
        target=self.root/'exported.db'
        with zipfile.ZipFile(Path(result['directory'])/'edited-library.zip') as archive:target.write_bytes(archive.read('master.db'))
        with closing(mutable_copy(target)) as db:
            # Techno for a and one shared row for b's artist and composer are the planned additions.
            self.assertEqual(sorted(r[0] for r in db.execute('SELECT Name FROM djmdGenre')),['House','Techno'])
            self.assertEqual(sorted(r[0] for r in db.execute('SELECT Name FROM djmdArtist')),['DJ','New artist','Remixer'])
        self.assertEqual((self.backup.read_bytes(),self.xml.read_bytes()),self.originals)

    def test_native_mutations_after_writer_validation_are_blocked(self):
        self.add_unrelated_rows()
        for sql in ("UPDATE djmdSongPlaylist SET TrackNo=99 WHERE ID='1'",
                    "UPDATE djmdContent SET FolderPath='Z:/wrong.wav' WHERE ID='a'",
                    "UPDATE djmdCue SET Comment='Wrong label' WHERE ID='cue-a'",
                    "UPDATE djmdContent SET Title='Wrong title' WHERE ID='a'",
                    "UPDATE djmdArtist SET Name='Wrong artist'",
                    "UPDATE djmdAlbum SET Name='Wrong album'",
                    "UPDATE djmdGenre SET Name='Wrong genre'",
                    "UPDATE djmdKey SET ScaleName='Wrong key'",
                    "UPDATE contentCue SET Cues='[]' WHERE ContentID='a'",
                    # Tables without a content relation and lookup rows no track names directly (#207).
                    "DELETE FROM djmdMyTag",
                    "UPDATE djmdMyTag SET Name='Corrupt'",
                    "UPDATE djmdHistory SET DateCreated='1999-01-01'",
                    "UPDATE djmdArtist SET Name='Wrong remixer' WHERE ID='remixer'",
                    "UPDATE djmdArtist SET rb_local_deleted=1 WHERE ID='remixer'",
                    "INSERT INTO djmdGenre VALUES('extra','Unplanned','extra-uuid',0,0,'old')",
                    "INSERT INTO djmdGenre SELECT 'twin',Name,'twin-uuid',0,0,'old' FROM djmdGenre WHERE Name='Techno'",
                    "UPDATE djmdGenre SET ID='genre' WHERE Name='Techno'",
                    "UPDATE agentRegistry SET int_1=8 WHERE registry_id='localDatabaseVersion'",
                    "DELETE FROM djmdPlaylist"):
            with self.subTest(sql=sql):
                def writer(c,d,r,path,p):
                    result=export_native(c,d,r,path,p);changed=self.root/'mutated.db'
                    with zipfile.ZipFile(path) as archive:changed.write_bytes(archive.read('master.db'))
                    with closing(mutable_copy(changed)) as db:db.execute(sql);db.commit()
                    rewritten=self.root/'rewritten.zip';rewrite_archive(path,rewritten,{'master.db':changed},lambda *_:None);rewritten.replace(path)
                    return result
                with self.assertRaisesRegex(ValueError,'Independent ZIP verification failed'):
                    self.prepare('zip',native_writer=writer)
                self.assertEqual(list_exports(self.root/'exports'),[])



class RekordboxDeclarationTests(ExportFixture):
    """Merges against the column types, defaults and indexes of a rekordbox 7 master.db."""
    CUE_UPDATED='VARCHAR(255) DEFAULT NULL'
    CUE_COLUMNS=''',InPointSeekInfo VARCHAR(255) DEFAULT NULL,OutPointSeekInfo VARCHAR(255) DEFAULT NULL,
                rb_data_status INTEGER DEFAULT 0,rb_local_data_status INTEGER DEFAULT 0'''
    SCHEMA='''
              CREATE TABLE contentFile(ID VARCHAR(255) PRIMARY KEY,ContentID VARCHAR(255) DEFAULT NULL,Path VARCHAR(255) DEFAULT NULL,
                rb_local_deleted TINYINT(1) DEFAULT 0,rb_local_synced TINYINT(1) DEFAULT 0,rb_local_usn BIGINT DEFAULT NULL,updated_at DATETIME);
              INSERT INTO contentFile VALUES('file-a','a','a.DAT',0,1,0,'old'),('file-b','b','b.DAT',0,1,0,'old');
              CREATE INDEX content_file__content_i_d ON contentFile(ContentID);
              CREATE INDEX content_file_rb_local_deleted ON contentFile(rb_local_deleted);
              CREATE INDEX content_cue__content_i_d ON contentCue(ContentID);
              CREATE INDEX content_cue_rb_local_deleted ON contentCue(rb_local_deleted);
            '''
    MERGE={'a~b':{'action':'merge','keeper':'a'}}
    STATUS=('InPointSeekInfo','OutPointSeekInfo','rb_data_status','rb_local_data_status')

    def keep_cue_only_in_cache(self):
        """Leave b's cue in contentCue alone, without a djmdCue row or the status fields."""
        cue={k:v for k,v in self.catalog.cues['b'][0].items() if k not in self.STATUS}
        with closing(mutable_copy(self.master)) as db:
            db.execute("DELETE FROM djmdCue WHERE ID='cue-b'")
            db.execute("UPDATE contentCue SET Cues=? WHERE ContentID='b'",(json.dumps([cue]),));db.commit()
        self.write_backup()
        self.catalog.cues['b']=[{**cue,'representation':'serialized_only'}]
        self.originals=(self.backup.read_bytes(),self.xml.read_bytes())

    def exported(self,result,sql):
        target=self.root/'exported.db'
        with zipfile.ZipFile(Path(result['directory'])/'edited-library.zip') as archive:target.write_bytes(archive.read('master.db'))
        with closing(mutable_copy(target)) as db:return [tuple(row) for row in db.execute(sql)]

    def assert_both_formats_pass(self,result):
        self.assertEqual(set(result['validation']),{'xml','zip'})
        for value in result['validation'].values():
            self.assertEqual(value['independent_verification']['status'],'passed')
        self.assertEqual((self.backup.read_bytes(),self.xml.read_bytes()),self.originals)

    def test_merge_passes_when_the_cue_counter_is_declared_as_text(self):
        result=self.prepare(decisions=self.MERGE)
        self.assert_both_formats_pass(result)
        self.assertEqual(self.exported(result,"SELECT typeof(CueUpdated),CueUpdated FROM djmdContent WHERE ID='a'"),[('text','1')])

    def test_cue_restored_from_the_serialized_cache_takes_declared_defaults(self):
        self.keep_cue_only_in_cache()
        result=self.prepare(decisions=self.MERGE)
        self.assert_both_formats_pass(result)
        self.assertEqual(self.exported(result,"SELECT ContentID,"+','.join(self.STATUS)+" FROM djmdCue WHERE ID='cue-b'"),[('a',None,None,0,0)])

    def test_changes_to_typed_and_defaulted_columns_are_still_blocked(self):
        self.keep_cue_only_in_cache()
        for sql in ("UPDATE djmdContent SET CueUpdated='7' WHERE ID='a'",
                    "UPDATE djmdCue SET rb_data_status=5 WHERE ID='cue-b'",
                    "UPDATE djmdCue SET InPointSeekInfo='moved' WHERE ID='cue-b'"):
            with self.subTest(sql=sql):
                def writer(c,d,r,path,p):
                    result=export_native(c,d,r,path,p);changed=self.root/'mutated.db'
                    with zipfile.ZipFile(path) as archive:changed.write_bytes(archive.read('master.db'))
                    with closing(mutable_copy(changed)) as db:db.execute(sql);db.commit()
                    rewritten=self.root/'rewritten.zip';rewrite_archive(path,rewritten,{'master.db':changed},lambda *_:None);rewritten.replace(path)
                    return result
                with self.assertRaisesRegex(ValueError,'Independent ZIP verification'):
                    self.prepare('zip',decisions=self.MERGE,native_writer=writer)
                self.assertEqual(list_exports(self.root/'exports'),[])

    def test_merge_lookups_are_driven_by_the_track_index(self):
        """Per-track statements must not search through the low-selectivity deleted flag."""
        statements=[]
        def traced(path):
            db=mutable_copy(path);db.set_trace_callback(statements.append);return db
        with mock.patch('native_export.mutable_copy',traced):
            self.prepare('zip',decisions=self.MERGE)
        lookups=[sql for sql in statements if re.search(r"\bContentID(='| IN \()",sql)]
        self.assertTrue(any('contentFile' in sql for sql in lookups) and any('contentCue' in sql for sql in lookups))
        with closing(mutable_copy(self.master)) as db:
            for sql in lookups:
                plan=' '.join(row[3] for row in db.execute('EXPLAIN QUERY PLAN '+sql))
                self.assertNotIn('(rb_local_deleted=?',plan,sql)


class StoredValuesTests(TestCase):
    def test_planned_rows_take_declared_types_and_defaults(self):
        with closing(sqlite3.connect(':memory:')) as db,closing(StoredValues(db)) as stored:
            db.execute("CREATE TABLE cue(ID VARCHAR(255) PRIMARY KEY,Flag VARCHAR(255) DEFAULT NULL,Status INTEGER DEFAULT 0,Label TEXT DEFAULT 'none',Size INTEGER)")
            self.assertEqual(stored.row('cue',{'ID':'c','Flag':1,'Size':'12','NotAColumn':True}),
                             {'ID':'c','Flag':'1','Status':0,'Label':'none','Size':12})
            self.assertEqual(stored.row('cue',{}),{'ID':None,'Flag':None,'Status':0,'Label':'none','Size':None})
            self.assertEqual(stored.row('absent',{'ID':'c'}),{'ID':'c'})
