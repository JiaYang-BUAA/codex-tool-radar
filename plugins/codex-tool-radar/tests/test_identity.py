"""Installed tool identity and recommendation history, entirely local fixtures."""
from pathlib import Path
import tempfile
import unittest

from radar import rec_history
from radar.identity import InstalledIndex, candidate_target
from radar.state import atomic_json


def tool(directory, repo='Owner/Kit', kind='skill', **kwargs):
    return {'kind':kind, 'name':'same', 'source':{'repo':repo, 'subpath':directory}, **kwargs}


def skill(directory, **kwargs):
    return {'full_name':'owner/kit', 'category':'skill', 'skill_name':'same',
            'collection_repository':True, 'skill_path':directory, **kwargs}


class IdentityTests(unittest.TestCase):
    def test_precise_skill_identity_and_uninstall(self):
        current = InstalledIndex([tool('skills/Alpha/SKILL.md')])
        self.assertEqual(current.skill_repos, {'owner/kit'})
        self.assertEqual(current.whole_repos, set())
        self.assertTrue(current.has_skill('OWNER/Kit', 'skills/Alpha', 'alias'))
        self.assertTrue(current.matches(skill('skills/Alpha', skill_name='alias')))
        self.assertFalse(current.matches(skill('skills/alpha')))
        self.assertFalse(current.matches(skill('skills/other')))
        self.assertFalse(current.matches(skill('skills/Alpha', full_name='else/kit')))
        self.assertFalse(current.matches({'full_name':'owner/kit', 'category':'project'}))
        self.assertFalse(current.matches({'full_name':'owner/kit', 'collection_repository':True}))
        self.assertFalse(InstalledIndex([]).matches(skill('skills/Alpha')))
        self.assertTrue(current.has_skill('owner/kit', None, 'same'))
        self.assertFalse(current.has_skill('else/kit', None, 'same'))

    def test_repository_root_and_nested_tools(self):
        for kind in ('skill','plugin','project','mcp'):
            current = InstalledIndex([tool('', kind=kind)])
            self.assertEqual(current.whole_repos, {'owner/kit'})
            self.assertTrue(current.matches({'full_name':'OWNER/kit'}))
            self.assertFalse(current.matches(skill('tools/Sibling')))
            self.assertEqual(current.matches(skill('SKILL.md')), kind == 'skill')
        mixed = InstalledIndex([tool(''), tool('skills/B')])
        self.assertEqual(mixed.whole_repos, set())
        self.assertTrue(mixed.matches({'full_name':'OWNER/kit'}))
        self.assertFalse(mixed.matches(skill('skills/C')))
        self.assertFalse(mixed.matches({'full_name':'OWNER/kit','collection_repository':True}))

    def test_nested_plugin_and_mcp(self):
        current = InstalledIndex([tool('plugins/one',kind='plugin'),
                                  tool('plugins/one/skills/demo',owner='one'),
                                  tool('packages/alpha',kind='mcp')])
        self.assertEqual(current.whole_repos, set())
        self.assertTrue(current.matches(skill('plugins/one/skills/demo')))
        self.assertFalse(current.matches({'full_name':'owner/kit'}))
        for kind, path in [('plugin','plugins/one'),('mcp','packages/alpha')]:
            candidate = {'full_name':'OWNER/Kit','category':kind,
                         'project_url':'https://github.com/owner/kit/tree/main/'+path}
            self.assertTrue(current.matches(candidate))
            self.assertTrue(current.matches(dict(candidate, category='project')))
            self.assertFalse(current.matches(dict(candidate, subpath=path+'-other')))

    def test_generated_urls_and_untrusted_identifiers(self):
        current = InstalledIndex([tool('skills/样本 A')])
        link = 'https://github.com/OWNER/kit/blob/release%2Fv1/skills/%E6%A0%B7%E6%9C%AC%20A/SKILL.md'
        self.assertTrue(current.matches({'full_name':'owner/kit','project_url':link}))
        self.assertTrue(current.matches({'full_name':'owner/kit','skill_url':link}))
        tree = link.replace('/blob/', '/tree/').removesuffix('/SKILL.md')
        self.assertTrue(current.matches({'full_name':'owner/kit','project_url':tree}))
        self.assertFalse(current.matches({'full_name':'owner/kit', 'skill_name':'same',
                                          'project_url':tree.replace('/OWNER/', '/other/')}))
        for bad in [link.replace('OWNER', 'other'), link.replace('github.com','github.com.example'),
                    link.replace('github.com','user:private@github.com'), link+'?token=private',
                    link.replace('skills/', 'private/%2E%2E/skills/'), 'file:///private/SKILL.md']:
            item = {'full_name':'owner/kit','skill_name':'same','skill_url':bad}
            self.assertFalse(current.matches(item))
            self.assertNotIn('private', str(candidate_target(item)))
        for bad in ['../private', '/private', r'C:\private', 'skills/../private',
                    'skills/%2e%2e/private', 'skills/ghp_private', '\x00private', 42]:
            self.assertFalse(current.matches(skill(bad)))
            self.assertNotIn('private', str(candidate_target(skill(bad))))

    def test_unconfirmed_records_never_exclude_a_repository(self):
        current = InstalledIndex([None, {'name':'same', 'kind':'skill'},
            tool('', kind='plugin', installation_status='cached_not_confirmed_active'),
            tool('', kind='mcp', enabled=False), tool('', repo='../kit'),
            {'kind':'project','source':{'repo':'owner/kit'}},
            {'kind':'plugin','repository_hint':'owner/kit'}])
        self.assertEqual(current.whole_repos, set())
        self.assertFalse(current.matches({'full_name':'owner/kit'}))
        self.assertFalse(current.matches({'full_name':'owner/kit','skill_name':'same'}))


class InstalledHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.one = InstalledIndex([tool('skills/A')])
        self.both = InstalledIndex([tool('skills/A'), tool('skills/B')])

    def report(self, day, *items, **extra):
        return {'generated_at':f'2026-01-{day:02d}T12:00:00Z', 'candidates':list(items), **extra}

    def row(self, installed, **kwargs):
        return rec_history.page(self.state, installed=installed, **kwargs)['items'][0]

    def test_latest_round_preserves_counts_and_feedback_across_uninstall(self):
        rec_history.record_report(self.state, self.report(1,skill('skills/A'),skill('skills/B')))
        self.assertFalse(self.row(self.one)['installed'])
        self.assertTrue(self.row(self.both)['installed'])
        self.assertEqual(self.row(self.both)['times_recommended'], 1)
        rec_history.feedback(self.state, 'owner/kit', 'accepted', existing_only=True)
        for day in (2,3):
            rec_history.record_report(self.state, self.report(day, skill('skills/A'), round_id='continue'))
        entry = self.row(self.one)
        self.assertTrue(entry['installed'])
        self.assertEqual(entry['times_recommended'], 2)
        self.assertEqual(entry['feedback'], 'accepted')
        self.assertNotIn('targets', entry)
        self.assertNotIn('installed', rec_history.stored(self.state)['owner/kit'])
        self.assertEqual(self.row(InstalledIndex([])), dict(entry, installed=False))

    def test_legacy_backfill_and_sorting(self):
        report = self.report(2, skill('skills/A'))
        atomic_json(self.state/'recommendations.json', {
            'owner/kit':{'at':report['generated_at'], 'times_recommended':4, 'stargazers_count':1},
            'other/kit':{'at':self.report(1)['generated_at'], 'times_recommended':1, 'stargazers_count':100}})
        self.assertFalse(self.row(self.one)['installed'])
        atomic_json(self.state/'reports/recommend.json', report)
        self.assertTrue(self.row(self.one, sort='time')['installed'])
        self.assertEqual(self.row(self.one, sort='count')['times_recommended'], 4)
        self.assertFalse(self.row(self.one, sort='stars', limit=1)['installed'])
        self.assertTrue(self.row(self.one, sort='stars', limit=1, offset=1)['installed'])
        self.assertNotIn('targets', rec_history.stored(self.state)['owner/kit'])
        rec_history.feedback(self.state, 'owner/kit', 'rejected', existing_only=True)
        self.assertTrue(self.row(self.one, filter='dismissed')['installed'])

    def test_only_public_identity_is_retained(self):
        item = skill(r'C:\private\local', skill_url='file:///private', readme_excerpt='private',
                     project_url='https://example.org/private', path='private', source={'repo':'private'})
        rec_history.record_report(self.state, self.report(1,item))
        self.assertNotIn('private', str(rec_history.stored(self.state)))
        self.assertNotIn('private', str(self.row(self.one)))
        self.assertFalse(self.row(self.one)['installed'])
