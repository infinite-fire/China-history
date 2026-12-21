"""Tests of the verifier, never substitutes for product evidence."""
import importlib.util
from pathlib import Path
import unittest

module = importlib.util.spec_from_file_location("qa_check",Path(__file__).resolve().parents[1]/'qa/check.py')
check = importlib.util.module_from_spec(module)
module.loader.exec_module(check)

class EvidenceTest(unittest.TestCase):
    def samples(self):
        return {key:{'samplesMs':list(range(1,30))+[9999],'failures':1}
                for key in ['first-load/cold','first-load/warm','period-switch/cold',
                            'period-switch/warm','search/cold','search/warm']}

    def test_slow_sample_included_without_sla(self):
        self.assertTrue(hasattr(check,'summarize'),'measurement mode missing')
        result=check.summarize(self.samples())
        self.assertEqual(result['first-load/cold'],{'p50':15,'p95':29,'max':9999,'failures':1,'attempts':31})

    def test_incomplete_or_invalid_samples_are_refused(self):
        self.assertTrue(hasattr(check,'summarize'))
        for bad in ([],[0]*29,[-2]*30,[float('nan')]*30,[False]*30):
            samples=self.samples()
            samples['search/cold']['samplesMs']=bad
            with self.assertRaises(check.CheckFailure):
                check.summarize(samples)
        with self.assertRaises(check.CheckFailure):
            check.summarize({})

if __name__=='__main__':
    unittest.main()
