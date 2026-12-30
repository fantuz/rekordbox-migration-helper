from hashlib import sha256
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
from analyzer import analyze_folder
from collection_views import statistics
from migration_readiness import tempo_key_review
import stored_json
from workbench_store import Store


class XmlStatisticsTests(unittest.TestCase):
    def test_location_playlist_respects_posix_case_and_ambiguous_windows_paths(self):
        upper = 'file://localhost/Volumes/Case/Mix%20A.wav'
        lower = 'file://localhost/Volumes/Case/mix%20A.wav'
        windows = 'file://localhost/C:/Music/Mix%20A.wav'
        cases = (
            ([upper], [lower], [], 1),
            ([upper, lower], [lower, upper, lower], ['1', '0', '1'], 0),
            ([windows], ['file:///c:/music/mix%20A.wav'], ['0'], 0),
            ([windows, windows.lower()], [windows], [], 1),
            ([upper, upper.replace('%20', ' ')], [upper], [], 1),
            ([upper], [upper.replace('Case/', 'Case%5C')], [], 1),
            ([upper], ['0'], [], 1),  # A location must never fall back to an ID.
        )
        for locations, keys, expected, missing in cases:
            with self.subTest(locations=locations), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / 'collection.xml'
                output = root / 'report'
                tracks = ''.join(f'<TRACK TrackID="{i}" Location="{uri}"/>' for i, uri in enumerate(locations))
                items = ''.join(f'<TRACK Key="{key}"/>' for key in keys)
                source.write_text(f'<DJ_PLAYLISTS><COLLECTION>{tracks}</COLLECTION><PLAYLISTS>'
                                  f'<NODE Type="1" KeyType="1">{items}</NODE></PLAYLISTS></DJ_PLAYLISTS>')
                before = source.read_bytes()
                report = analyze_folder(str(source), output, lambda *_: None)
                metadata = stored_json.load(stored_json.find(output, 'metadata.json'))
                self.assertEqual(metadata['playlists'][0]['tracks'], expected)
                self.assertEqual(report['xml']['counters']['unresolved_playlist_references'], missing)
                self.assertEqual(metadata['cleanup_coverage']['complete'], missing == 0)
                self.assertEqual(source.read_bytes(), before)

    def test_interrupted_report_publish_preserves_the_previous_json(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/'collection.xml';output=root/'report'
            source.write_text('<DJ_PLAYLISTS><COLLECTION><TRACK TrackID="1" Name="One"/></COLLECTION></DJ_PLAYLISTS>')
            analyzed=analyze_folder(str(source),output,lambda *_:None)
            previous=(output/'report.json').read_bytes()
            self.assertEqual(json.loads(previous),analyzed)
            # Fail at the report publish boundary, not the earlier metadata save.
            from os import replace
            def publish(src,dst):
                if Path(dst).name=='report.json':
                    raise OSError('simulated interruption before atomic replace')
                return replace(src,dst)
            with patch('report_files.os.replace',side_effect=publish):
                with self.assertRaisesRegex(OSError,'simulated interruption'):
                    analyze_folder(str(source),output,lambda *_:None)
            self.assertEqual((output/'report.json').read_bytes(),previous)
            self.assertEqual(sorted(p.name for p in output.iterdir()),['metadata.json.gz','report.json'])

    def test_xml_only_capture_and_saved_snapshot_preserve_tempo_disagreement(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/'collection.xml';output=root/'report'
            tracks='''<TRACK TrackID="1" Name="Half time" AverageBpm="87"><TEMPO Bpm="174"/></TRACK>
              <TRACK TrackID="2" Name="Agreement" AverageBpm="128"><TEMPO Bpm="128"/></TRACK>
              <TRACK TrackID="3" Name="Variable" AverageBpm="128"><TEMPO Bpm="128"/><TEMPO Bpm="140"/></TRACK>
              <TRACK TrackID="4" Name="Unknown"><TEMPO Bpm="NaN"/><TEMPO Bpm="-1"/></TRACK>'''
            source.write_text('<DJ_PLAYLISTS><COLLECTION>'+tracks+'</COLLECTION></DJ_PLAYLISTS>')
            original=source.read_bytes();analyze_folder(str(source),output,lambda *_:None)
            # The library document is written once, compressed; an XML source has no separate comparison document.
            self.assertEqual(sorted(p.name for p in output.iterdir()),['metadata.json.gz','report.json'])
            for name in ('metadata.json',):
                captured=stored_json.load(stored_json.find(output,'comparison.json',name))
                self.assertEqual(captured['tracks'][0].get('grid_bpms'),[174])
                self.assertEqual(captured['tracks'][0].get('xml_bpm'),87)
                self.assertEqual(captured['tracks'][3].get('grid_bpms'),[])
                self.assertIsNone(captured['tracks'][3].get('xml_bpm'))
                store=Store(root/'sidecar.sqlite3');sid=store.save_snapshot(captured,name)['id']
                summary,rows=tempo_key_review(store.snapshot(sid))
                self.assertEqual(summary['tempo_disagreements'],2)
                self.assertEqual(summary['tempo_agreements'],1)
                self.assertEqual(summary['tempo_comparison_unknown'],1)
                half=next(r for r in rows if r['section']=='tempo_disagreement' and r['track_id']=='1')
                self.assertTrue(half['half_double']);self.assertEqual(half['saved_bpm'],87)
                self.assertEqual(store.edit_state(captured['scope_key'])['overrides'],{})
            self.assertEqual(source.read_bytes(),original)

    def test_collection_statistics_accept_an_xml_only_report(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/'collection.xml';output=root/'report'
            source.write_text('<DJ_PLAYLISTS><COLLECTION><TRACK TrackID="1" Name="One" TotalTime="200"/>'
                              '<TRACK TrackID="2" Name="Two"/></COLLECTION></DJ_PLAYLISTS>')
            analyze_folder(str(source),output,lambda *_:None)
            report=json.loads((output/'report.json').read_text());snapshot=stored_json.load(stored_json.find(output,'comparison.json','metadata.json'))
            self.assertIsNone(report['database'])
            result=statistics(snapshot,report=report)
            self.assertEqual(result['counters']['total'],2)
            self.assertEqual(result['unknown_duration'],1)
            self.assertIsNone(result['counters']['broken_database_links'])
            self.assertIsNone(result['counters']['orphan_analysis_folders'])

    def test_v5_xml_counts_tags_and_playlists_without_conversion_or_source_writes(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/'v5-collection.xml';output=root/'report'
            source.write_text('''<DJ_PLAYLISTS><PRODUCT Version="5.8.6"/><COLLECTION Entries="2">
              <TRACK TrackID="1" Name="First" Artist="An artist" Album="Album" Genre="House" TotalTime="240" AverageBpm="125" Year="2018" Rating="153" Location="file://localhost/C:/Music/first.mp3">
                <POSITION_MARK Name="Private cue label" Type="0" Start="12.5" Num="0"/>
                <POSITION_MARK Name="Private memory loop" Type="4" Start="3.25" End="5" Num="-1"/>
                <POSITION_MARK Name="Invalid time" Type="0" Start="NaN" Num="1"/>
              </TRACK>
              <TRACK TrackID="2" Name="Second" Artist="Another artist" Location="file://localhost/C:/Music/second.mp3"/>
              </COLLECTION><PLAYLISTS><NODE Name="ROOT" Type="0"><NODE Name="Set" Type="1" KeyType="0"><TRACK Key="1"/></NODE>
              <NODE Name="By location" Type="1" KeyType="1"><TRACK Key="file://localhost/C:/Music/second.mp3"/></NODE></NODE></PLAYLISTS></DJ_PLAYLISTS>''',encoding='utf-8')
            before=sha256(source.read_bytes()).hexdigest();report=analyze_folder(str(source),output,lambda *_:None)
            self.assertEqual(report['xml']['counters']['tracks'],2);self.assertEqual(report['xml']['counters']['artists'],2)
            self.assertEqual(report['xml']['counters']['playlists'],2);self.assertEqual(report['xml']['counters']['bpm_known'],1)
            self.assertIsNone(report['database']);self.assertFalse(report['source_writes'])
            metadata=stored_json.load(stored_json.find(output,'metadata.json'))
            self.assertEqual(metadata['tracks'][0]['bpm'],125);self.assertEqual(metadata['tracks'][0]['duration'],240)
            self.assertEqual(metadata['tracks'][0]['rating'],3);self.assertIsNone(metadata['tracks'][1]['bpm'])
            self.assertEqual(metadata['tracks'][1]['playlists'],['By location'])
            self.assertEqual(metadata['tracks'][0]['playback_cues'],
                             [{'seconds':3.25,'kind':'memory','end':5,'name':'Private memory loop'},
                              {'seconds':12.5,'kind':'hot','letter':'A','name':'Private cue label'}])
            self.assertNotIn('playback_cues',metadata['tracks'][1])
            self.assertIsNone(metadata['tracks'][0]['cues'])
            self.assertFalse(metadata['capabilities']['cue_positions'])
            self.assertEqual(sha256(source.read_bytes()).hexdigest(),before)

    def test_xml_entity_declarations_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/'collection.xml';source.write_text('<!DOCTYPE x [<!ENTITY e "private">]><DJ_PLAYLISTS>&e;</DJ_PLAYLISTS>')
            with self.assertRaises(ValueError):analyze_folder(str(source),root/'out',lambda *_:None)


if __name__=='__main__':unittest.main()
