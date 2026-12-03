# RAGFlow 双库问答 · DSH 功能验证版

同机运行 DSH Host 和本服务时可直接使用随包配置。所有调用者共用服务端配置的两个知识库，适用于同一可见范围的试点资料。RAGFlow 密钥只填在后端。

## 快速运行

1. 解压后在本目录执行 `cp .env.example .env`。填写 RAGFLOW_URL（服务根地址，容器可访问）、RAGFLOW_API_KEY、FA_DATASET_ID 和 PR_DATASET_ID。
2. 执行 `docker compose up --build -d`。浏览器打开 http://127.0.0.1:8765/docs 可直接验证 HTTP 接口。Docker 默认仅向宿主机回环地址发布端口。
3. 将 dsh-plugin.example.yaml 中的插件条目加入当前 DSH 配置并重新加载。由 DSH Host 连接端点。若 DSH 在另一台主机或另一个容器，示例的回环地址指向 DSH 自身，需要按实际网络部署受限的反向代理并配置可达 URL；代理向后端转发时使用 localhost Host。
4. 在 DSH 对话中提问，例如“分别查失效分析报告和流程文件，列出某型号的失效现象及相应复核流程，逐条引用原文”。请用库中真实存在的型号替换示例。

## 输入和输出

工具 ask_knowledge_base 和 POST /v1/qa 共用同一条处理链。scope 由 DSH 按问题选择 FA、PR 或 both。keywords 可传实体、型号或流程标题；enhance 设为 false 可测原文基线。两个库分别取候选并排序。

```json
{"question":"首件检验有哪些复核步骤？","scope":"PR","keywords":"首件检验","enhance":true}
```

HTTP 返回原文摘录 answer、编号及来源 citations、降级或无结果说明 notes。DSH 使用这些摘录组织自然语言回答。引用字段有库、文档 ID、切片 ID、原文及召回通道；有定位数据时保留 positions。DSH 最终文案的引用准确性需在真实会话验收。

## 增强通道

FA 按关键词查 graph 子图，PR 按关键词查 Wiki 标题和详情；两者只使用能匹配到原文切片的结果。适配器依据方案中的 artifacts 契约编写。在没有来源文档 ID 的情况下，只认本次原文检索中能够匹配的切片。增强超时或结构不符时继续原文检索。可通过 RERANK_URL、RERANK_MODEL 及可选 RERANK_KEY 配置兼容 Cohere rerank 的端点，该端点会接收问题及候选原文。默认按候选顺序融合。

## 本地验证

Python 3.12 环境执行 `pip install -r requirements.txt` 后运行 `python -m unittest -v test_service`。测试启动临时模拟 RAGFlow 与真实 HTTP/MCP 服务并发送请求，无需真实密钥。测试期间会临时清除测试进程内的 HTTP_PROXY、HTTPS_PROXY、ALL_PROXY 及小写形式，确保本地 HTTP、MCP 和模拟上游均直连。容器构建、企业 DSH、真实 Graph/Wiki 数据、模型生成质量和重排服务均需在目标环境联调。

## 后续接权限的位置

在 HTTP/MCP 入口取得可信身份，将授权范围传入 Engine；在原文检索、产物回源、模型上下文及引用返回处执行文档授权。本版本没有按人区分权限。正式验收可用同一问题及两名权限不同的用户对照。

## 接口联调

另一位智能体可按[接口测试指南](docs/api-test-guide.md)执行真实检索、MCP 工具调用并回传脱敏结果。

## 开发与进度

- [开发方案](docs/development-plan.md)记录架构、范围和分阶段验收目标。
- [开发进度](docs/status.md)列出已完成、待验证和待开发事项，以及各自的验证依据。
- [变更记录](CHANGELOG.md)按批次记录历史变化。[开发约定](AGENTS.md)说明代码与文档如何同步提交。
