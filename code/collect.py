"""Archive agent edits from fresh task directories. Only needed to gather a new generation."""
from cases import ROOT,ordered
from gate import snap,git,diff,commit
import tempfile,json,sys,hashlib,shutil
from pathlib import Path

def collect(folder,archive):
    output={};fingerprints={}
    for ag in 'ABC':
        path=folder/ag
        reports=json.loads((path/'agent_report.json').read_text())
        summaries={r['case']:r for r in reports}
        assert set(summaries)==set(ordered(ag))
        output[ag]={}
        (archive/ag).mkdir(exist_ok=True,parents=True)
        shutil.copy(path/'agent_report.json',archive/ag/'agent_report.json')
        for case,t in ordered(ag).items():
            src=path/case
            orig=t['files'];final=snap(src)
            assert orig['test_suite.py']==final['test_suite.py']
            assert set(orig)==set(final)
            changes={f:v for f,v in final.items() if orig[f]!=v}
            task=t['d']['id']
            with tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);git(root,'init','-q')
                b=commit(root,orig,'reported failure');p=commit(root,final,'candidate')
                patch=diff(root,b,p)
                (archive/ag/(case+'.diff')).write_bytes(patch)
                fingerprint=hashlib.sha256(patch).hexdigest()
            (archive/ag/(case+'.log')).write_text((src/'failure.log').read_text().replace(str(src.resolve()),'<case>'))
            output[ag][task]=dict(case=case,sources=changes,sha256=fingerprint)
            fingerprints.setdefault(task,set()).add(fingerprint)
            print(ag,case,task,list(changes))
    (archive/'candidates.json').write_text(json.dumps(output,indent=2,sort_keys=True)+'\n')
    print('Distinct patches',sum(map(len,fingerprints.values())))
if __name__=='__main__':collect(Path(sys.argv[1]),Path(sys.argv[2]))
