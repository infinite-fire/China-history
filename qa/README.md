# 如何复测候选包

测试工程师在隔离环境使用 Node.js 22 和 Playwright，按版本锁定依赖。第三方测试工具安装在隔离环境或 `node_modules`，不改变已冻结的文件。测试副本只监听回环地址。站点实现前可先运行 `python3 qa-tools/test_evidence.py` 检查统计器。

1. 在仓库根启动独立测试副本。构建前需要已实现的入口、资源和版本数据。以下命令创建全新的测试包。

```bash
mkdir -p .harness-runtime
export HARNESS_ARTIFACT="$(mktemp -d)/site.zip"
python3 qa/site.py build
export HARNESS_DIGEST="$(shasum -a 256 "$HARNESS_ARTIFACT" | awk '{print $1}')"
python3 qa/preview.py
```

2. 在第二个终端设置相同的 HARNESS_ARTIFACT 和 HARNESS_DIGEST。准备 `tests/e2e/<AC>.mjs`。这是独立测试阶段的产物，开发之前没有页面可测。每个模块从 `run({page,context,browser,steps,url,dir,digest,releaseId})` 导出异步函数，实际执行操作、读取页面、对比预期，失败抛错。将每次断言的观测值记入 steps 数组，每项含 ok、observed。应用用 data-testid 为 release-id 的元素显示版本。运行探针时使用实际版本号。

```bash
node qa/browser_probe.mjs AC-001 <releaseId> http://127.0.0.1:4173
python3 qa/check.py AC-001
```

3. 探针生成的截图、trace 和记录保存在 `.harness-runtime/qa/<制品摘要>/`。独立验收者在同目录放置每项的 `AC-xxx.quality.json`。填写 ac、releaseId、digest、assertions（每条带 passed、observed）和 assets（每条为相对证据路径 path 和 sha256）。逐项附加字段与观测名以 check.py 的 evaluate 函数为准。内容项另附分朝核对表，授权附项目负责人签名、日期、差异记录和缺证拦截记录。审核身份由平台复核，单机文件无法认证身份。
4. AC-013 的 environment 包含 device、browser、network、dataset、timing。groups 逐项组合 first-load、period-switch、search 和 cold、warm，键形如 first-load/cold。每组 samplesMs 至少 30 个有效值，failures 保留失败次数。summary 提交各组 p50、p95、max、attempts、failures，按最近秩法复算。未设响应时限，缺样本或复算不一致仍不通过。
5. 每个场景使用新浏览器上下文，注入仅影响测试副本。测试旧缓存时在同一上下文预载旧版，再切换入口。失败后关闭浏览器和测试站，保留失败日志。再次构建后按摘要分目录归档，禁止复用其他制品的记录。控制器验收会重新生成确定性 ZIP 及摘要并执行全部检查。若摘要有变，重新取证。
