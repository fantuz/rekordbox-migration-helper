"""#283: entries rekordbox could not read have FileType 0 and no length."""

import unittest

import rekordbox_unreadable


def row(identity, file_type, length, path='D:/Music/a.mp3', title='Title'):
    return {'ID': identity, 'Title': title, 'FolderPath': path, 'FileType': file_type, 'Length': length}


class UnreadableTests(unittest.TestCase):
    def test_entries_without_a_type_or_length_are_counted_with_examples(self):
        rows = [
            row('1', 0, 0, 'D:/Music/broken.failed-con.mp4', 'Broken'),
            row('2', 1, 312),
            row('3', None, None),
            row('4', 0, 241),
            row('5', 64, 0, 'D:/Sampler/kick.rbsc'),
            row('6', 1, 0),
        ]
        found = rekordbox_unreadable.summary(rows)
        self.assertEqual(found['count'], 2)
        self.assertEqual([example['id'] for example in found['examples']], ['1', '3'])
        self.assertEqual(
            found['examples'][0], {'id': '1', 'title': 'Broken', 'file': 'broken.failed-con.mp4', 'cloud': False}
        )

    def test_cloud_entries_are_marked_and_examples_are_bounded(self):
        rows = [row(str(n), 0, 0, '/contents_1/x/%d.mp3' % n) for n in range(25)]
        found = rekordbox_unreadable.summary(rows)
        self.assertEqual((found['count'], found['cloud'], len(found['examples'])), (25, 25, 10))

    def test_a_library_without_the_columns_reports_nothing(self):
        self.assertEqual(rekordbox_unreadable.summary([{'ID': '1', 'Title': 'x'}])['count'], 0)


if __name__ == '__main__':
    unittest.main()
