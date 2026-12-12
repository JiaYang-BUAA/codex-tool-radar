import unittest
from radar.github import search, valid_repo


class Fake:
    def __init__(self): self.paths = []
    def get(self, path):
        self.paths.append(path)
        return {'items': [{'full_name':'owner/tool', 'stargazers_count':12, 'license':None}]}


class DiscoveryTests(unittest.TestCase):
    def test_local_paths_and_tokens_not_sent(self):
        g = Fake()
        result = search(g, ['E:\\private\\paper', 'ghp_secret', 'https://private.example'], [], set())
        self.assertFalse(g.paths)
        self.assertEqual(3, len(result['errors']))

    def test_duplicates_and_installed_sources_marked(self):
        result = search(Fake(), ['one', 'two'], [{'source':{'repo':'owner/tool'}}], {'owner/tool'})
        self.assertEqual(1, len(result['candidates']))
        row = result['candidates'][0]
        self.assertTrue(row['already_installed_source'])
        self.assertTrue(row['previously_shown'])
        self.assertEqual(12, row['stargazers_count'])

    def test_invalid_repo(self):
        with self.assertRaises(ValueError): valid_repo('https://github.com/a/b?token=x')


if __name__ == '__main__': unittest.main()
