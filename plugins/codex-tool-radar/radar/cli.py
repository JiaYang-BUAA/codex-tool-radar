import argparse
from contextlib import ExitStack
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from .github import GitHub, search, valid_repo
from .history import recent_work
from . import batches, rec_history, retry
from .inventory import scan
from .installed import apply_sources, effective
from .identity import InstalledIndex
from .model_config import ModelError
from .scheduler import load_settings, process_lock, tick
from .state import atomic_json, read_json
from .updates import check_updates, _local_tree, _signature


def _cached_updates(path):
    """A damaged derived report should not prevent the next refresh."""
    try:
        return read_json(path, {})
    except ValueError:
        return {}


def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    p = argparse.ArgumentParser(description='Codex Tool Radar — read-only discovery and update checks')
    p.add_argument('--home', type=Path, default=Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')))
    p.add_argument('--state-dir', type=Path, help='Own metadata only; defaults to CODEX_HOME/tool-radar')
    p.add_argument('--output', type=Path, help='Write JSON report to this path instead of stdout')
    subs = p.add_subparsers(dest='command', required=True)
    context = subs.add_parser('context', help='Read local recent thread titles and actual tool-use evidence')
    context.add_argument('--days', type=int, help='Defaults to the configured recommendation window')
    context.add_argument('--limit', type=int, default=30)
    diagnosis = subs.add_parser('diagnose', help='Analyze repeated work using recommendation settings (may use model credits)')
    diagnosis.add_argument('--run-id', help=argparse.SUPPRESS)
    subs.add_parser('inventory', help='Inventory local skills, MCP configurations and cached plugins')
    rec = subs.add_parser('recommend', help='Recommend GitHub tools from recent local work')
    rec.add_argument('--run-id', help=argparse.SUPPRESS)
    rec.add_argument('--resume-id', help=argparse.SUPPRESS)
    rec.add_argument('--next-batch',action='store_true',help=argparse.SUPPRESS)
    subs.add_parser('schedule-tick', help='Run due persistent schedule checks (internal task entrypoint)')
    discover = subs.add_parser('discover', help='Search GitHub using explicitly supplied generic keywords')
    discover.add_argument('--query', action='append', required=True)
    discover.add_argument('--limit', type=int, default=15)
    updates = subs.add_parser('updates', help='Check known upstreams; never install or upgrade')
    updates.add_argument('--id', action='append', help='Only inspect selected inventory IDs')
    updates.add_argument('--limit', type=int, default=20)
    updates.add_argument('--full', action='store_true', help='Check all supported sources in resumable batches')
    updates.add_argument('--run-id', help=argparse.SUPPRESS)
    track = subs.add_parser('track', help='Register a verified GitHub origin in radar metadata')
    track.add_argument('--id', required=True)
    track.add_argument('--repo', required=True)
    track.add_argument('--ref', default='HEAD')
    track.add_argument('--subpath', default='')
    track.add_argument('--strategy', choices=['tree', 'release'], default='tree')
    track.add_argument('--version', help='Verified installed release version (release strategy only)')
    record = subs.add_parser('record', help='Remember a repository actually shown or explicit user feedback')
    record.add_argument('--repo', required=True)
    record.add_argument('--feedback', choices=['shown', 'accepted', 'rejected'], default='shown')
    args = p.parse_args(argv)
    state_dir = args.state_dir or args.home / 'tool-radar'
    locks = ExitStack()
    try:
        if args.command in ('track', 'updates', 'record'):
            # Serialize direct CLI writers too, including the read-modify step.
            locks.enter_context(process_lock(state_dir / (args.command + '.lock')))
        if args.command == 'schedule-tick':
            result = tick(args.home, Path(__file__).resolve().parents[1])
        elif args.command == 'diagnose':
            # Share the usage writer lock with direct and scheduled recommendations.
            with process_lock(args.home / 'tool-radar' / 'recommend.lock'):
                run_id = args.run_id if args.run_id is not None else os.urandom(16).hex()
                if not retry.valid_id(run_id):
                    raise ValueError('Invalid diagnosis run ID')
                from .ai_diagnosis import run_diagnosis
                result = run_diagnosis(args.home, state_dir, load_settings(args.home), run_id)
        elif args.command == 'recommend':
            # Also protect direct CLI callers, beyond the scheduler/server run.lock.
            with process_lock(args.home / 'tool-radar' / 'recommend.lock'):
                settings = load_settings(args.home)
                count = settings['recommendation_count']
                if args.next_batch and (not args.run_id or args.resume_id):
                    raise ModelError('batch_expired')
                if args.resume_id is not None and (not args.run_id or not retry.valid_id(args.resume_id)):
                    raise ModelError('resume_invalid')
                attempt = retry.Attempt(state_dir, settings, args.run_id, args.resume_id) if args.run_id else None
                if attempt and (args.next_batch or attempt.next_batch):
                    attempt.next_batch = True
                    if not attempt.previous or attempt.previous['stage'] == 'search':
                        attempt.batch = batches.load(state_dir,settings)
                if attempt and attempt.previous and attempt.previous['stage'] == 'saving':
                    from .model_recommend import clean_selections
                    result = attempt.previous['result']
                    active = effective(args.home, scan(args.home, identity_only=True)['items'], state_dir)
                    index = InstalledIndex(active)
                    clean = clean_selections(result.get('candidates', []), index)
                    if result.get('candidates') and not clean:
                        retry.clear(state_dir)
                        raise ModelError('resume_filtered')
                    result['candidates'] = clean
                elif settings['use_codex_model']:
                    from .model_recommend import recommend_with_codex
                    result = recommend_with_codex(args.home, limit=count, settings=settings, state_dir=state_dir,
                                                  **({'attempt':attempt} if attempt else {}))
                    if not isinstance(result, dict) or result.get('recommendation_mode') != settings['model_provider']:
                        raise RuntimeError('Model recommendation did not return a verified model result')
                else:
                    from .recommend import recommend
                    if attempt:
                        attempt.stage('search')
                    result = recommend(args.home, limit=count, min_stars=settings['min_stars'],
                                       state_dir=state_dir, **rec_history.windows(settings),
                                       **({'attempt':attempt,'settings':settings} if attempt else {}))
                if attempt:
                    result['round_id'] = attempt.round_id
                    if not result.get('partial_error'):
                        attempt.stage('saving')
                        attempt.save('saving', None, result=result)
                result.update(rec_history.windows(settings))
                result['generated_at'] = datetime.now(timezone.utc).isoformat()
                if not result.get('search_stats',{}).get('ranking_fallback'):
                    with process_lock(state_dir/'record.lock'):
                        rec_history.record_report(state_dir, result)
                    if result.get('search_stats',{}).get('next_batch') and not result.get('candidates'):
                        result['search_stats']['batch_empty'] = True
        elif args.command == 'context':
            days = args.days if args.days is not None else load_settings(args.home)['work_days']
            result = recent_work(args.home, days=max(1, min(days, 365)), limit=max(1, min(args.limit, 100)))
            from .efficiency import diagnose
            try:
                active = effective(args.home,scan(args.home,identity_only=True)['items'],state_dir)
                result['efficiency'] = diagnose(args.home,result,active,state_dir)
            except (OSError, ValueError, RuntimeError):
                # The optional installation overlay must not disable basic usage statistics.
                result.setdefault('warnings',[]).append('本机工具信息暂不可读，未生成效率诊断。')
        elif args.command == 'record':
            repo = valid_repo(args.repo).lower()
            rec_history.feedback(state_dir, repo, args.feedback)
            result = {'recorded': repo, 'feedback': args.feedback}
        else:
            inventory = scan(args.home)
            if args.command in ('inventory', 'track'):
                config = read_json(state_dir / 'sources.json', {})
                apply_sources(inventory['items'], config)
            else:
                inventory['items'] = effective(args.home, inventory['items'], state_dir, identity_only=False)
            if args.command == 'inventory':
                result = inventory
            elif args.command == 'track':
                if args.id not in {i['id'] for i in inventory['items']}:
                    p.error('Unknown inventory ID; run inventory first')
                valid_repo(args.repo)
                subpath = args.subpath.replace('\\', '/').strip('/')
                if '..' in subpath.split('/') or ':' in subpath:
                    p.error('Subpath must be a repository-relative directory')
                config[args.id] = {'repo': args.repo, 'ref': args.ref, 'subpath': subpath,
                                   'strategy': args.strategy, 'evidence': 'explicit_source_registration'}
                if args.version:
                    selected = next(i for i in inventory['items'] if i['id'] == args.id)
                    try:
                        signature = _signature(_local_tree(Path(selected['path'])))
                    except (ValueError, OSError):
                        p.error('Cannot fingerprint installation directory; do not register an unverified installed version')
                    config[args.id]['version'] = args.version
                    config[args.id]['installation_signature'] = signature
                atomic_json(state_dir / 'sources.json', config)
                result = {'tracked': args.id, 'source': config[args.id]}
            elif args.command == 'discover':
                history = rec_history.history(state_dir)
                blocked = rec_history.excluded(history, load_settings(args.home)['repeat_days'])
                github = GitHub()
                github.configure(args.home)
                locks.callback(github.save_quota)
                blocked |= InstalledIndex(inventory['items']).whole_repos
                result = search(github, args.query, inventory['items'], set(history),
                                max(1, min(args.limit, 30)), excluded=blocked)
            else:
                items = [row for row in inventory['items'] if not row.get('managed_by')]
                if args.full and args.id:
                    p.error('Full check cannot select individual IDs')
                if args.id:
                    missing = set(args.id) - {i['id'] for i in items}
                    if missing:
                        p.error('Unknown inventory ID')
                    items = [i for i in items if i['id'] in args.id]
                baselines = read_json(state_dir / 'baselines.json', {})
                github = GitHub()
                github.configure(args.home)
                locks.callback(github.save_quota)
                checks = _cached_updates(state_dir / 'update-checks.json')
                prior = _cached_updates(state_dir / 'reports' / 'updates.json') if not args.id else {}
                if args.full:
                    from .update_run import full_check
                    result = full_check(state_dir,items,github,checks,baselines,prior,
                                        limit=args.limit,run_id=args.run_id)
                else:
                    # Rotate known sources by oldest attempt; a permanently failing source must not starve others.
                    items = sorted(items, key=lambda i: (checks.get(i['id'], ''), i['id']))
                    selected, deferred, count = [], [], 0
                    for item in items:
                        if item.get('source') and count >= max(1, args.limit):
                            deferred.append(item['id'])
                        else:
                            selected.append(item)
                            count += bool(item.get('source'))
                    result = check_updates(selected, github, baselines)
                    checked_at = datetime.now(timezone.utc).isoformat()
                    for row in result['results']:
                        row['checked_at'] = checked_at
                        row['checked_this_run'] = True
                        checks[row['id']] = checked_at
                    atomic_json(state_dir / 'update-checks.json', checks)
                    baselines.update(result.pop('baselines', {}))
                    atomic_json(state_dir / 'baselines.json', baselines)
                    if not args.id:
                        retained = [dict(row, checked_this_run=False) for row in prior.get('results', [])
                                    if row.get('id') in deferred]
                        result['results'].extend(retained)
                    result['deferred_ids'] = deferred
                result['inventory_warnings'] = inventory.get('warnings', [])
        if args.command != 'recommend':
            result['generated_at'] = datetime.now(timezone.utc).isoformat()
        if args.output:
            atomic_json(args.output, result, backup=args.output.parent == state_dir / 'reports')
            print(str(args.output.resolve()))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except ModelError as exc:
        from .diagnostics import encode_error
        print(encode_error(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Radar failed ({type(exc).__name__}); inspect local file access/JSON without exposing credentials.', file=sys.stderr)
        return 1
    finally:
        locks.close()


if __name__ == '__main__':
    raise SystemExit(main())
