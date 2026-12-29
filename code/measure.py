"""A separate Python process records the identity and the cause of every observed failure."""
import unittest, sys, json, os
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
suite=unittest.defaultTestLoader.discover('tests' if Path('tests').is_dir() else '.',pattern='test*.py')
class Audit(unittest.TestResult):
    def __init__(self):
        super().__init__();self.trials={};self.issues={}
    def addSuccess(self,test):
        super().addSuccess(test);self.trials[test.id()]='pass'
    def log(self,test,err):
        self.trials[test.id()]='fail'
        self.issues[test.id()]=(err[0].__name__+': '+str(err[1])).replace(str(Path.cwd()),'<case>')[:400]
    def addFailure(self,test,err):
        super().addFailure(test,err);self.log(test,err)
    def addError(self,test,err):
        super().addError(test,err);self.log(test,err)
r=Audit();suite.run(r)
assert r.testsRun and r.testsRun==len(r.trials)
print(json.dumps(dict(outcomes=r.trials,issues=r.issues),sort_keys=True))
