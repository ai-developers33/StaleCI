"""Regenerate the descriptive tables and paired task-cluster sensitivity intervals."""
import argparse,json
from pathlib import Path
import numpy as np
import pandas as pd
from gate import ROOT

POLICIES='all current lag1 file line pre post two extended legacy hybrid strict test_tip trial post_trial test_trial'.split()
OUTCOMES='green conflict new_failure unresolved redundant'.split()
# Fields are weights for conflict, new failure, unresolved and redundant. Success has weight +1.
COSTS={'balanced':(.75,2,.25,.25),'conservative':(1.25,3,.40,.40),
       'aggressive':(.40,1.25,.15,.15),'free_unresolved':(.75,2,0,.25),'equal_red':(.75,2,2,.25)}
def reward(df,name):
    return df.label.map(dict(zip(OUTCOMES,[1]+[-x for x in COSTS[name]])))
def stats(df,name):
    assert set(df.label)<=set(OUTCOMES) and len(df)
    b=reward(df,'balanced')
    ref=(df.label=='green').sum()
    for p in POLICIES:
        ok=df[p].eq(1)
        admitted=df[ok]
        d=dict(group=name,policy=p,n=len(df),available=ref,admit=ok.sum(),
               **admitted.label.value_counts().reindex(OUTCOMES,fill_value=0).to_dict())
        # Each attempted clean, nonempty merge triggers a new suite. A trial's index can be reused.
        trials={'trial':len(df),'post_trial':df.post.sum(),'test_trial':df.test_tip.sum()}
        d['merge_calls']=trials.get(p,ok.sum())
        d['tip_suites']=len(df) if p in ('test_tip','test_trial') else 0
        d['post_suites']=admitted.git_result.eq('changed').sum()
        d['retained_pct']=100*d['green']/ref if ref else None
        for cost in COSTS:d[cost]=100*(reward(df,cost)*ok).mean()
        yield d

def paired(arr,key,group,applied,ref,measure):
    # Cluster codes are sorted. The same draws pair every policy comparison.
    sub=pd.DataFrame({'id':arr[key],'gain':applied-ref,'n':np.ones(len(arr),dtype=int)})
    x=sub.groupby('id',sort=True).sum()
    g=x.gain.to_numpy();n=x.n.to_numpy()
    draws=np.random.default_rng(61026).integers(0,len(g),(10000,len(g)))
    vals=100*g[draws].sum(axis=1)/n[draws].sum(axis=1)
    lo,hi=np.quantile(vals,[.025,.975])
    return dict(group=group,cluster=key,clusters=len(g),measure=measure,estimate=100*g.sum()/n.sum(),
                lower=lo,upper=hi,positive=(g>0).sum(),tied=(g==0).sum(),negative=(g<0).sum())

def analyze(src,dest):
    dest.mkdir(parents=True,exist_ok=True)
    def save(d,n):d.to_csv(dest/(n+'.csv'),index=False,float_format='%.6f')
    a,c,o=[pd.read_csv(src/(s+'.csv'),keep_default_na=False) for s in ('agents','control','oss')]
    for d in (a,c):
        assert not d.parse_error.sum() and not set(d.label)-set(OUTCOMES)
        assert (d.hybrid==(d.post&d.line)).all()
        assert (d.strict==(d.extended&d.line)).all()
    main=a[(a.family=='agent') & (a.k>0)].copy()
    full=a[a.family=='agent']
    quix=a[a.family=='external']; stress=a[a.family=='stress']
    original=c[c.split.isin(['primary_test','transport_test'])]
    assert (len(main),len(full),len(quix),len(stress),len(original))==(3006,3888,216,204,1296)
    groups={'main':main,'main_including_current':full,'public':quix,'stress':stress,'control_tests':original}
    for prefix,x,field in [('control',c,'split'),('noise',c[c.family=='noise'],'style'),
            ('main_split',main,'split'),('batch',main,'agent'),('task',main,'task'),
            ('system',main,'repo'),('mode',main,'mode'),('lag',main,'k'),('churn',main,'churn'),
            ('public',quix,'mode'),('stress',stress,'mode'),('boundary',c[c.family=='boundary'],'task'),
            ('probe',c[c.family=='probe'],'mode')]:
        for k,part in x.groupby(field):groups[prefix+'_'+str(k)]=part
    # Each (task, edit type, agent) gets the same weight, then collapse duplicate candidate bytes.
    groups['main_one_per_cell']=main.drop_duplicates(['task','mode','agent'])
    groups['main_no_duplicate_patches']=main.drop_duplicates(['split','session','index','patch_sha256'])
    groups['main_without_requeue']=main[main.task!='sc_requeue_ttl']
    save(pd.DataFrame([row for name,df in groups.items() for row in stats(df,name)]),'policies')
    rows=[]
    for name,d in [('main',main),('public',quix),('stress',stress),('control_tests',original)]:
        d=d.copy()
        d['schedule']=d.split+'_'+d.session.astype(str)
        for key in (['task','schedule'] if name in ['main','control_tests'] else ['task']):
            for p in POLICIES:
                for typ,r in [('balanced',reward(d,'balanced')),('green',d.label.eq('green').astype(int)),
                              ('conflict',d.label.eq('conflict').astype(int)),('new_failure',d.label.eq('new_failure').astype(int))]:
                    rows.append(dict(other=p,**paired(d,key,name,r*d.hybrid,r*d[p],typ)))
    for col in ['file','pre','post','line','hybrid','legacy','strict','parse_error']:
        o[col]=o[col].astype(str).map({'True':1,'False':0,'':0})
    hist=o[o.rebuild=='changed']
    assert (hist.effect=='changed').all()
    for p in ['file','line','post','strict']:
        rows.append(dict(other=p,**paired(hist,'patch','history',hist.hybrid,hist[p],'retained')))
    save(pd.DataFrame(rows),'contrasts')
    htab=[]
    for k,frame in [('all',o),*list(o.groupby('repo'))]:
        x=frame[frame.rebuild=='changed']
        htab.append(dict(repo=k,total=len(frame),sources=frame.patch.nunique(),conflicts=frame.rebuild.eq('conflict').sum(),
                    errors=frame.rebuild.eq('error').sum(),noop=frame.rebuild.eq('noop').sum(),valid=len(x),
                    distinct_valid=x.patch.nunique(),matches=x.equals_later.astype(str).eq('True').sum(),
                    **x[['file','line','post','hybrid','legacy','strict','parse_error']].sum().to_dict()))
    save(pd.DataFrame(htab),'history')
    times=[]
    for g,x in [('main',main),('controlled_variance',c[c.split=='variance']),('public',quix)]:
        for k in ['screen_ms','merge_ms','tip_ms','after_ms']:
            v=pd.to_numeric(x[k],errors='coerce').dropna()
            times.append(dict(group=g,operation=k,n=len(v),median=v.median(),p95=v.quantile(.95),over10=(v>10).sum()))
    save(pd.DataFrame(times),'timing')
    detail=[]
    for typ,df in [('agent',a),('control',c)]:
        val=pd.read_csv(src/('agents_validation.csv' if typ=='agent' else 'control_validation.csv'),keep_default_na=False)
        idx={(x.task,x.agent,x.patch_sha256):set(json.loads(x.before)) for x in val.itertuples()}
        assert all(x.after=='{}' for x in val.itertuples())
        for j,r in enumerate(df.itertuples()):
            old=idx[r.task,r.agent,r.patch_sha256]
            before=json.loads(r.before)
            after=json.loads(r.after) if r.after!='not_run' else None
            pending=old&before.keys()
            missed=None if after is None else len(pending&after.keys())
            if after is not None:
                assert set(after)-set(before)==set(filter(None,r.new_ids.split('|')))
                assert set(before)-set(after)==set(filter(None,r.fixed_ids.split('|')))
            detail.append(dict(source=typ,row_index=j,task=r.task,split=r.split,agent=r.agent,
                original=len(old),pending=len(pending),outstanding=missed,
                all_pending_removed=None if after is None or not pending else int(not missed),
                same_ids=None if after is None else int(set(before)==set(after)),
                same_messages=None if after is None else int(before==after),label=r.label,k=r.k))
    save(pd.DataFrame(detail),'targets')
    wait=pd.read_csv(ROOT/'data/events/out/waiting.csv')
    save(wait[wait.status=='dispatch'].groupby(['mode','budget','outcome']).size().reset_index(name='signals'),'signals')
    print('Reports built for',len(groups),'workloads.',len(rows),'paired contrasts.')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--src',type=Path,default=ROOT/'results');p.add_argument('--out',type=Path,default=ROOT/'analysis')
    args=p.parse_args();analyze(args.src,args.out)
