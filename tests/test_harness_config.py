"""Keep the acceptance guards wired to the project's actual test command."""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def test_required_unit_tests_cover_product_and_qa():
    config=json.loads((ROOT/'harness.json').read_text())
    command=config['preflight']['unit-tests']
    assert 'tests' in command and 'qa-tools' in command
    assert 'tests/test_map_periods.py' in config['inputs']
    for path in ('qa-tools/test_assets.py', 'qa-tools/test_evidence.py'):
        assert (ROOT/path).is_file()

def test_no_numeric_time_gate_and_no_optional_checks():
    contract=json.loads((ROOT/'qa/acceptance-contract.json').read_text())
    checks=json.loads((ROOT/'specs/history-v1/acceptance.json').read_text())['checks']
    assert contract['performance']['mode']=='measure-and-report'
    assert contract['performance']['threshold'] is None
    assert len(checks)==13 and all(c['required'] is True for c in checks)
