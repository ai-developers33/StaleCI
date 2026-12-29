"""V7 preflight. Require a complete matrix and compare each episode with the archived local reference."""
import argparse,csv,json,math
from pathlib import Path

def matrix():
    plat=[('linux_x64','ubuntu-24.04','Linux',('x86_64','amd64')),
          ('linux_arm64','ubuntu-24.04-arm','Linux',('arm64','aarch64')),
          ('macos_arm64','macos-15','Darwin',('arm64','aarch64'))]
    m={}
    for label,runner,osname,arch in plat:
        jobs=[(1,'warm'),(2,'warm'),(4,'cold')] if osname=='Darwin' else [(c,b) for c in [1,2,4] for b in ['cold','warm']]
        for c,b in jobs:
            m[f'{len(m)+1:02}_{label}_{c}x_{b}']=(runner,osname,arch,str(c),b)
    return m

def require(ok,msg):
    if not ok: raise ValueError(msg)
def read(p):
    with p.open(encoding='utf8',newline='') as f:return list(csv.DictReader(f))
def reference(root):
    seen=set(); exp={}
    direct={int(r['row_index']):r for r in read(root/'results/line_imports_decisions_v6.csv') if r['dataset']=='agents'}
    for i,r in enumerate(read(root/'results/agents.csv')):
        key=(r['task'],r['agent'])
        if r['family']!='agent' or int(r['k'])<=0 or key in seen:continue
        seen.add(key)
        a={k:r[k] for k in ['repo','task','agent','k','mode']}
        require(all(r[k]==direct[i][k] for k in ['task','agent','k','mode']),'Import reference mismatch')
        a.update(git_apply_result=r['git_result'],file_admit=r['file'],line_admit=r['line'],
                 line_imports_admit=direct[i]['line_imports'],symmetric_hybrid_admit=r['hybrid'],
                 strict_admit=r['strict'],passed_after=str(int(r['label']=='green')) if r['git_result']=='changed' else '-1')
        exp[str(len(exp)+1)]=a
        if len(exp)==72:break
    require(len(exp)==72,'Incomplete archive reference')
    return exp
def check_one(p,exp,m=None):
    rows=read(p)
    require(len(rows)==72 and {r['episode_id'] for r in rows}==set(exp),f'{p.name}: need exactly 72 unique episodes')
    s=rows[0]['shard_id']
    require(p.name==f'shard_{s}.csv',f'{p.name}: wrong shard file name')
    meta=json.loads(p.with_name(p.stem+'_meta.json').read_text())
    require(meta.get('episodes')==72 and meta.get('git_version') and meta.get('python_version'),f'{s}: incomplete metadata')
    if m is not None:
        require(s in m,f'{s}: unexpected configuration')
        label,osname,isa,conc,cache=m[s]
        require((meta['runner_label'],meta['os_system'],str(meta['concurrency']),meta['cache_mode'])==(label,osname,conc,cache)
                and meta['isa'].lower() in isa,f'{s}: wrong runner, machine or configuration')
    for r in rows:
        for k in ['shard_id','runner_label','os_system','isa','cpu_model','concurrency','cache_mode']:
            require(r[k]==str(meta[k]), f'{s}: metadata disagrees for {k}')
        for k,v in exp[r['episode_id']].items():
            require(r[k]==v, f"{s} episode {r['episode_id']}: {k} differs from reference ({r[k]} vs {v})")
        for k in ('line_only_ms','direct_imports_extra_ms','post_ast_cached_extra_ms','post_ast_uncached_extra_ms','merge_ms','unittest_ms'):
            x=float(r[k]);require(math.isfinite(x) and x>=0,f'{s}: invalid timing {k}')
    return s
def validate(root,folder):
    ref=reference(root);m=matrix()
    files=list(folder.rglob('shard_*.csv'));med=list(folder.rglob('shard_*_meta.json'))
    require(len(files)==len(med)==15,f'Incomplete matrix: {len(files)} CSV, {len(med)} metadata. Need 15 of each.')
    ids=[check_one(p,ref,m) for p in files]
    require(set(ids)==set(m),'Duplicate or missing shard IDs')
    return 'All 15 configurations and 1,080 episode rows match the archived reference. Compare timing separately.'
if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('root',type=Path,help='extracted V7 replication root')
    ap.add_argument('folder',type=Path,help='downloaded GitHub shard folder')
    ap.add_argument('--single-local',action='store_true',help='diagnose one local shard only, without a matrix verdict')
    a=ap.parse_args()
    try:
        if a.single_local:
            files=list(a.folder.rglob('shard_*.csv'));require(len(files)==1,'Need one local shard CSV')
            print('Local check only:',check_one(files[0],reference(a.root)), '72 reference matches. Cross-platform evidence unavailable.')
        else:print(validate(a.root,a.folder))
    except (KeyError,ValueError,OSError) as e:raise SystemExit(f'REJECTED: {e}')
