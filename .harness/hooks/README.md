# Hooks

| 事件 | 动作 | 入口 |
|---|---|---|
| 阶段推进前 | 核对角色、上游产物与当前阶段所需文件 | `harness.py advance` 内置 |
| 独立验收 | 先构建制品，再执行验收命令，写日志和摘要 | `harness.py advance --role test-engineer` 内置 |
| 发布前 | 重新核对当前输入、评审、制品和验收日志摘要 | `pre-release.sh PROJECT CHANGE_ID`，发布命令也会执行同一检查 |
| 发布后 | 验证部署和观察指标，失败时调用回滚适配器 | `harness.py release` 与 `advance --role release-manager` |

CI 可直接调用 `pre-release.sh`，只有退出码 0 才继续消费其输出中的制品摘要。单纯安装客户端生命周期 Hook 不会配置 CI 门禁。
