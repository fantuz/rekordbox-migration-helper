"""XML export keeps cue colours and track tags of merge keepers (#205, #206).

The fixture is the encrypted synthetic library of ``ExportFixture``. Every
writer mutation below must be caught by the independent reader.
"""

from contextlib import closing
from pathlib import Path

from lxml import etree

from engine import export_xml, parse_xml
from file_workflow import list_exports
from native_export import mutable_copy
from test_export_verification import ExportFixture

# Keeper a: eight coloured hot cues. Slots 0 to 5 have native rows with these
# Color values (None: the column is empty); slots 6 and 7 exist only in the XML.
NATIVE_COLOURS = (0xFF0000, -1, 1, 3, 8, None)
KEEPER_RGB = [
    (230, 40, 40),
    (40, 230, 40),
    (40, 40, 230),
    (200, 200, 0),
    (0, 200, 200),
    (200, 0, 200),
    (10, 120, 250),
    (250, 120, 10),
]
HOT_KINDS = (1, 2, 3, 5, 6, 7, 8, 9)
DONOR_RGB = (12, 34, 56)


def mark(parent, name, number, start, rgb=None, **extra):
    attrs = {'Name': name, 'Type': '0', 'Start': f'{start / 1000:.3f}', 'Num': str(number), **extra}
    if rgb:
        attrs.update(zip(('Red', 'Green', 'Blue'), map(str, rgb)))
    return etree.SubElement(parent, 'POSITION_MARK', attrs)


class FixtureEdits(ExportFixture):
    def edit_master(self, *statements):
        with closing(mutable_copy(self.master)) as db:
            for sql, values in statements:
                db.execute(sql, values)
            db.commit()
        self.write_backup()

    def native_cues(self, identity):
        with closing(mutable_copy(self.master)) as db:
            cursor = db.execute('SELECT * FROM djmdCue WHERE ContentID=? ORDER BY InMsec', (identity,))
            names = [c[0] for c in cursor.description]
            return [{**dict(zip(names, row)), 'representation': 'native'} for row in cursor]

    def rewrite_xml(self, edit):
        tree = etree.parse(str(self.xml))
        edit(tree)
        tree.write(str(self.xml), encoding='utf-8')
        tracks = parse_xml(self.xml, lambda *_: None)[0]
        for identity, track in self.catalog.tracks.items():
            track['xml_marks'] = tracks[identity]['marks'] if identity in tracks else []

    def exported(self, result):
        return etree.parse(str(Path(result['directory']) / 'edited-collection.xml'))

    def assert_mutation_blocked(self, decisions, mutate):
        def writer(c, d, r, path, p):
            result = export_xml(c, d, r, path, p)
            tree = etree.parse(str(path))
            mutate(tree)
            tree.write(str(path), encoding='utf-8')
            return result

        with self.assertRaisesRegex(ValueError, 'Independent XML verification'):
            self.prepare('xml', decisions=decisions, xml_writer=writer)
        self.assertEqual(list_exports(self.root / 'exports'), [])


class KeeperCueColourTests(FixtureEdits):
    """#205: the XML RGB of a keeper's marks survives whatever its native Color holds."""

    MERGE = {'a~b': {'action': 'merge', 'keeper': 'a'}}

    def setUp(self):
        super().setUp()
        statements = [("DELETE FROM djmdCue WHERE ContentID='a'", ())]
        for slot, color in enumerate(NATIVE_COLOURS):
            start = 1000 * (slot + 1)
            label = 'Shared' if slot == 1 else 'A' + str(slot)
            statements.append(
                (
                    'INSERT INTO djmdCue (ID,ContentID,ContentUUID,UUID,Kind,InMsec,OutMsec,Comment,Color,rb_local_deleted) VALUES (?,?,?,?,?,?,?,?,?,0)',
                    (
                        'cue-a' + str(slot),
                        'a',
                        'a-uuid',
                        'uuid-a' + str(slot),
                        HOT_KINDS[slot],
                        start,
                        -1,
                        label,
                        color,
                    ),
                )
            )
        # The donor repeats keeper slot 1 at the same time and adds slot 8.
        statements.append(("UPDATE djmdCue SET Comment='Shared' WHERE ID='cue-b'", ()))
        statements.append(
            (
                'INSERT INTO djmdCue (ID,ContentID,ContentUUID,UUID,Kind,InMsec,OutMsec,Comment,Color,rb_local_deleted) VALUES (?,?,?,?,?,?,?,?,?,0)',
                ('cue-b8', 'b', 'b-uuid', 'uuid-b8', 10, 9000, -1, 'Donor cue', 5),
            )
        )
        self.edit_master(*statements)

        def edit(tree):
            keeper = tree.find(".//COLLECTION/TRACK[@TrackID='a']")
            for old in keeper.findall('POSITION_MARK'):
                keeper.remove(old)
            for slot, rgb in enumerate(KEEPER_RGB):
                mark(keeper, 'Shared' if slot == 1 else 'A' + str(slot), slot, 1000 * (slot + 1), rgb)
            donor = tree.find(".//COLLECTION/TRACK[@TrackID='b']")
            mark(donor, 'Shared', 1, 2000, (1, 2, 3))
            mark(donor, 'Donor cue', 8, 9000, DONOR_RGB)

        self.rewrite_xml(edit)
        self.catalog.cues['a'] = self.native_cues('a') + [
            {
                'ID': 'xml:a:%d:%d.000' % (slot, slot + 1),
                'ContentID': 'a',
                'Kind': HOT_KINDS[slot],
                'InMsec': 1000 * (slot + 1),
                'OutMsec': -1,
                'Comment': 'A' + str(slot),
                'representation': 'xml',
            }
            for slot in (6, 7)
        ]
        self.catalog.cues['b'] = self.native_cues('b')
        self.originals = (self.backup.read_bytes(), self.xml.read_bytes())

    def marks(self, result, identity):
        track = self.exported(result).find(".//COLLECTION/TRACK[@TrackID='%s']" % identity)
        return {
            int(m.get('Num')): (
                m.get('Type'),
                tuple(int(m.get(c)) if m.get(c) else None for c in ('Red', 'Green', 'Blue')),
            )
            for m in track.findall('POSITION_MARK')
        }

    def test_keeper_marks_keep_their_input_rgb_and_the_donor_cue_its_own(self):
        result = self.prepare('xml', decisions=self.MERGE)
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        marks = self.marks(result, 'a')
        self.assertEqual(marks, {**{slot: ('0', rgb) for slot, rgb in enumerate(KEEPER_RGB)}, 8: ('0', DONOR_RGB)})
        self.assertEqual(result['validation']['cue_colours_omitted'], 0)
        self.assertEqual((self.backup.read_bytes(), self.xml.read_bytes()), self.originals)

    def test_native_colour_without_an_xml_colour_is_left_out_and_counted(self):
        def edit(tree):
            for m in tree.iterfind(".//COLLECTION/TRACK[@TrackID='a']/POSITION_MARK"):
                if m.get('Num') in ('0', '2'):
                    for channel in ('Red', 'Green', 'Blue'):
                        del m.attrib[channel]

        self.rewrite_xml(edit)
        result = self.prepare('xml', decisions=self.MERGE)
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        marks = self.marks(result, 'a')
        # djmdCue.Color is never decoded as RGB (#174): 0xFF0000 and palette value 1 give no colour.
        self.assertEqual((marks[0], marks[2]), (('0', (None, None, None)), ('0', (None, None, None))))
        self.assertEqual(result['validation']['cue_colours_omitted'], 2)

    def test_only_xml_confirmed_palette_index_fills_a_missing_xml_colour(self):
        # 42 matched rekordbox's XML; picker-only 45 and unconfirmed 2 stay out.
        indices = {'cue-a0': 42, 'cue-a2': 2, 'cue-a3': 45}
        self.edit_master(
            ('ALTER TABLE djmdCue ADD COLUMN ColorTableIndex INTEGER', ()),
            *(('UPDATE djmdCue SET ColorTableIndex=? WHERE ID=?', (index, cue)) for cue, index in indices.items()),
        )
        for cue in self.catalog.cues['a']:
            if cue.get('ID') in indices:
                cue['ColorTableIndex'] = indices[cue['ID']]

        def edit(tree):
            for m in tree.iterfind(".//COLLECTION/TRACK[@TrackID='a']/POSITION_MARK"):
                if m.get('Num') in ('0', '2', '3'):
                    for channel in ('Red', 'Green', 'Blue'):
                        del m.attrib[channel]

        self.rewrite_xml(edit)
        result = self.prepare('xml', decisions=self.MERGE)
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        marks = self.marks(result, 'a')
        self.assertEqual((marks[0], marks[2]), (('0', (230, 40, 40)), ('0', (None, None, None))))
        self.assertEqual(marks[3], ('0', (None, None, None)))
        self.assertEqual(marks[1], ('0', KEEPER_RGB[1]))
        self.assertEqual(result['validation']['cue_colours_omitted'], 2)

    def test_native_only_keeper_takes_the_colours_of_its_xml_donor(self):
        def edit(tree):
            collection = tree.find('COLLECTION')
            collection.remove(collection.find("TRACK[@TrackID='b']"))
            collection.set('Entries', '1')

        self.catalog.tracks['b']['october_xml'] = False
        self.rewrite_xml(edit)
        # b keeps slot 1 (same time as the donor's) and its own slot 8, which has no XML mark.
        result = self.prepare('xml', decisions={'a~b': {'action': 'merge', 'keeper': 'b'}})
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        marks = self.marks(result, 'b')
        self.assertEqual(marks[1], ('0', KEEPER_RGB[1]))
        self.assertEqual(marks[0], ('0', KEEPER_RGB[0]))
        self.assertEqual(marks[8], ('0', (None, None, None)))

    def test_loop_and_type_from_the_input_mark_are_kept(self):
        def edit(tree):
            keeper = tree.find(".//COLLECTION/TRACK[@TrackID='a']")
            keeper.find("POSITION_MARK[@Num='7']").set('Type', '3')

        self.rewrite_xml(edit)
        result = self.prepare('xml', decisions=self.MERGE)
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        self.assertEqual(self.marks(result, 'a')[7], ('3', KEEPER_RGB[7]))

    def test_wrong_or_missing_colours_fail_independent_verification(self):
        def recolour(number, channel, value):
            def mutate(tree):
                found = tree.find(".//COLLECTION/TRACK[@TrackID='a']/POSITION_MARK[@Num='%d']" % number)
                if value is None:
                    del found.attrib[channel]
                else:
                    found.set(channel, value)

            return mutate

        for name, mutate in {
            'palette_colour_replaced': recolour(2, 'Red', '0'),
            'unset_native_colour_dropped': recolour(1, 'Blue', None),
            'xml_only_cue_recoloured': recolour(7, 'Green', '0'),
            'donor_cue_recoloured': recolour(8, 'Red', '255'),
            'type_changed': recolour(3, 'Type', '1'),
        }.items():
            with self.subTest(mutation=name):
                self.assert_mutation_blocked(self.MERGE, mutate)


class NativeKeeperTagTests(FixtureEdits):
    """#206: a native-only keeper carries its tags into the XML, or its replaced donor's where master.db has none."""

    MERGE = {'a~b': {'action': 'merge', 'keeper': 'b'}}
    DONOR_TAGS = {
        'Composer': 'Old composer',
        'Remixer': 'Old remixer',
        'Label': 'Old label',
        'Colour': '0x00FF00',
        'TrackNumber': '9',
        'DiscNumber': '2',
        'Kind': 'WAV File',
    }

    def setUp(self):
        super().setUp()
        columns = ('ComposerID', 'RemixerID', 'LabelID', 'ColorID', 'TrackNo', 'DiscNo', 'FileType')
        self.edit_master(
            *(
                (
                    'ALTER TABLE djmdContent ADD COLUMN '
                    + column
                    + (' INTEGER' if column in ('TrackNo', 'DiscNo', 'FileType') else ' TEXT'),
                    (),
                )
                for column in columns
            ),
            ('CREATE TABLE djmdLabel(ID TEXT,Name TEXT,rb_local_deleted INTEGER)', ()),
            (
                'CREATE TABLE djmdColor(ID TEXT,ColorCode INTEGER,SortKey INTEGER,Commnt TEXT,rb_local_deleted INTEGER)',
                (),
            ),
            (
                "INSERT INTO djmdArtist VALUES('composer','Composer B','composer-uuid',0,0,'old'),('remixer','Remixer B','remixer-uuid',0,0,'old')",
                (),
            ),
            ("INSERT INTO djmdLabel VALUES('label','Label B',0)", ()),
            ("INSERT INTO djmdColor VALUES('1',NULL,1,'Pink',0)", ()),
            (
                "UPDATE djmdContent SET ComposerID='composer',RemixerID='remixer',LabelID='label',ColorID='1',TrackNo=3,DiscNo=1,FileType=11 WHERE ID='b'",
                (),
            ),
        )

        def edit(tree):
            collection = tree.find('COLLECTION')
            collection.remove(collection.find("TRACK[@TrackID='b']"))
            collection.set('Entries', '1')
            for attr, value in self.DONOR_TAGS.items():
                collection.find("TRACK[@TrackID='a']").set(attr, value)

        self.catalog.tracks['b']['october_xml'] = False
        self.rewrite_xml(edit)
        self.originals = (self.backup.read_bytes(), self.xml.read_bytes())

    def keeper(self, result):
        return dict(self.exported(result).find(".//COLLECTION/TRACK[@TrackID='b']").attrib)

    def test_native_keeper_writes_its_own_tags(self):
        result = self.prepare('xml', decisions=self.MERGE)
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        track = self.keeper(result)
        self.assertEqual(
            {attr: track.get(attr) for attr in self.DONOR_TAGS},
            {
                'Composer': 'Composer B',
                'Remixer': 'Remixer B',
                'Label': 'Label B',
                'Colour': '0xFF007F',
                'TrackNumber': '3',
                'DiscNumber': '1',
                'Kind': 'WAV File',
            },
        )
        self.assertEqual((self.backup.read_bytes(), self.xml.read_bytes()), self.originals)

    def test_unknown_native_tags_come_from_the_replaced_donor(self):
        self.edit_master(
            (
                "UPDATE djmdContent SET LabelID=NULL,ColorID='0',DiscNo=NULL,FileType=NULL,RemixerID='gone' WHERE ID='b'",
                (),
            )
        )
        self.originals = (self.backup.read_bytes(), self.xml.read_bytes())
        result = self.prepare('xml', decisions=self.MERGE)
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        track = self.keeper(result)
        self.assertEqual(
            {attr: track.get(attr) for attr in self.DONOR_TAGS},
            {**self.DONOR_TAGS, 'Composer': 'Composer B', 'TrackNumber': '3'},
        )

    def assert_native_kind(self, file_type, expected):
        self.edit_master(("UPDATE djmdContent SET FileType=? WHERE ID='b'", (file_type,)))
        self.originals = (self.backup.read_bytes(), self.xml.read_bytes())
        result = self.prepare('xml', decisions=self.MERGE)
        self.assertEqual(self.keeper(result)['Kind'], expected)
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')

    def test_native_mp4_kind_is_written_and_independently_verified(self):
        self.assert_native_kind(3, 'MP4 File')

    def test_native_m4a_kind_is_written_and_independently_verified(self):
        self.assert_native_kind(4, 'M4A File')

    def test_changed_mp4_kind_fails_independent_verification(self):
        self.edit_master(("UPDATE djmdContent SET FileType=3 WHERE ID='b'", ()))
        self.assert_mutation_blocked(
            self.MERGE, lambda root: root.find(".//COLLECTION/TRACK[@TrackID='b']").set('Kind', 'Unknown Format')
        )

    def test_donor_kind_is_not_used_for_another_file_type(self):
        self.edit_master(("UPDATE djmdContent SET FileType=NULL WHERE ID='b'", ()))
        self.catalog.tracks['b']['xml_location'] = 'file://localhost/D:/Music/b.flac'
        result = self.prepare('xml', decisions=self.MERGE)
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        self.assertNotIn('Kind', self.keeper(result))

    def test_playlist_track_outside_the_xml_writes_its_tags_without_a_donor(self):
        result = self.prepare('xml')
        self.assertEqual(result['validation']['playlist_tracks_recovered'], 1)
        self.assertEqual(result['validation']['independent_verification']['status'], 'passed')
        self.assertEqual(self.keeper(result)['Label'], 'Label B')

    def test_dropped_or_changed_tags_fail_independent_verification(self):
        def drop(attr):
            return lambda tree: tree.find(".//COLLECTION/TRACK[@TrackID='b']").attrib.pop(attr)

        for attr in ('Label', 'Colour', 'Remixer', 'Composer', 'TrackNumber', 'DiscNumber', 'Kind'):
            with self.subTest(dropped=attr):
                self.assert_mutation_blocked(self.MERGE, drop(attr))
        with self.subTest(changed='Colour'):
            self.assert_mutation_blocked(
                self.MERGE, lambda tree: tree.find(".//COLLECTION/TRACK[@TrackID='b']").set('Colour', '0x00FF00')
            )
