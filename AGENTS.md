# 中国历史地图项目

先读 `.harness/codebase-guide/overview.md`，再读本次运行提供的需求、当前阶段文件和对应的 `.harness/agents/` 角色契约。只有控制器可以推进阶段。禁止修改已经通过的产物或代替用户审批。

## 首版地图

- 用户确认的范围在 `specs/history-v1/requirements.md`。限商朝、西周。性能先交实测结果，无硬时限。只把这些约定用于对应的首版需求，其他任务独立澄清。
- LoopForge 交付物位于运行根的 `harness/`。仓库内 `specs/history-v1/` 是核对依据。相同需求的责任角色可按本轮输入复用或修订本阶段的内容。新需求与此前记录冲突时交回需求方。不得复制以前的审批、就绪结论或运行状态。
- `acceptance.json` 顶层包含 checks、spec、change_scope、required_steps。首版保留 AC-001 至 AC-013，按仓库内清单逐项核对路径、场景和命令。不要只写 items。
- 先走需求命令门禁和人工核对，再独立评审设计。就绪报告由该次评审生成。复用上次的交付计划前先重新核实输入。
- 首个 RED 用例位于 `tests/test_map_periods.py`，校验同一发布包同时覆盖两朝，断言说明为「同一发布版本须同时覆盖商朝和西周」。测试作者将其加入本次变更，再由 TDD 门禁冻结测试。交付物 `harness/daily/tdd.json` 的 test_files 与 args 均为该相对路径组成的单元素数组。具体步骤见项目指南。
- 只修改责任范围内的文件。产品代码不得更改 qa、qa-tools、harness.json 或控制器来放宽验收。不得把凭据、审批材料、内部证据放入公开站点目录。
