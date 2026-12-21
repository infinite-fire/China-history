# 工作流纪律

- standard 与 refactor 的核心阶段顺序为 `proposal → impact（仅 refactor）→ requirements → design → readiness（quick 跳过）→ implementation → acceptance → review → release → observe → archive`。
- full 从需求澄清开始，加上任务规划、集成、安全评审、业务验收和发布就绪。阶段的角色、产物与回退以 `workflows/delivery.json` 为准。
- `reject` 写入退回原因、责任角色和时间，并失效被退回阶段之后的证据。
- `rewind` 用于新事实影响既有决策，必须指定最早受影响的阶段。
- 执行失败、环境不可用或输入缺失写为 `BLOCKED`，不允许将其表述为通过。
- 阶段产物由责任角色写入，控制器检查文件存在、格式正确和门禁证据后推进。
- 每次 Agent 会话记录读取过的产物版本、命令和输出摘要到本阶段文档或交付记录。
