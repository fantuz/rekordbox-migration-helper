"""Batches, playlist rebuilds and remaining copies (design 2026-12-13, "Batches")."""

import unittest

import history_batches


def removal(
    identity,
    at,
    *,
    service='dropbox',
    label='elsewhere',
    title=None,
    artist='Artist',
    size=1000,
    length=300,
    file_name=None,
):
    return {
        'id': identity,
        'title': title or 'Title ' + identity,
        'artist': artist,
        'service': service,
        'size': size,
        'length': length,
        'file_name': file_name or identity + '.mp3',
        'updated_at': at,
        'created_at': '2024-01-01T00:00:00+00:00',
        'label': label,
        'reason': None if label != 'unknown' else 'start_not_recorded',
        'folder_path': '/contents_1/a/' + identity + '.mp3',
    }


def active(identity, title, *, artist='Artist', size=1, duration=1, path=None, service='local'):
    return {
        'id': identity,
        'title': title,
        'artist': artist,
        'size': size,
        'duration': duration,
        'current_path': path or 'C:/Music/' + identity + '.mp3',
        'source_evidence': {'service': service},
    }


def playlist(identity, name, created, updated, *, deleted=False, attribute=0, rows=(), label='elsewhere'):
    return {
        'id': identity,
        'name': name,
        'attribute': attribute,
        'parent': 'root',
        'deleted': deleted,
        'created_at': created,
        'updated_at': updated,
        'label': label,
        'reason': None,
        'rows': [
            {
                'content_id': content,
                'track_no': number + 1,
                'deleted': deleted,
                'created_at': created,
                'updated_at': updated,
            }
            for number, content in enumerate(rows)
        ],
    }


class BatchTests(unittest.TestCase):
    def test_removals_group_by_gap_kind_and_label(self):
        history = {
            'removed': [
                removal('a', '2026-12-13T12:15:00+00:00'),
                removal('b', '2026-12-13T12:15:30+00:00'),
                removal('c', '2026-12-13T12:16:00+00:00'),
                removal('d', '2026-12-13T12:26:00+00:00'),
            ],
            'playlists': [],
        }
        found = history_batches.batches(history, [])
        self.assertEqual([batch['count'] for batch in found], [3, 1])
        self.assertEqual({batch['kind'] for batch in found}, {'removed_cloud'})
        self.assertEqual(found[0]['entry_ids'], ['a', 'b', 'c'])
        self.assertEqual(found[0]['label'], 'elsewhere')
        self.assertEqual(found[0]['start'], '2026-12-13T12:15:00+00:00')
        self.assertEqual(found[0]['end'], '2026-12-13T12:16:00+00:00')

    def test_rebuild_detects_collapsed_duplicates_and_kept_order(self):
        old = playlist(
            'old',
            'BERLINO',
            '2026-02-15T00:29:26+00:00',
            '2026-12-13T14:51:35+00:00',
            deleted=True,
            rows=('la', 'lb', 'lb2', 'lc'),
        )
        new = playlist(
            'new', 'BERLINO', '2026-12-13T14:42:09+00:00', '2026-12-13T14:42:09+00:00', rows=('ca', 'cb', 'cc')
        )
        titles = {
            'la': {'title': 'A', 'service': 'local'},
            'lb': {'title': 'B', 'service': 'local'},
            'lb2': {'title': 'B (2)', 'service': 'local'},
            'lc': {'title': 'C', 'service': 'local'},
            'ca': {'title': 'A', 'service': 'dropbox'},
            'cb': {'title': 'B(1)', 'service': 'dropbox'},
            'cc': {'title': 'C', 'service': 'dropbox'},
        }
        result = history_batches.rebuild(old, new, titles)
        self.assertEqual(
            result,
            {
                'name': 'BERLINO',
                'old_count': 4,
                'new_count': 3,
                'titles_lost': [],
                'duplicates_collapsed': 1,
                'order_kept': True,
                'cloud_before': 0,
                'cloud_after': 3,
            },
        )

    def test_rebuild_batch_found_in_history(self):
        history = {
            'removed': [],
            'playlists': [
                playlist(
                    'old', 'techno', '2026-07-07T22:06:48+00:00', '2026-12-13T14:52:05+00:00', deleted=True, rows=('x',)
                ),
                playlist('new', 'techno', '2026-12-13T14:42:26+00:00', '2026-12-13T15:07:39+00:00', rows=('y',)),
            ],
        }
        tracks = [active('x', 'Song'), active('y', 'Song', service='dropbox')]
        found = [batch for batch in history_batches.batches(history, tracks) if batch['kind'] == 'playlist_rebuilt']
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['playlists'], ['techno'])
        self.assertEqual(found[0]['rebuilds'][0]['cloud_after'], 1)

    def test_unnamed_and_folder_playlists_are_not_rebuilds(self):
        history = {
            'removed': [],
            'playlists': [
                playlist('tmp', None, '2026-12-13T13:15:18+00:00', '2026-12-13T13:15:18+00:00', deleted=True),
                playlist(
                    'folder-old',
                    'Sets',
                    '2025-01-01T00:00:00+00:00',
                    '2026-12-13T14:00:00+00:00',
                    deleted=True,
                    attribute=1,
                ),
                playlist('folder-new', 'Sets', '2026-12-13T13:55:00+00:00', '2026-12-13T13:55:00+00:00', attribute=1),
            ],
        }
        kinds = [batch['kind'] for batch in history_batches.batches(history, [])]
        self.assertNotIn('playlist_rebuilt', kinds)
        self.assertIn('temporary_playlist', kinds)

    def test_remaining_copies_uses_title_length_size_and_file_name_rules(self):
        entry = removal(
            'gone',
            '2026-12-13T12:00:00+00:00',
            title='Raw (Extended Mix)',
            artist='Navas',
            size=12265088,
            length=300,
            file_name='navas - raw (extended mix)(2).mp3',
        )
        tracks = [
            active('by-title', ' raw  (extended mix)', artist='NAVAS', duration=301),
            active('by-size', 'Something Else', size=12265088, duration=300),
            active('by-name', 'Other', path='C:/Music/Navas - Raw (Extended Mix).mp3'),
            active('far-length', 'Raw (Extended Mix)', artist='Navas', duration=303),
            active('unrelated', 'Unrelated', size=5, duration=5),
        ]
        self.assertEqual(sorted(history_batches.remaining_copies(entry, tracks)), ['by-name', 'by-size', 'by-title'])
        self.assertEqual(history_batches.copy_key_file('Track (3).MP3'), 'track.mp3')
        self.assertEqual(history_batches.copy_key_file('track(12).mp3'), 'track.mp3')


if __name__ == '__main__':
    unittest.main()
