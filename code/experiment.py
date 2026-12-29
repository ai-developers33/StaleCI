"""Run Git replay, logging test transitions and separate textual outcomes."""
import os,sys,hashlib,json,tempfile,csv,time,subprocess,argparse,concurrent.futures as cf
from pathlib import Path
from collections import Counter
from itertools import chain
from gate import ROOT,ENV,git,apply,diff,commit,snap,screen
from scenarios import controlled,probes,agent_cases,ordered
def digest(data):
    return hashlib.sha256(data).hexdigest()

def run_suite(root):
    start=time.perf_counter_ns()
    p=subprocess.run([sys.executable,'-B','-S',str(ROOT/'code/measure.py')],cwd=root,env=ENV,
        capture_output=True,text=True,timeout=30)
    if p.returncode:raise RuntimeError(p.stderr)
    v=json.loads(p.stdout);v['ms']=round((time.perf_counter_ns()-start)/1e6,4)
    return v

def evaluate(job):
    meta,a,intermediate,patched=job
    tip=intermediate[-1] if intermediate else a
    with tempfile.TemporaryDirectory(prefix='episode_') as tmp:
        r=Path(tmp);git(r,'init','-q')
        b=commit(r,a,'reported failure')
        p=commit(r,patched,'candidate')
        data=diff(r,b,p)
        git(r,'checkout','-q','--detach',b)
        h=b
        for step,state in enumerate(intermediate):h=commit(r,state,'intervention '+str(step))
        verdict,tm=screen(r,b,p,h,a,patched,tip)
        before=run_suite(r)
        check=git(r,"apply","--check","--3way","-",patch=data,ok=False).returncode
        start=time.perf_counter_ns()
        outcome=apply(r,data)
        elapsed=round((time.perf_counter_ns()-start)/1e6,4)
        after=None
        F=set(before['issues']);N=set();resolved=set();G=set()
        if outcome in ('changed','noop'):
            after=run_suite(r)
            if set(before['outcomes'])!=set(after['outcomes']):
                raise ValueError(('test collection changed',meta,before,after))
            G=set(after['issues']);N=G-F;resolved=F-G
            if N:label='new_failure'
            elif not F or outcome=='noop':label='redundant'
            elif G:label='unresolved'
            else:label='green'
        else:label=outcome
        legacy=('WASTED' if not F else 'CONFLICT') if after is None else (
            ('REGRESSION' if G else 'WASTED') if not F else ('REGRESSION' if G else 'BENEFICIAL'))
        # Test-based and merge-based rules are separate, explicitly charged diagnostics.
        checks={'all':True,'current':meta['k']==0,'lag1':meta['k']<=1,**verdict,
            'test_tip':bool(F),'trial':outcome=='changed',
            'post_trial':verdict['post'] and outcome=='changed',
            'test_trial':bool(F) and outcome=='changed'}
        def ids(ss):return '|'.join(sorted(ss))
        def trace(v):
            return json.dumps(v['issues'],sort_keys=True) if v else 'not_run'
        return {**meta,'base':b,'patch_sha256':digest(data),'tip':h,'check_exit':check,'git_result':outcome,
            'label':label,'v3_label':legacy,'tests':len(before['outcomes']),
            'before':trace(before),'after':trace(after),'new_ids':ids(N),'fixed_ids':ids(resolved),
            'target_removed':int(bool(resolved)),'tip_red':int(bool(F)),
            'tip_ms':before['ms'],'after_ms':after['ms'] if after else '',
            'screen_ms':tm,'merge_ms':elapsed,**{k:int(bool(v)) for k,v in checks.items()}}
def validate(job):
    meta,base,_,p=job
    with tempfile.TemporaryDirectory() as tmp:
        r=Path(tmp);git(r,'init','-q')
        b=commit(r,base,'reported failure');start=run_suite(r)
        q=commit(r,p,'candidate');end=run_suite(r)
        assert set(start['outcomes'])==set(end['outcomes'])
        assert start['issues'] and not end['issues'],(meta,start,end)
        return {**meta,'patch_sha256':digest(diff(r,b,q)), 'tests':len(start['outcomes']),
            'before':json.dumps(start['issues'],sort_keys=True),'after':json.dumps(end['issues'],sort_keys=True)}
def write_rows(path,rows):
    with path.open('w',newline='') as out:
        w=None
        for i,row in enumerate(rows,1):
            if w is None:
                w=csv.DictWriter(out,fieldnames=list(row));w.writeheader()
            w.writerow(row)
            if i%500==0:print(path.name,i,flush=True)
    print(path.name,i,'done',flush=True)
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('group',choices=['control','agents'])
    ap.add_argument('--workers',type=int,default=6);ap.add_argument('--out',type=Path,default=ROOT/'out')
    config=ap.parse_args();out=config.out;out.mkdir(exist_ok=True,parents=True)
    jobs=list(chain(controlled(),probes()) if config.group=='control' else agent_cases())
    distinct={}
    for job in jobs:
        meta,a,_,p=job
        key=(meta['task'],meta['agent'],meta['style'],digest(json.dumps([a,p],sort_keys=True).encode()))
        distinct.setdefault(key,job)
    with cf.ThreadPoolExecutor(max_workers=config.workers) as pool:
        write_rows(out/(config.group+'_validation.csv'),pool.map(validate,distinct.values()))
        write_rows(out/(config.group+'.csv'),pool.map(evaluate,jobs))
if __name__=='__main__':main()
