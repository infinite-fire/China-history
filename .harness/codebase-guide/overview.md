# 首版接入指南

项目基线为静态站点。用户已选定首版只做商朝和西周。需求方、测试作者、实现、独立验收、就绪评审和发布责任人按各自角色工作。项目负责人负责发布前的史料和素材核对。

## 目录

- 需求和设计在 `specs/history-v1/`。公开站点入口为 `index.html`，配套静态资源在 `assets/`，按发布版本分隔的数据在 `releases/<releaseId>/`。开发源文件可用 `src/` 和 `content/`。无旧数据库、无需迁移。
- 运行根下的 `harness/` 与仓库根目录不同。运行时状态在仓库 `.harness-runtime/`，控制器管理的阶段产物在 `changes/LF-RUN/`。上述路径均不能当成公开内容。
- 仓库内 `qa/` 和 `qa-tools/` 为独立检查代码。构建与验收由 `harness.json` 启动。控制器在需求阶段冻结验证输入。源文件和制品摘要应由受保护的 CI 再次校验。

## 命令

使用 Python 3.10 或更新版本、Git、pytest 7.4.3 或兼容版本。使用隔离环境。执行测试时禁用第三方自动加载以免无关插件干扰。项目不依赖自动加载的 pytest 插件。

```sh
python3 qa-tools/contract.py
env PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -m pytest -p no:cacheprovider -q tests/test_map_periods.py
python3 adapters/loopforge/run_gate.py requirements "$AGENTFLOW_WORKSPACE"
python3 adapters/loopforge/run_gate.py readiness "$AGENTFLOW_WORKSPACE"
python3 adapters/loopforge/run_gate.py development "$AGENTFLOW_WORKSPACE"
python3 adapters/loopforge/daily_tdd_gate.py red "$AGENTFLOW_WORKSPACE" --flow full
```

各条命令在对应阶段独立运行，不要按顺序无条件执行。RED 只允许声明的测试文件有改动。实现完成后分别运行 green 和 verify。验收阶段由控制器设置 HARNESS_ARTIFACT、HARNESS_DIGEST 和 HARNESS_ACCEPTANCE_ID。浏览器与证据准备步骤见 `specs/history-v1/design.md`。

## 环境和回退

当前限预发布，正式环境未授权。站点构建为 ZIP。受保护流水线在仓库外提供 HISTORY_STAGING_DRIVER，按 deploy、verify、observe、rollback 接收操作，按 HARNESS_RELEASE_ID 实现幂等并记录制品摘要、监测和告警。没有驱动程序则拒绝执行。真实托管、监控入口、紧急联系人、内容授权及回滚演练在发布就绪评审前由项目负责人和运维补齐，未完成不得上线。
