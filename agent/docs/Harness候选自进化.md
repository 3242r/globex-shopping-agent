# Harness 候选自进化

## 当前能力与业务策略学习的区别

新增独立 Harness Evolver，可读取归一化失败轨迹和选定组件源码，生成精确源码替换提案。提案进入独立的 baseline/candidate 快照，可信验证器在断网、只读、非特权 Docker 容器中执行同一套强制安全契约和新回归，生成对比报告。只有通过门禁的精确提案可人工审核，导出包含候选与回滚文件的交付包。

旧 `LearningWorker` 继续提炼业务策略，两条路径分开。新增模块不修改实际工程里的循环检测、超时、上下文默认值，不启用 `.env`，不注册危险工具，也不会启动定时任务。

这是一套由管理员显式运行的离线改进流程，不是已经证明会持续提升的无人值守系统。实际模型提出补丁、真实模型任务收益和生产发布均须另行验证。

## 步骤一：收集与分析

```powershell
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m scripts.evolve_harness collect --journal <AGUI日志数据库路径> --output eval/verification/evolution-新编号-analysis.json
```

collect 只读扫描最近200个终态运行，将事件中的超时、无进展、容量和参数问题映射为诊断类别。编号与来源使用哈希，不导出买家文本、原始参数、原始工具结果或身份。关键字分类只是故障线索，不是自动证明根因。也可用 analyze 读取严格格式的归一化 observations JSON；含额外用户原文字段会被拒绝。

本机合成示例不需要真实数据库。

```powershell
.\.venv\Scripts\python.exe -m scripts.evolve_harness analyze --observations eval/harness_evolution/example-observations.json --output eval/verification/evolution-demo-analysis.json
```

## 步骤二：Evolver 提出补丁

```powershell
.\.venv\Scripts\python.exe -m scripts.evolve_harness propose --analysis eval/verification/evolution-demo-analysis.json --component app/application/harness/loop_detector.py --output eval/verification/evolution-demo-candidate --allow-external-model
```

此命令会将归一化观察和指定组件源码发送到当前配置的模型服务，并可能产生API费用。管理员须有源码外发授权；不接受买家消息触发。没有 `--allow-external-model` 会直接拒绝。实际模型调用失败也保存独立用量账本，缺失用量保持未知。

独立的 harness_evolver Agent 无工具、最大迭代1次，输出 hypothesis、expected_effect、risks、evidence_cases、edits 和 regressions。before 必须在当前文件恰好出现一次。模型生成期间源码改变会拒绝过期提案。

初始源码修改白名单只有三个文件。

- `app/application/harness/loop_detector.py`
- `app/application/agents/context_policy.py`
- `app/infrastructure/resilience.py`

候选不能修改测试、评估器、权限、审批、业务工具或数据。禁止新增/变更导入、直接 eval/exec、动态导入和直接 open。AST规则仅是初筛，不是Python安全沙箱；真正执行必须进入隔离容器，管理员仍需审阅语义。

也支持 prepare 导入人工或其他审阅流程提供的候选 JSON，经过同一校验。示例是明确标注的合成构造器配置检查，并非模型产物或线上事故。

```powershell
.\.venv\Scripts\python.exe -m scripts.evolve_harness prepare --analysis eval/verification/evolution-demo-analysis.json --proposal eval/harness_evolution/example-proposal.json --output eval/verification/evolution-demo-candidate
```

该演示在隔离候选中给 LoopDetector 增加参数检查，拒绝0阈值、0窗口或小于阈值的窗口。工程本身没有应用该补丁。当前工厂的默认阈值仍为3，窗口仍为6。

## 步骤三：断网验证新旧版本

需要预构建可信、无凭据和真实数据的评测镜像，固定镜像摘要。提供的 Dockerfile 只为现有应用镜像增加固定版本 pytest 依赖，构建上下文只需 Dockerfile。

```powershell
docker build --build-arg BASE_IMAGE=<可信应用镜像的固定引用> -f docker/harness-eval.Dockerfile -t globex-harness-eval:local docker
$evolutionImage = docker image inspect globex-harness-eval:local --format '{{.Id}}'
.\.venv\Scripts\python.exe -m scripts.evolve_harness validate --candidate eval/verification/evolution-demo-candidate --image $evolutionImage
```

评测执行本身 `--pull=never`、`--network=none`、只读根文件系统、只读源码挂载、无特权用户、cap-drop、CPU/内存/进程数量限制，只允许临时目录和本次证据目录写入。不会挂载Docker socket、原始工程、`.env`、数据库或虚拟环境。宿主运行的控制器只执行固定 docker 参数，不执行模型提供的命令；超时按唯一容器名清理，不退回宿主直接跑候选。

候选快照包含版本化源码和冻结测试材料，不包含本机运行态数据。每次验证产生新目录，失败不可覆盖。源码快照、提案、回归描述和可信验证器均有指纹，审核前再次核验。

验证器复用 `suite.json` 的全部 contract_tests，并检查 JUnit 覆盖模块、失败/错误/跳过数量。新回归由有限的可信模板执行，模型只选择类型和参数，不能输出任意Python测试代码。当前支持停滞提示、合法进展、会话隔离、非法循环配置和上下文配置边界；不是任意程序性质的自动证明。

通过条件包括两边完整契约均通过、候选新回归全通过、至少一条失败变通过、没有已通过场景退化。固定回归通过只意味着可以进入人工审阅。确定性回归耗时不等于真实模型延迟；Token消耗和真实业务收益在未测时保持未知。

输出 `report.html`、`candidate.patch`、proposal/analysis/manifest，以及 validation 目录下新旧版本日志、JUnit、回归结果和 comparison.json。

## 步骤四：人工审核与交付

先阅读 report.html 和完整差异，再使用 manifest 中的 proposal_hash。

```powershell
.\.venv\Scripts\python.exe -m scripts.evolve_harness approve --candidate eval/verification/evolution-demo-candidate --expected-hash <精确提案哈希> --reviewer <真实审核人> --note <审核理由>
.\.venv\Scripts\python.exe -m scripts.evolve_harness export --candidate eval/verification/evolution-demo-candidate --output <新的交付zip路径>
```

状态为 proposed → validated → approved_for_export → exported。失败与阻塞单独记录，未验证或被修改的候选不能审核/导出。审核只是交付包审核，所有版本仍标注 production_ready=false，不允许借此宣称通过生产收益验收。

交付包包含 candidate 文件、rollback 原文件、提案与补丁。实际合并、发布、监控由人工完成，不提供自动覆盖工程或部署接口。回滚也须核对当前源码版本后人工应用，防止覆盖并发修改。

真实模型 smoke/release 应在单独授权的外部链路评测环境中运行，并使用现有 Harness 跨版本 compare 流程核对同模型、同网关、同数据集与质量、安全、消耗和延迟门禁。此离线容器不会联网调用模型，完整外部评测不是它的默认权限。

## 验证记录

见 [2026-12-17改动记录](改动记录/2026-12-17/Harness候选自进化.md)。合成演示、模拟单测、真实Docker执行、真实模型效果必须分别阅读，不能混用结论。
