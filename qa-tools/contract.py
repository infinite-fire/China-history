"""Fail closed when a first-edition check is silently omitted or weakened."""
import argparse
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'specs/history-v1'

def read(path):
    return json.loads(path.read_text(encoding='utf-8'))

def require(test, reason):
    if not test:
        raise ValueError(reason)

def check(active):
    plan=read(BASE/'acceptance.json')
    config=read(ROOT/'harness.json')
    require(read(active)==plan, '验收清单已变化，请按需求变更重审并更新版本化规格')
    require(plan['required_steps']==['validate-plan','unit-tests'], '缺少必须的前置检查')
    expected={f'AC-{n:03d}' for n in range(1,14)}
    require(len(plan['checks'])==13 and {c['id'] for c in plan['checks']}==expected,'验收编号重复或缺失')
    require(set(config['acceptance'])==expected,'缺少已绑定的验收命令')
    require((ROOT/'qa/check.py').is_file(), '缺少验收脚本 qa/check.py')
    spec=(BASE/'spec-delta.md').read_text(encoding='utf-8')
    req=(BASE/'requirements.md').read_text(encoding='utf-8')
    classes=set()
    for c in plan['checks']:
        key=c['id']
        require(c['required'] is True and c['class'] in ('A','B','C','D'),f'{key} 不可跳过')
        classes.add(c['class'])
        for field in ('scenario','preconditions','trigger','expected','forbidden_side_effects','verification','evidence'):
            require(c[field].strip(),f'{key} 缺少 {field}')
        for token in (key,c['spec_id'],c['scenario_id'],c['expected']):
            require(token in spec and token in req,f'{key} 需求或 Spec 已偏离')
        require(config['acceptance'][key]==['python3','qa/check.py',key],f'{key} 命令错配')
    require(classes==set('ABCD'),'需要 A、B、C、D 四类检查')
    print('13 required checks bound to commands, requirements and spec')

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--plan',type=Path,default=ROOT/'changes/LF-RUN/acceptance.json')
    try:
        check(cli.parse_args().plan)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(f'BLOCKED — {exc}',file=sys.stderr)
        sys.exit(2)
