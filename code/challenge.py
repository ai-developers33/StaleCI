"""Additional, post-generation input checks at the old revision. No gate tuning or filtering."""
import ast,hashlib,json,random,sys,subprocess,tempfile,csv,argparse
from pathlib import Path
from cases import ROOT,bank
from gate import save,ENV

def inputs(key,r):
    for i in range(1,21):
        a,b,c=[r.randrange(1,20) for _ in range(3)]
        if key in ('lf_fee_neg','lf_tax_sign'):yield [i*7.31-23,.015*i]
        elif key=='lf_val_bound':yield [i,i+(i%3-1)]
        elif key=='lf_recon_sub':yield [i*12.79,.01*a,.01*c]
        elif key=='lf_audit_ok':yield [[{'cents':i*3,'ok':i%2==0},{'cents':-b,'ok':True},{'cents':a}]]
        elif key=='lf_exp_fmt':yield ['X'+str(i),i*111]
        elif key=='rm_auth_slice':yield [{'Accept':'html',(' Authorization ' if i%2 else 'authorization'):('Bearer ' if i%3 else 'Basic ')+str(i)}]
        elif key in ('rm_rl_bound','rm_brk_thresh'):yield [i,i+(i%3-1)]
        elif key=='rm_rtr_404':yield ['/p/'+str(i),{'/p/' if i%2 else '/v/':'v'+str(i)}]
        elif key=='rm_ret_503':yield [[503,504,400,502,200][i%5],i,i+(i%3-1)]
        elif key=='rm_met_zero':yield [i if i%4 else 0,i+b if i%4 else -i]
        elif key=='sc_quota_eq':yield [i,a,i+a+(i%3-1)]
        elif key=='sc_dag_sub':yield [{'start':[],'t'+str(i):['start'],'end':['start','t'+str(i)]},set(['start','t'+str(i)][:i%3])]
        elif key=='sc_prio_div':yield [i,60*a+i%3-1]
        elif key in ('sc_lease_eq','sc_requeue_ttl'):yield [100+i+a+(i%3-1),100+i,a]
        elif key=='sc_disp_sort':yield [[dict(prio=x,wait=20*j,cpu=j+1,id=str(i)+'-'+str(j)) for j,x in enumerate([a,b,c])],0,1+i%6]
        elif key=='qv_cache_def':yield [{'q:'+str(i):a},'q',str(i if i%2 else i+1),-1]
        elif key=='qv_evict_cnt':yield [list(range(i)),a]
        elif key in ('qv_filt_eq','qv_agg_filt'):yield [[{'x':a},{'x':i},{}],'x',i]
        elif key=='qv_plan_eq':yield [990+i,[.10,.15,.20][i%3]]
        elif key=='qv_codec_sep':yield ['ns'+str(i),'k'+str(c)]
        elif key=='qb_bucketsort':yield [[r.randrange(7) for _ in range(i)],7]
        elif key=='qb_get_factors':yield [121+i*13]
        elif key=='qb_max_sublist_sum':yield [[r.randint(-20,20) for _ in range(i+2)]]
        elif key=='qb_pascal':yield [10+i]
        elif key=='qb_powerset':yield [r.sample(range(12,50),i%5+1)]
        elif key=='qb_quicksort':yield [[r.randint(-8,8) for _ in range(i+2)]]
        elif key=='qb_rpn_eval':yield [[float(20+i),float(b),'+-*/'[i%4],float(c),'+-*/'[i//4%4]]]
        elif key=='qb_shunting_yard':yield [[20+i,'+-*/'[i%4],b,'+-*/'[i//4%4],c]]
        elif key=='qb_sieve':yield [100+i*7]
        elif key=='qb_to_base':yield [1217+i*17,2+i%35]
        elif key=='qb_next_permutation':
            x=r.sample(range(15,50),5)
            if x==sorted(x,reverse=True):x.reverse()
            yield [x]
        elif key=='qb_is_valid_parenthesization':yield ['('*i+')'*(i+i%3-1)]
        else:raise KeyError(key)

def run(state,d,ex):
    with tempfile.TemporaryDirectory() as folder:
        root=Path(folder)
        save(root,state)
        save(root,{'check_extra.py':f'from {d["file"][:-3]} import {d["symbol"]} as op\nimport json\nprint(json.dumps([op(*x) for x in {ex!r}],sort_keys=True))\n'})
        result=subprocess.run([sys.executable,'-B','-S','check_extra.py'],cwd=root,
                              capture_output=True,env=ENV,text=True,check=True,timeout=10)
        return json.loads(result.stdout)

def check(out):
    data=json.loads((ROOT/'agents/candidates.json').read_text())
    out.mkdir(parents=True,exist_ok=True)
    with (out/'additional.csv').open('w',newline='') as dest:
        w=csv.writer(dest);w.writerow(['task','agent','input_index','arguments','expected','observed','equal','exact_file'])
        for k,t in enumerate(bank()):
            d=t['d'];key=d['id'];f=d['file']
            ex=list(inputs(key,random.Random(39000+k)))
            assert len(ex)==20 and len(set(map(repr,ex)))==20,key
            ref=run({**t['files'],f:t['correct']},d,ex)
            for ag in 'ABC':
                state={**t['files'],**data[ag][key]['sources']}
                obs=run(state,d,ex)
                for i,(x,y,z) in enumerate(zip(ex,ref,obs,strict=True)):
                    args=repr(x) if key!='sc_dag_sub' else repr([x[0],sorted(x[1])])
                    w.writerow([key,ag,i,args,json.dumps(y),json.dumps(z),int(y==z),int(t['correct']==state[f])])

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,default=ROOT/'out')
    check(p.parse_args().out)
