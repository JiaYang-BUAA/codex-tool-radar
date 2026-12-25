import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Barrier
import time
import unittest
from unittest.mock import patch

from radar.github import GitHub, GitHubError, search, valid_repo, recommendation_repos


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

    def test_manual_queries_reject_credentials_without_blocking_task_based(self):
        g = Fake()
        result = search(g,['github_pat_redacted','SK-secret','secret\nsecond','task-based scheduling'],[],set())
        self.assertEqual(3,len(result['errors']))
        self.assertEqual(1,len(g.paths))

    def test_duplicates_and_installed_sources_marked(self):
        result = search(Fake(), ['one', 'two'], [{'source':{'repo':'owner/tool'}}], {'owner/tool'})
        self.assertEqual(1, len(result['candidates']))
        row = result['candidates'][0]
        self.assertTrue(row['already_installed_source'])
        self.assertTrue(row['previously_shown'])
        self.assertEqual(12, row['stargazers_count'])

    def test_invalid_repo(self):
        with self.assertRaises(ValueError): valid_repo('https://github.com/a/b?token=x')



def limits(*, search=10, core=60, seconds=60):
    now = int(time.time())
    return {'resources':{
        'search':dict(limit=10,remaining=search,reset=now+seconds),
        'core':dict(limit=60,remaining=core,reset=now+3600)}}


def reply(value, code=200, **headers):
    response = io.BytesIO(json.dumps(value).encode())
    response.code = code
    response.headers = headers
    return response


class GitHubTransportTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.state = self.home/'tool-radar'
        self.enterContext(patch.dict(os.environ, {'GH_TOKEN':'','GITHUB_TOKEN':''}))
        self.which = self.enterContext(patch('radar.github.shutil.which',return_value=None))
        self.enterContext(patch('radar.github.proxy_route',return_value=('direct',None)))
        self.fetch = self.enterContext(patch('radar.github.urlopen'))
        self.cli = self.enterContext(patch('radar.github.subprocess.run'))

    def client(self):
        return GitHub().configure(self.home)

    def test_constructing_client_is_offline(self):
        self.client().quota_status()
        self.fetch.assert_not_called()
        self.cli.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_bad_saved_token_never_falls_back(self):
        os.environ['GITHUB_TOKEN'] = 'environment-token'
        self.which.return_value = 'gh'
        with patch('radar.github.get_github_token',side_effect=ValueError('unreadable')):
            client = self.client()
        self.assertEqual(client.preflight()['status'],'unauthorized')
        with self.assertRaises(GitHubError):
            client.get('/repos/owner/name')
        self.fetch.assert_not_called()
        self.cli.assert_not_called()

    def test_saved_token_precedes_env_and_401_does_not_retry(self):
        self.which.return_value = 'gh'
        os.environ['GH_TOKEN'] = 'env-example'
        with patch('radar.github.get_github_token',return_value='saved-example'):
            client = self.client()
        self.fetch.return_value = reply({'message':'sensitive text'},401)
        self.assertEqual(client.preflight()['status'],'unauthorized')
        self.assertEqual(self.fetch.call_count,1)
        self.cli.assert_not_called()
        request = self.fetch.call_args.args[0]
        self.assertEqual(request.get_header('Authorization'),'Bearer saved-example')
        self.assertNotIn('Authorization',request.headers)
        persisted = (self.state/'github-quota.json').read_text()
        self.assertNotIn('sensitive text',persisted)
        self.assertNotIn('saved-example',persisted)
        self.assertNotIn('env-example',persisted)

    def test_gh_headers_and_stale_errors_are_not_anonymous(self):
        self.which.return_value = 'gh'
        os.environ['OPENAI_API_KEY'] = 'dummy'
        resource = limits()
        resource['resources']['core'].update(limit=5000,remaining=4989)
        resource['resources']['search'].update(limit=30,remaining=25)
        def gh(code,data,headers=''):
            return subprocess.CompletedProcess(['gh'],int(code!=200),
                'HTTP/2.0 '+str(code)+'\r\n'+headers+'\r\n\r\n'+json.dumps(data),'')
        self.cli.side_effect = [gh(200,resource,'Content-Type: application/json'),
                                 gh(200,{'items':[]},'X-Ratelimit-Remaining: 8\r\nX-RateLimit-Limit: 30\r\nX-RateLimit-Reset: '+str(int(time.time())+60)),
                                 gh(401,{'message':'bad credentials'})]
        g = self.client()
        self.assertEqual(g.preflight()['auth'],'gh')
        self.assertNotIn('OPENAI_API_KEY',self.cli.call_args.kwargs['env'])
        self.assertEqual(g.get('/search/repositories?q=example'),{'items':[]})
        self.assertEqual(g.quota_status()['search']['remaining'],8)
        self.assertEqual(g.preflight()['status'],'unauthorized')
        self.fetch.assert_not_called()

    def test_no_gh_account_explicitly_falls_back_to_anonymous(self):
        self.which.return_value = 'gh'
        self.cli.return_value = subprocess.CompletedProcess(['gh'],1,'','To get started with GitHub CLI, please run: gh auth login')
        self.fetch.return_value = reply(limits())
        g = self.client()
        self.assertEqual(g.preflight()['auth'],'anonymous')
        self.assertEqual(g.quota_status()['search']['remaining'],10)
        self.assertFalse(self.fetch.call_args.args[0].has_header('Authorization'))

    def test_rate_limited_gh_is_not_retried_anonymously(self):
        self.which.return_value = 'gh'
        self.cli.return_value = subprocess.CompletedProcess(['gh'],1,'HTTP/2.0 403 Forbidden\nRetry-After: 120\n\n{}','')
        g = self.client()
        status = g.preflight()
        self.assertEqual(status['status'],'limited')
        self.assertGreater(status['retry_at'], int(time.time())+100)
        with self.assertRaises(GitHubError) as ctx:
            g.get('/repos/a/b')
        self.assertEqual(ctx.exception.code,'github_rate_limit')
        self.fetch.assert_not_called()

    def test_wait_for_short_window_and_resume(self):
        now = [100000]
        def advance(seconds):
            now[0] += seconds
        with patch('time.time',side_effect=lambda:now[0]),patch('time.sleep',side_effect=advance) as sleeper:
            self.fetch.side_effect = [reply(limits(search=0,seconds=2)),reply({'items':[]})]
            g = self.client()
            self.assertEqual(g.preflight()['status'],'limited')
            self.assertEqual(g.wait_for_quota()['status'],'ok')
            self.assertEqual(g.get('/search/repositories?q=tools'),{'items':[]})
            self.assertEqual(g.quota_status()['search']['remaining'],9)
            sleeper.assert_called_once_with(3)

    def test_one_remaining_slot_is_shared_by_workers(self):
        g = self.client()
        self.fetch.side_effect = [reply(limits(search=1)),reply({'items':[]})]
        g.preflight()
        g.deadline = time.monotonic()+10
        ready = Barrier(3)
        def request(i):
            ready.wait(timeout=4)
            try:
                g.get('/search/repositories?q=tools'+str(i))
                return 'ok'
            except GitHubError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=3) as pool:
            result = list(pool.map(request,range(3)))
        self.assertEqual(sorted(result),['github_rate_limit','github_rate_limit','ok'])
        self.assertEqual(self.fetch.call_count,2)
        self.assertEqual(g.quota_status()['core']['remaining'],60)

    def test_primary_limit_crosses_deadline(self):
        g = self.client()
        reset = int(time.time())+300
        self.fetch.return_value = reply({},403,**{'X-RateLimit-Remaining':'0','X-RateLimit-Reset':str(reset)})
        with self.assertRaises(GitHubError) as ctx:
            g.get('/repos/o/n/readme')
        self.assertEqual(ctx.exception.code,'github_rate_limit')
        self.assertEqual(g.quota_status()['retry_at'],reset)
        self.assertEqual(self.fetch.call_count,1)

    def test_secondary_limit_and_forbidden_are_distinct(self):
        g = self.client()
        self.fetch.side_effect = [reply({},403),reply({},429,**{'Retry-After':'180'})]
        for code in ('github_search','github_rate_limit'):
            with self.assertRaises(GitHubError) as ctx:
                g.get('/repos/o/n/readme')
            self.assertEqual(ctx.exception.code,code)
        with self.assertRaises(GitHubError):
            g.get('/search/repositories?q=another')
        self.assertEqual(self.fetch.call_count,2)

    def test_explicit_public_content_only_across_clients(self):
        paths = ['/repos/ok/yes/readme', '/repos/ok/yes/contents/SKILL.md?ref=main',
                 '/repos/ok/yes/contents/README.md?ref=main',
                 '/repos/ok/yes/contents/secrets?ref=main','/repos/o/private/readme','/repos/o/unknown/readme']
        result = {'items':[{'full_name':'ok/yes','private':False,'pushed_at':'yesterday'},
                            {'full_name':'o/private','private':True},{'full_name':'o/unknown'}]}
        body = {'encoding':'base64','content':base64.b64encode(b'readme').decode(),'sensitive':'not saved'}
        self.fetch.side_effect = [reply(result)]+[reply(body) for path in paths]
        g = self.client()
        list(recommendation_repos(g,'example',2,0,best_match=True))
        for path in paths:
            g.get(path)
        g.save_quota()
        stored = (self.state/'github-public-cache.json').read_text()
        self.assertEqual(len(json.loads(stored)),3)
        self.assertNotIn('not saved',stored)
        other = self.client()
        other.mark_public('ok/yes','yesterday')
        for path in paths[:3]:
            self.assertEqual(other.get(path)['content'],body['content'])
        self.assertEqual(other.quota_status()['cache_hits'],3)
        current = self.client()
        current.mark_public('ok/yes','today')
        self.fetch.side_effect = [reply({'new':True}),reply({'fresh':True})]
        self.assertEqual(current.get(paths[0]),{'new':True})
        with patch('time.time',return_value=time.time()+6*3600+2):
            expired = self.client()
            expired.mark_public('ok/yes','yesterday')
            self.assertEqual(expired.get(paths[0]),{'fresh':True})

    def test_429_short_delay_retries_once_and_does_not_switch_routes(self):
        now = [100000]
        def advance(seconds):
            now[0] += seconds
        os.environ['GITHUB_TOKEN'] = 'environment-fixture'
        with patch('time.time',side_effect=lambda:now[0]),patch('time.sleep',side_effect=advance) as delay:
            self.fetch.side_effect = [reply({},429,**{'Retry-After':'3'}),reply({'items':[]})]
            g = self.client()
            self.assertEqual(g.get('/search/repositories?q=tools'),{'items':[]})
            self.assertEqual(self.fetch.call_count,2)
            delay.assert_called_once_with(4)
            self.assertTrue(all(call.args[0].has_header('Authorization') for call in self.fetch.call_args_list))
            self.assertEqual(g.quota_status()['status'],'ok')

    def test_public_collection_reuses_files_not_search_or_quota(self):
        revision = 'v1'
        def check(name):
            g = self.client()
            self.assertEqual(g.preflight()['core']['remaining'],60)
            list(recommendation_repos(g,'document tools',2,0,best_match=True))
            tree = g.get(f'/repos/{name}/git/trees/main?recursive=1')
            files = [g.raw(name,'main',row['path']) for row in tree['tree']]
            g.save_quota()
            return files, g.quota_status()
        def read(req, **kwargs):
            if req.full_url.endswith('/rate_limit'):
                return reply(limits())
            if '/search/' in req.full_url:
                return reply({'items':[{'full_name':'Owner/Tools','private':False,'pushed_at':revision}]})
            if '/git/trees/' in req.full_url:
                return reply({'tree':[{'path':f'skills/tools-{i}/SKILL.md'} for i in range(12)]})
            body = (revision + req.full_url.split('/contents/')[1]).encode()
            return reply({'encoding':'base64','content':base64.b64encode(body).decode()})
        self.fetch.side_effect = read
        fresh, cold = check('Owner/Tools')
        self.assertEqual((15,47),(self.fetch.call_count,cold['core']['remaining']))
        self.assertEqual(len(set(fresh)),12)
        again, warm = check('owner/tools')
        self.assertEqual(again,fresh)
        self.assertEqual((18,59,12),(self.fetch.call_count,warm['core']['remaining'],warm['cache_hits']))
        self.assertEqual(warm['search']['remaining'],9)
        revision = 'v2'
        changed, newer = check('Owner/Tools')
        self.assertNotEqual(changed, fresh)
        self.assertEqual((33,0),(self.fetch.call_count,newer['cache_hits']))

    def test_revision_and_case_sensitive_file_and_ref_are_distinct(self):
        def doc(text):
            return reply({'encoding':'base64','content':base64.b64encode(text).decode()})
        self.fetch.side_effect = [doc(b'first'),doc(b'other file'),doc(b'other ref'),doc(b'changed')]
        g = self.client()
        g.mark_public('Org/Project','a')
        self.assertEqual(g.raw('Org/Project','Main','AI/SKILL.md'),b'first')
        self.assertEqual(g.raw('org/PROJECT','Main','AI/SKILL.md'),b'first')
        self.assertEqual(g.raw('Org/Project','Main','ai/SKILL.md'),b'other file')
        self.assertEqual(g.raw('Org/Project','main','AI/SKILL.md'),b'other ref')
        g.mark_public('org/project','b')
        self.assertEqual(g.raw('Org/Project','Main','AI/SKILL.md'),b'changed')
        self.assertEqual(self.fetch.call_count,4)

    def test_legacy_mixed_case_entry_and_public_allowlist(self):
        path = '/repos/Org/Public/readme'
        key = hashlib.sha256((path+'\nv1').encode()).hexdigest()
        self.state.mkdir()
        store = self.state/'github-public-cache.json'
        record = {key:dict(at=int(time.time())-3600,content='aGk=')}
        store.write_text(json.dumps(record))
        g = self.client()
        g.mark_public('Org/Public','v1')
        g.mark_public('Org/Unversioned')
        self.assertEqual(g.get(path)['content'],'aGk=')
        self.assertEqual(g.get(path.lower())['content'],'aGk=')
        self.fetch.assert_not_called()
        self.fetch.side_effect = lambda *a,**kw:reply({'encoding':'base64','content':'eA=='})
        for repo, file in [('Private','sub/SKILL.md'),('Unversioned','sub/SKILL.md'),
                           ('Public','sub/notes.md'),('Public','sub/README.md'),
                           ('Public','../SKILL.md'),('Public','sub/../SKILL.md')]:
            self.assertEqual(g.raw('Org/'+repo,'main',file),b'x')
        g.save_quota()
        canonical = hashlib.sha256((path.lower()+'\nv1').encode()).hexdigest()
        self.assertEqual(json.loads(store.read_text()),{canonical:record[key]})

    def test_quota_windows_never_restore_out_of_order_reservations(self):
        g = self.client()
        stamp = int(time.time())+24
        self.fetch.side_effect = [reply(limits()),reply({},200,**{
            'X-RateLimit-Limit':'10','X-RateLimit-Remaining':'4','X-RateLimit-Reset':str(stamp)}),
            reply({},200,**{'X-RateLimit-Limit':'10','X-RateLimit-Remaining':'8','X-RateLimit-Reset':str(stamp)})]
        g.preflight()
        g.get('/search/repositories?q=first')
        g.get('/search/repositories?q=second')
        self.assertEqual(g.quota_status()['search']['remaining'],3)

    def test_rules_updates_and_manual_search_use_saved_credential(self):
        from contextlib import redirect_stdout
        from radar.cli import main
        from radar.recommend import recommend
        record = {'source':{'repo':'o/r','strategy':'release'}, 'id':'plugin1','version':'0.9.0'}
        def request(req, **kwargs):
            self.assertEqual(req.get_header('Authorization'),'Bearer saved-fixture')
            fields = {'X-Ratelimit-Limit':'30','X-Ratelimit-Remaining':'25',
                      'X-Ratelimit-Reset':str(int(time.time())+60)}
            if req.full_url.endswith('releases/latest'):
                return reply({'tag_name':'0.9.1'}, **fields)
            return reply({'items':[]}, **fields)
        self.fetch.side_effect = request
        with (patch('radar.github.get_github_token',return_value='saved-fixture') as token,
              patch('radar.cli.scan',return_value={'items':[record]}), redirect_stdout(io.StringIO()) as output,
              patch('radar.recommend.scan',return_value={'items':[]}),
              patch('radar.recommend.recent_work',return_value={'recent_threads':[{'title':'PDF'}]})):
            for args in (['discover','--query','pdf tools'],['updates']):
                self.assertEqual(main(['--home',str(self.home),*args]),0)
            result = recommend(self.home)
        self.assertGreater(result['search_stats']['queries_succeeded'],0)
        self.assertEqual(token.call_count,3)
        self.assertTrue(all(call.args==(self.home,) for call in token.call_args_list))
        self.assertIn('update_available',output.getvalue())
        self.assertNotIn('saved-fixture',output.getvalue())
        self.assertEqual(json.loads((self.state/'github-quota.json').read_text())['auth'],'token')

    def test_rules_preserve_previous_results_on_blocked_requests(self):
        from radar.recommend import recommend
        from radar.model_config import ModelError
        for resp,code in [(401,'github_auth'),(429,'github_rate_limit')]:
            self.fetch.side_effect = lambda *args,**kwargs: reply({},resp,**{'Retry-After':'200'})
            with (patch('radar.recommend.scan',return_value={'items':[]}),
                  patch('radar.recommend.recent_work',return_value={'recent_threads':[{'title':'PDF'}]}),
                  self.assertRaises(ModelError) as error):
                recommend(self.home)
            self.assertEqual(error.exception.code,code)

    def test_no_github_credential_is_forwarded_to_codex(self):
        from radar.model_recommend import _run_model
        def run(args, **kwargs):
            Path(args[args.index('--output-last-message')+1]).write_text('{}',encoding='utf8')
            for key in ('GH_TOKEN','GITHUB_TOKEN'):
                self.assertNotIn(key,kwargs['env'])
            self.assertNotIn('fixture-value',str(args)+str(kwargs))
            return subprocess.CompletedProcess(args,0,'','')
        self.cli.side_effect = run
        with (patch.dict(os.environ,{'GH_TOKEN':'fixture-value','GITHUB_TOKEN':'fixture-value'}),
              patch('radar.model_recommend._codex_cli',return_value='codex')):
            self.assertEqual(_run_model(self.home,'local test',{}),{})
        self.cli.assert_called_once()

    def test_corrupt_cache_cannot_change_usage(self):
        self.state.mkdir()
        (self.state/'github-public-cache.json').write_bytes(b'{bad')
        self.fetch.return_value = reply(limits())
        self.assertEqual(self.client().preflight()['status'],'ok')


if __name__ == '__main__':
    unittest.main()
