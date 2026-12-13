"""Publish explicitly selected code and captured artifacts to the authorized private repo."""
import argparse,gzip,hashlib,json,os,shutil,subprocess,sys,tempfile,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
REMOTE='git@github.com:eihei317/usd-liquidity.git'
REPO=ROOT/'.sync/repository'
def git(*args):
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    wrapper = Path(r'C:\Users\Administrator\Downloads\推特信息自动化\.runtime\git-ssh.exe')
    if wrapper.exists():
        env.update(GIT_SSH=str(wrapper), GIT_SSH_VARIANT='ssh')
        env.pop('GIT_SSH_COMMAND', None)
    command = ['git', '-c', 'safe.directory=' + REPO.as_posix(), *args]
    network = args[0] in {'clone', 'fetch', 'pull', 'push', 'ls-remote', 'merge', 'sparse-checkout'}
    timeout = 1200 if network else 180
    started = time.monotonic()
    if network:
        print('[github] start ' + args[0], flush=True)
    # Files avoid waiting forever for inherited pipes held by SSH descendants.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(command, cwd=REPO if REPO.exists() else ROOT,
                                   env=env, stdout=stdout, stderr=stderr)
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                           capture_output=True, timeout=20)
            process.wait(timeout=10)
            raise RuntimeError(f'Git {args[0]} timed out after {timeout}s; process tree stopped')
        stdout.seek(0)
        stderr.seek(0)
        output = stdout.read().decode('utf-8', errors='replace').strip()
        error = stderr.read().decode('utf-8', errors='replace').strip()
    if process.returncode:
        raise RuntimeError(error or f'Git {args[0]} failed ({process.returncode})')
    if network:
        print(f'[github] done {args[0]} {time.monotonic() - started:.1f}s', flush=True)
    return output

def sync(run,phase):
    run=Path(run).resolve()
    if not run.is_relative_to((ROOT/'output/runs').resolve()):raise ValueError('Invalid captured run')
    REPO.parent.mkdir(exist_ok=True)
    if not (REPO/'.git').exists():git('clone','--filter=blob:none','--no-checkout',REMOTE,str(REPO))
    if git('remote','get-url','origin')!=REMOTE:raise RuntimeError('Unexpected sync remote')
    if git('branch','--show-current')!='main':raise RuntimeError('Expected main branch')
    git('config', 'remote.origin.promisor', 'true')
    git('config', 'remote.origin.partialclonefilter', 'blob:none')
    git('sparse-checkout', 'set', '--cone', 'scripts', 'prompts', 'frontend',
        'eval', 'artifacts/runs/' + run.name)
    git('fetch', '--filter=blob:none', '--no-tags', 'origin', 'main')
    git('merge', '--ff-only', 'FETCH_HEAD')
    for folder in ('scripts','prompts','frontend','eval'):
        shutil.copytree(ROOT/folder,REPO/folder,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','data.js','*.db'))
    for name in ('local_app.py','requirements.txt','投资辅助升级方案.txt','提速改造说明.txt','github_sync.json','AGENTS.md'):
        if (ROOT/name).exists():shutil.copy2(ROOT/name,REPO/name)
    dest=REPO/'artifacts/runs'/run.name;dest.mkdir(parents=True,exist_ok=True)
    latest=run/'work/output/latest'
    for p in latest.glob('*.json'):shutil.copy2(p,dest/p.name)
    for name in ('bundle.json','brief.md','dashboard.html','manifest.json','research_record.json','research_review.json'):
        if (run/name).exists():shutil.copy2(run/name,dest/name)
    coverage=run/'work/output/history_coverage.json'
    if coverage.exists():shutil.copy2(coverage,dest/'history_coverage.json')
    db=run/'work/output/usd_liquidity.db'
    database_hash=None
    if db.exists():
        with db.open('rb') as stream:database_hash=hashlib.file_digest(stream,'sha256').hexdigest()
        previous_export={}
        try:previous_export=json.loads((dest/'export_manifest.json').read_text(encoding='utf-8'))
        except (OSError,ValueError):pass
        archive=dest/'history.sqlite.gz'
        reuse=(archive.exists() and previous_export.get('history_database_sha256')==database_hash
               and previous_export.get('files',{}).get('history.sqlite.gz')==hashlib.sha256(archive.read_bytes()).hexdigest())
        if not reuse:
            with db.open('rb') as src,gzip.open(archive,'wb') as out:shutil.copyfileobj(src,out)
        print('[github] history archive '+('reused (hash verified)' if reuse else 'compressed'),flush=True)
    hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in dest.iterdir() if p.is_file() and p.name!='export_manifest.json'}
    (dest/'export_manifest.json').write_text(json.dumps({'run_id':run.name,'phase':phase,'files':hashes,'history_database_sha256':database_hash},ensure_ascii=False,indent=2),encoding='utf-8')
    (REPO/'artifacts/latest.json').write_text(json.dumps({'run_id':run.name,'phase':phase},ensure_ascii=False),encoding='utf-8')
    git('add','scripts','prompts','frontend','eval','local_app.py','requirements.txt','投资辅助升级方案.txt','提速改造说明.txt','github_sync.json','AGENTS.md','artifacts')
    staged=git('diff','--cached','--name-only').splitlines()
    for name in staged:
        if any(part in {'.workbuddy','.runtime','.repair','secrets','config','.sync'} for part in Path(name).parts):raise RuntimeError('Protected path in staged export')
        path=REPO/name
        if path.exists() and path.suffix not in {'.gz'}:
            body=path.read_bytes()
            if (b'-----BEGIN '+b'OPENSSH PRIVATE KEY-----') in body:raise RuntimeError('Credential found in export')
    if git('diff','--cached','--name-only'):
        git('-c','user.name=Codex','-c','user.email=codex@localhost','commit','-m',f'Capture {run.name}: {phase}')
    git('push','origin','main')
    head=git('rev-parse','HEAD');remote=git('ls-remote','origin','refs/heads/main').split()[0]
    if head!=remote:raise RuntimeError('Remote verification failed')
    print('[github] pushed and verified '+head,flush=True)
    return {'repository':'https://github.com/eihei317/usd-liquidity','commit':head,'phase':phase}
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--run',required=True);a.add_argument('--phase',choices=['capture','result'],required=True);v=a.parse_args();sync(v.run,v.phase)
