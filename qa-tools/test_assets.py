"""Verifier unit tests. Synthetic files are confined to temporary directories."""
import json
from pathlib import Path
import tempfile
import unittest
import zipfile
from test_evidence import check

class AssetsTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.file=self.root/'record.json'
        shot=self.root/'capture.png'
        shot.write_bytes(b'\x89PNG\r\n\x1a\n' + b'sample')
        trace=self.root/'capture.zip'
        with zipfile.ZipFile(trace,'w') as z:
            z.writestr('test.trace','{}')
        ledger=self.root/'audit.csv'
        ledger.write_text('place,source')
        self.record=dict(ac='AC-001',releaseId='r1',assets=[dict(path=ledger.name,sha256=check.sha256(ledger))],
                         kind='playwright-browser-evidence',runner={'name':'playwright'},url='http://127.0.0.1:4173',
                         steps=[dict(ok=True,observed='sample')],screenshot=dict(path=shot.name,sha256=check.sha256(shot)),
                         trace=dict(path=trace.name,sha256=check.sha256(trace)))

    def evaluate(self,fn):
        self.file.write_text(json.dumps(self.record))
        return fn(self.root,self.file,'r1','AC-001')

    def test_quality_ledger_accepts_regular_file_and_rejects_missing_or_modified(self):
        self.assertEqual(self.evaluate(check.quality_record),self.record)
        self.record['assets'][0]['sha256']='0'*64
        with self.assertRaises(check.CheckFailure):
            self.evaluate(check.quality_record)
        self.record['assets'][0]['path']='missing.csv'
        with self.assertRaises(check.CheckFailure):
            self.evaluate(check.quality_record)

    def test_browser_asset_types_and_digests(self):
        self.assertEqual(self.evaluate(check.browser_record),self.record)
        for key in ['screenshot','trace']:
            original=self.record[key].copy()
            self.record[key]['sha256']='0'*64
            with self.assertRaises(check.CheckFailure):
                self.evaluate(check.browser_record)
            self.record[key]=dict(path='audit.csv',sha256=check.sha256(self.root/'audit.csv'))
            with self.assertRaises((check.CheckFailure,zipfile.BadZipFile)):
                self.evaluate(check.browser_record)
            self.record[key]=original

if __name__=='__main__':
    unittest.main()
