"""Audit the archive or compare a fresh replay with the archived non-timing outputs."""
from pathlib import Path
import sys,os,json,csv,hashlib,tempfile,subprocess,contextlib,argparse
import pandas as pd
from gate import ROOT,commit,git,diff
from cases import ordered
from oss import oid
from analyze import analyze
from challenge import check

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def integrity():
    f=ROOT/'SHA256SUMS'
    if f.is_file():
        for row in f.read_text().splitlines():
            h,path=row.split('  ',1)
            assert digest(ROOT/path)==h,path
        print('Archive checksums passed')
    m=json.loads((ROOT/'oss/manifest.json').read_text())
    hashes={h for r in m['trees'].values() for h in r['blobs'].values()}
    assert len(hashes)==319 and len(m['trees'])==108
    for h in hashes:assert oid((ROOT/'oss/objects'/h).read_bytes())==h
    q=ROOT/'data/quix'
    src=json.loads((q/'sources.json').read_text())
    for f in json.loads((q/'manifest.json').read_text())['files']:
        assert oid(src[f['path']].encode())==f['sha']
    print('Pinned public inputs passed')
def commands(*args):
    subprocess.run([sys.executable,'-B',*map(str,args)],cwd=ROOT,check=True)
def check_agents(val):
    data=json.loads((ROOT/'agents/candidates.json').read_text())
    for a in 'ABC':
        loc=ROOT/'agents'/a
        report=json.loads((loc/'agent_report.json').read_text())
        assert len(report)==36 and all(x['passed'] for x in report)
        assert set(x['case'] for x in report)==set(ordered(a))
        for name,t in ordered(a).items():
            k=t['d']['id'];p=data[a][k];original=t['files']
            assert set(p['sources'])=={t['d']['file']} and p['case']==name
            saved=(loc/(name+'.diff')).read_bytes()
            assert hashlib.sha256(saved).hexdigest()==p['sha256']==val.loc[(a,k),'patch_sha256']
            assert (loc/(name+'.log')).stat().st_size
            with tempfile.TemporaryDirectory() as tmp:
                r=Path(tmp);git(r,'init','-q')
                b=commit(r,original,'reported failure')
                q=commit(r,{**original,**p['sources']},'candidate')
                assert diff(r,b,q)==saved,(a,name)
    assert val.patch_sha256.nunique()==41 and val.groupby('agent').tests.sum().eq(230).all()
    assert val.after.eq('{}').all() and val.before.ne('{}').all()
    print('All 108 authored diffs match sources, checksums and base validation records')
def frame(f):
    return pd.read_csv(f,dtype=str,keep_default_na=False)
def compare(a,b):
    x,y=frame(a),frame(b)
    cols=[k for k in x if not k.endswith('_ms')]
    pd.testing.assert_frame_equal(x[cols],y[cols],check_exact=True)
def check_tables(d):
    def df(name):return pd.read_csv(d/(name+'.csv'),keep_default_na=False)
    a,c,h=df('agents'),df('control'),df('oss')
    val=df('agents_validation').set_index(['agent','task'])
    assert len(val)==108 and len(df('control_validation'))==141
    check_agents(val)
    assert all(val.loc[(ag,task),'patch_sha256']==sha for ag,task,sha in
               a[['agent','task','patch_sha256']].drop_duplicates().itertuples(index=False,name=None))
    assert len(a)==4308 and len(c)==2242 and len(h)==181
    m=a[(a.family=='agent')&(a.k>0)]
    assert m.label.value_counts().to_dict()==dict(green=1020,conflict=831,new_failure=27,unresolved=273,redundant=855)
    assert m.hybrid.sum()==1020 and (m.hybrid==m.label.eq('green')).all()
    assert m.legacy.sum()==645 and m['post'].sum()==1290
    assert m.loc[m.label.eq('new_failure'),'task'].unique().tolist()==['sc_requeue_ttl']
    assert (m.loc[m.label=='conflict','check_exit']==0).all()
    assert a[a.family=='external'].hybrid.sum()==144
    stress=a[a.family=='stress']
    assert stress[stress.label=='new_failure'].hybrid.sum()==3
    assert stress[stress.label=='new_failure'].strict.sum()==0
    assert h.rebuild.value_counts().to_dict()==dict(changed=155,noop=1,conflict=24,error=1)
    assert h[h.rebuild=='changed'].equals_later.astype(str).eq('True').all()
    extra=df('additional');assert len(extra)==2160 and extra.equal.sum()==2160
    original=pd.read_csv(ROOT/'data/controlled_baseline.csv')
    cmp=c[c.family=='controlled'].reset_index(drop=True)
    assert len(cmp)==len(original)==1728 and cmp.groupby('split').session.nunique().sum()==54
    for k,v in [('task','defect_id'),('k','k_commits'),('mode','evolution_kind'),('split','split'),
        ('session','session_id'),('repo','repo'),('style','patch_style'),('churn','churn_regime'),
        ('v3_label','outcome'),('post','post_ast_overlap'),('pre','pre_ast_overlap'),
        ('file','file_overlap'),('legacy','hybrid_overlap'),('tip_red','head_pass_before')]:
        expected=original[v]
        if k=='mode':expected=expected.str[:2]
        if v.endswith('_overlap') or k=='tip_red':expected=1-expected
        assert cmp[k].equals(expected),(k,v)
    assert (cmp.git_result.isin(['changed','noop'])==original.apply_clean).all()
    assert (cmp.after.eq('{}')==original.head_pass_after).all()
    print('Matched the controlled baseline, main comparisons, extra inputs and historical stages')
def timing_tables(tmp):
    sys.path.insert(0,str(ROOT/'data/events/source'))
    import timing,analyze_timing
    timing.out=tmp/'events';timing.out.mkdir()
    with (tmp/'events.log').open('w') as f, contextlib.redirect_stdout(f):analyze_timing.analyze()
    for f in timing.out.glob('*.csv'):compare(f,ROOT/'data/events/out'/f.name)
    df=pd.read_csv(timing.out/'events.csv')
    assert (len(df),df.current.nunique())==(86,79)
    print('Reconstructed all 86 timing decisions and budget comparisons')
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--full',action='store_true',help='Also execute all 6,550 local and 181 historical replays')
    parser.add_argument('--workers',type=int,default=6)
    parser.add_argument('--keep',type=Path,help='Store regenerated records in this new directory')
    args=parser.parse_args()
    if not __debug__:raise RuntimeError('Use Python with assertions enabled')
    integrity()
    commands('code/test_v4.py')
    with tempfile.TemporaryDirectory() as d:
        tmp=args.keep.resolve() if args.keep else Path(d)
        if args.keep:tmp.mkdir(parents=True,exist_ok=False)
        timing_tables(tmp)
        base=ROOT/'results';src=base
        if args.full:
            src=tmp/'results'
            for g in ('control','agents'):
                commands('code/experiment.py',g,'--workers',args.workers,'--out',src)
                for tail in ('.csv','_validation.csv'):compare(src/(g+tail),base/(g+tail))
            commands('code/oss.py','--workers',min(3,args.workers),'--out',src)
            compare(src/'oss.csv',base/'oss.csv')
            check(src);compare(src/'additional.csv',base/'additional.csv')
        check_tables(src)
        tab=tmp/'analysis';analyze(src,tab)
        for f in (ROOT/'analysis').glob('*.csv'):
            if args.full and f.name=='timing.csv':continue
            compare(f,tab/f.name)
        commands('code/figures.py','--tables',tab,'--out',tmp/'figures')
        print('Analysis and figures rebuilt. All checked non-timing results agree.')
        if args.keep:print('Fresh outputs',tmp)
if __name__=='__main__':main()
