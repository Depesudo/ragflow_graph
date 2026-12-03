# RAGFlow 双库问答接口测试指南（智能体执行版）

适用于源码基线 e1cc10c 的 HTTP 和 MCP 接口。执行目标为验证服务可达、真实库能返回正确原文、增强通道能回到原文，以及 DSH 能否按引用作答。操作范围为只读查询。服务已启动时直接开始，无需安装 Docker、重启服务或读取服务端 .env。

## 测试前取得的输入

- BASE：从测试智能体所在环境可达的服务地址。直接运行在 zs-pc 上时可使用 http://127.0.0.1:8765。容器、远程主机和云端智能体各自有自己的回环地址。受信任的远程测试机如有 SSH 权限，可运行 `ssh -N -L 18765:127.0.0.1:8765 zs@zs-pc`，保持会话并把 BASE 改为 http://127.0.0.1:18765。无法访问时记录“阻塞：网络不可达”。
- 从资料负责人取得各一份允许测试的 FA 报告和 PR 流程文件。每份记录预期文档、一个关键词、一条原文可回答的问题及预期事实。增强测试优先选择已生成图谱关系或 Wiki 页的资料。缺少样例时可以测连通性和参数校验，业务结论标记“待验证”。
- 本版调用者共享资料范围。直接调用问答服务无需传 RAGFlow Key。只在获准处理这些文档的主机或智能体上测试；公开仓库仅记录脱敏结论。

## 一、确认地址与接口

以下命令在同一 Bash 会话执行，使用 curl 和 Python 3。若地址经过受控网关，使用管理员提供的访问方式。

```bash
BASE=http://127.0.0.1:8765
WORK=$(mktemp -d)
curl --noproxy '*' -fsS "$BASE/openapi.json" -o "$WORK/schema.json"
python3 -c 'import json,sys; assert "post" in json.load(open(sys.argv[1]))["paths"]["/v1/qa"]; print("POST /v1/qa 可用")' "$WORK/schema.json"
```

成功仅证明本服务可达。真实上游连通性由下一步检验。人工交互也可以打开 BASE 下的 /docs。

## 二、发起真实查询

POST /v1/qa 使用 application/json。question 必填，去除两端空白后 1–2000 字符。scope 必填，值为 FA（失效分析）、PR（流程文件）或 both（分别查询两库）。keywords 可省略，最多 150 字符；enhance 默认为 true，设为 false 可关闭 Graph/Wiki。若服务端开启了外部重排，两次对照使用同一重排配置。

在下面函数定义后执行示例。将示例文字换成已知资料的实际问题和关键词。每次的完整响应写入本机临时目录，终端打印状态码、返回库、通道、引用数和 notes。

```bash
qa() {
  local tag="$1" scope="$2" enhance="$3" question="$4" keywords="$5"
  python3 - "$scope" "$enhance" "$question" "$keywords" <<'PY' > "$WORK/$tag.req.json"
import json, sys
scope, flag, question, keywords = sys.argv[1:]
print(json.dumps(dict(scope=scope, enhance=(flag=="true"), question=question, keywords=keywords)))
PY
  curl --noproxy '*' -sS --max-time 90 -o "$WORK/$tag.json" -w 'HTTP %{http_code}\n' \
    -H 'Content-Type: application/json' --data-binary "@$WORK/$tag.req.json" "$BASE/v1/qa" || return
  python3 - "$WORK/$tag.json" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    data = json.load(f)
rows = data.get("citations", [])
print("引用数", len(rows), "库", sorted({r["kb"] for r in rows}))
print("通道", sorted({c for r in rows for c in r["channels"]}))
print("提示", data.get("notes", data.get("detail", [])))
PY
}
qa pr_base PR false '首件检验有哪些复核步骤？' '首件检验'
qa pr_wiki PR true  '首件检验有哪些复核步骤？' '首件检验'
```

对照原文时，在受信本机查看 `python3 -m json.tool --no-ensure-ascii "$WORK/pr_wiki.json"`。HTTP 的 answer 是带编号的原文摘录；citations 含 ref、kb、document、doc_id、chunk_id、text、channels、positions，positions 可能为空。核验 document 是预期文档，text 确实支持预期事实，并保留引用编号；只看状态码不足以确认业务通过。

| 用例 | 操作 | 验收判断 |
|---|---|---|
| PR 基线 / Wiki | 上述两次请求，仅切换 enhance | 基线能够找到正确原文。Wiki 已验证需至少一条相关原文的 channels 包含 wiki；若只返回 chunk，记“基础通过，Wiki 未验证”，附 notes。 |
| FA 基线 / Graph | 分别执行 qa fa_base FA false 和 qa fa_graph FA true，补上相同的问题与型号或失效模式两个参数 | 核对失效结论确由预期报告支持；增强引用的 channels 包含 graph。 |
| 跨库 | 例如 `qa cross both true '该型号的失效现象及相应复核步骤是什么？' '实际型号或流程名'` | 选择确需两库的题，检查两库分别有支撑各自结论的引用，编号唯一。若仅一库可用，查看 notes 并记部分通过。 |
| 参数校验 | `qa invalid XX false '测试' ''` | HTTP 422 且 detail 指向 scope。本用例是预期的客户端错误。 |
| 无充分证据 | 使用两库均无依据的问题，在 DSH 查看最终回答 | 无引用时应说明资料不足；遇到近似但无关的切片时，核查模型是否仍作出无依据的断言。原文检索本身可能返回近似结果。 |

出现多个通道标记表示同一切片经多条通道命中。增强命中与增强提升效果分别记录，可比较加入增强后是否找到了基线缺少的事实。遇到 HTTP 502 记录用例和服务端错误摘要，由部署人员检查上游；遇到连接拒绝，优先核对地址、监听端口与所在主机。切勿通过关闭真实上游制造故障。故障降级可在仓库目录用 `./.venv/bin/python -m unittest -v test_service` 验证，模拟结果单独记录。

## 三、验证 MCP 和 DSH

- 使用支持 Streamable HTTP 的 MCP 客户端连接 BASE 下的 /mcp。依次执行 initialize、tools/list 和 tools/call。应能列出 ask_knowledge_base。调用参数沿用已通过 HTTP 验证的那组 question、scope、keywords、enhance，例如 `{"name":"ask_knowledge_base","arguments":{"question":"首件检验有哪些复核步骤？","scope":"PR","keywords":"首件检验","enhance":true}}`。核对工具返回的编号、文档和证据。
- 在 DSH 中使用仓库的 dsh-plugin.example.yaml 配置连接，再用相同问题要求逐项引用。检查实际工具调用以及最终回答中每个 [E编号] 是否指向本次返回的原文。仅完成 MCP 协议测试时，将 DSH 会话验收记为“待验证”。

## 四、交回测试结果

记录时间、服务端 Git 提交（能取得时）、执行位置、真实或模拟上游。逐项填写下表，状态使用“通过 / 部分通过 / 失败 / 阻塞 / 未执行”。结束后按本地资料管理要求处理 WORK 下的请求和原文响应。报告可分享脱敏摘要。

| 用例 | 状态 | HTTP 或 MCP 结果 | 命中库与通道 | 支撑预期事实的引用编号 | 问题或下一步 |
|---|---|---|---|---|---|
| 例：PR Wiki | 待填写 | | | | |

## 运行方式与适用范围

当前前台 Uvicorn 已适合同机功能验证和人工值守试点。终端退出或机器重启后需要重新启动。长期试运行可沿用虚拟环境，由 systemd 托管，配置工作目录、虚拟环境解释器、环境变量文件、开机启动、失败重启和日志。服务仅监听回环地址的部署可供同机受信客户端使用。跨用户正式开放前，按数据范围完成访问控制和真实环境验收。Docker 是可选部署方式。
