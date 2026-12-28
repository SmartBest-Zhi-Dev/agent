# 知识库对话管理端

第一版面向内部管理员。管理员配置模型、导入资料、查看索引状态，再从管理端发起对话，验证回答及引用。默认业务场景沿用 [意图识别示例](../intent.py) 的数字包容助手，覆盖无障碍中心、无障碍服务和 WCAG 2.2 条款。业务范围作为助手配置，后续可更换。

## 管理端功能

| 页面 | 首版功能 |
| --- | --- |
| 知识库 | 创建和编辑知识库，配置名称、描述和访问状态，查看文档总数和索引状态 |
| 知识库详情 | 上传 TXT、Markdown 和有文本层的 PDF，查看解析结果和切片，重试失败任务，重建索引，删除文档 |
| 模型管理 | 配置 OpenAI 兼容接口的 Base URL、模型名和凭据，支持 Ollama。测试对话、结构化输出和向量生成能力，分别为意图识别和回答选择默认模型，为知识库选择 Embedding 模型 |
| 助手设置 | 配置业务范围、回答提示词和可选知识库。支持关联多个知识库并查看引用 |
| 对话调试 | 新建会话、查看历史、流式回答、查看引用和错误。调试区可查看本轮意图、检索命中和耗时 |
| 登录 | 一个内部管理员角色，管理 API 和对话 API 均要求登录 |

React + Ant Design 使用侧边菜单。对话页左侧为会话列表，中间为消息和输入框，右侧抽屉展示引用与调试信息。文档列表直接展示“待处理、处理中、可用、失败”及失败原因。扫描件提示需要先做 OCR。

## 服务结构

```mermaid
flowchart LR
    Web["React + Ant Design"] --> API["FastAPI"]
    API --> SQL["SQLAlchemy / MySQL"]
    API --> Graph["LangGraph 对话流程"]
    API --> Index["进程内索引任务"]
    Index --> SQL
    Index --> Files["本地上传目录"]
    Index --> LC["LangChain 模型与 Embedding"]
    Graph --> LC
    Graph --> Q["Qdrant 本地持久化"]
    Index --> Q
    LC --> Model["Ollama / OpenAI 兼容接口"]
```

- MySQL 保存配置、文档元数据、切片文本、任务和对话记录。SQLAlchemy 用于数据访问，Alembic 管理迁移。
- Qdrant 保存向量与定位字段。开发版使用 `QdrantClient(path=...)`，由单个 FastAPI 进程持有，索引线程和检索共用客户端。需要多个 API worker 或独立索引 worker 时，先切换到独立运行的 Qdrant 服务。
- LangChain 封装模型调用、结构化输出、文本切分和 Embedding。LangGraph 管理节点与路由。模型配置存凭据引用（首版使用环境变量名），API 响应和日志仅显示配置状态。
- 本地上传目录与 Qdrant 目录都使用持久化卷。MySQL 通过 Docker Compose 在本地运行。使用 Docker 运行后端时，Ollama 地址从后端容器的网络视角设置。

## 目录结构

```text
server/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI 入口，注册路由，管理客户端与索引任务生命周期
│   │   ├── config.py            # 环境变量与运行配置
│   │   ├── db.py                # SQLAlchemy 引擎、会话与 ORM 基类
│   │   ├── auth/                # 登录接口与鉴权依赖
│   │   ├── model_configs/       # 模型配置、能力测试、LangChain 模型构建
│   │   ├── assistant_settings/  # 提示词、默认模型与可用知识库
│   │   ├── knowledge/           # 知识库、文档、切片与索引任务
│   │   │   ├── indexing.py      # 文档解析、切分、向量化与重建
│   │   │   ├── worker.py        # 进程内任务轮询与重试
│   │   │   └── vector_store.py  # Qdrant 读写与检索
│   │   └── chat/                # 会话、消息、运行记录和 SSE 接口
│   │       └── graph/           # LangGraph 状态、节点与路由
│   ├── migrations/             # Alembic 迁移及版本记录
│   ├── alembic.ini
│   └── pyproject.toml
├── frontend/
│   ├── src/
│   │   ├── app/                 # React 路由、Ant Design 主题与管理端布局
│   │   ├── api/                 # 共用 HTTP 客户端、鉴权错误处理与 SSE 解析
│   │   └── features/
│   │       ├── auth/
│   │       ├── models/
│   │       ├── assistant-settings/
│   │       ├── knowledge/
│   │       └── chat/
│   └── package.json
├── data/                       # 本地运行数据，加入 .gitignore
│   ├── uploads/                 # 上传原文件
│   └── qdrant/                  # 本地 Qdrant 持久化目录
├── compose.yaml                 # 本地 MySQL，数据库文件存 Docker 卷
├── .env.example
├── .gitignore
└── README.md
```

- 后端按功能组织。每个含 API 的模块按需放 `router.py`、`schemas.py`、`service.py` 和 `models.py`，分别处理 HTTP、请求响应校验、业务逻辑和 ORM。Alembic 从各模块加载 ORM 元数据。
- 知识库模块提供检索入口。对话模块负责加载和保存会话、调用 LangGraph，并将图事件转换成 SSE。图节点通过传入的检索接口取证据，模型由 `model_configs` 构建。
- 前端各功能目录放自己的页面、组件和接口调用，共用请求与流式解析代码放在 `src/api/`。浏览器统一请求 `/api/v1`，本地开发由前端开发服务器代理到 FastAPI。

## 文档入库

1. FastAPI 校验文件类型和大小后保存原文件，以知识库内的文件哈希去重，并在 MySQL 中创建文档和待处理任务。
2. 进程内索引线程轮询任务，执行文本提取、分段、切片、批量向量化与写入。切片记录文档版本、标题或章节、页码（适用时）和顺序。稳定的向量 ID 由知识库、索引版本、文档版本和切片序号导出，任务重试时使用相同 ID。
3. 向量写入成功后，在 MySQL 提交切片及文档可用状态。检索按索引版本过滤，再用 MySQL 校验候选切片的文档及版本是否可用。失败或删除的文档即使有残留向量也不会进入回答。删除先更新 MySQL，再由任务清理向量和文件。
4. 每个知识库同一时间执行一个索引变更任务。任务记录尝试次数、运行租约和错误摘要，启动后回收租约过期的任务。上传、重建和删除排队执行。
5. 每个知识库的索引版本绑定 Embedding 配置、维度、距离度量和切片参数。更换 Embedding 配置时创建新 collection 并重建，完成后在 MySQL 切换活动索引。切换前继续用旧索引及其 Embedding 配置服务查询。

## 对话流程

1. 校验会话和选定知识库，保存用户消息并创建本轮运行记录。工作流状态包含当前问题、近期历史、知识库、模型配置和本轮标识。沿用 `intent.py` 中的意图枚举和分类规则，把脚本里的全局变量换成每轮输入。
2. `knowledge` 路由根据必要的上下文补全指代，向量化检索词，在当前知识库中检索。将通过版本校验的切片和来源标识交给回答模型。无有效命中时提示资料不足。服务端仅接受本轮证据中的引用标识，再解析出文档名、页码或章节。
3. `chat` 处理问候和助手介绍，`clarify` 提问补足信息，`out_of_scope` 说明服务范围。意图模型超时或结构化结果无效时，记录失败并提示重试。
4. 通过 SSE 推送 `token`、`citations`、`done` 和 `error` 事件。前端用 fetch 消费 POST 响应流。服务端完成保存后发送 `done`，重连时通过历史接口读取运行状态和已保存的结果。同一会话只允许一个进行中的运行，请求携带客户端生成的幂等键。连接中断时取消当前运行并记录中断状态，用户可对原问题重试。

## 核心数据

| 表 | 关键字段 |
| --- | --- |
| `model_configs` | 用途、接口地址、模型名、凭据引用、能力测试结果、启用状态 |
| `assistant_settings` | 业务范围、回答提示词、意图模型 ID、回答模型 ID |
| `knowledge_bases` | 名称、描述、启用状态、活动索引 ID |
| `knowledge_base_indexes` | 知识库 ID、Embedding 配置快照、collection 名、维度、切片参数、状态 |
| `documents` | 知识库 ID、文件名、哈希、存储路径、文档版本、状态和错误摘要 |
| `document_chunks` | 文档 ID、文档版本、索引 ID、切片序号、文本和来源定位 |
| `index_jobs` | 知识库 ID、目标文档或索引 ID、任务类型、状态、尝试次数、租约和错误摘要 |
| `conversations` | 管理员 ID、知识库 ID、标题、更新时间 |
| `messages` | 会话 ID、角色、内容、引用快照、创建时间 |
| `chat_runs` | 会话 ID、用户消息 ID、回答消息 ID、幂等键、意图、实际模型、索引版本、状态和耗时 |

引用快照只保存回答所需的来源定位和简短摘录，历史回答在索引重建后仍可展示来源。删除文档时同步清除历史引用中的摘录，并将该来源标为已删除。

## API 草案

| 方法与路径 | 用途 |
| --- | --- |
| `POST /api/v1/auth/login` | 管理员登录 |
| `GET/POST /api/v1/models`、`PATCH /api/v1/models/{id}` | 查询、创建和更新模型 |
| `POST /api/v1/models/{id}/test` | 测试配置和模型能力 |
| `GET/PATCH /api/v1/assistant-settings` | 读取与修改助手设置 |
| `GET/POST /api/v1/knowledge-bases`、`PATCH /api/v1/knowledge-bases/{id}` | 创建、查询和编辑知识库 |
| `GET/POST /api/v1/knowledge-bases/{id}/documents` | 查询或上传文档，上传返回任务 ID |
| `GET /api/v1/documents/{id}/chunks`、`DELETE /api/v1/documents/{id}` | 预览切片或删除文档 |
| `POST /api/v1/knowledge-bases/{id}/reindex` | 创建索引重建任务 |
| `GET /api/v1/jobs/{id}`、`POST /api/v1/jobs/{id}/retry` | 查询索引任务或重试 |
| `GET/POST /api/v1/conversations` | 查看列表或新建会话 |
| `DELETE /api/v1/conversations/{id}` | 删除单个会话及其消息、引用和运行记录，生成中返回 409 |
| `GET /api/v1/conversations/{id}/messages` | 读取历史与最近运行状态 |
| `POST /api/v1/conversations/{id}/runs` | 发起一轮 SSE 对话，或传入原用户消息 ID 重试 |

## 实施顺序与验收

1. 搭建 FastAPI、MySQL 迁移、登录和 React 管理端。配置本地 Ollama 对话模型及 Embedding 模型，在 UI 检查各自能力。
2. 实现文档上传、异步索引和切片预览。验证重复上传、失败后重试、文档删除，以及重建期间旧索引可用。
3. 接入 LangGraph 和流式对话。上传一份包含具体服务周期的资料，用“你好，无障碍测试一般要多久？”验证知识检索和引用，再用“那费用呢？”验证上下文。另行验证问候、歧义、越界和无资料命中。
4. 验证刷新可读历史、断流可重试、同一请求重复提交不会新增消息，以及不同知识库的文档不会混入当前检索。

首版完成以上流程后，再评估 OCR、混合检索与重排、批量导入和多角色权限。

## 运行当前版本

在 `server` 下配置本地环境并启动 MySQL。首次启动时等待数据库接受连接后再执行迁移。

```bash
cp .env.example .env
docker compose up -d mysql
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

`uv sync` 使用 `backend/.venv`。另开一个终端，在 `server/frontend` 下执行：

```bash
bun install
bun run dev
```

打开 http://127.0.0.1:5173，使用 `admin` 登录，密码读取 `ADMIN_PASSWORD`（本地示例为 `admin`）。后端启动时预置与 `intent.py` 一致的 Ollama 意图模型。可在模型管理里测试意图识别，按需新增回答模型和 Embedding 模型。创建知识库并上传资料后，在「助手设置」中选择模型和关联知识库。模型需要 API Key 时，先在后端进程环境设置凭据，再在页面填写该环境变量名。

服务端使用独立的七分类提示词。分类器只接收业务范围和当前问题。仓库原有的四分类脚本可独立运行。

```bash
cd server/backend
uv run python ../../intent.py
```

当前实现已覆盖登录、模型配置与测试、文档入库与重试、切片预览、流式对话、引用与历史。上面的设计稿还包含索引版本切换和助手设置等后续工作。默认使用 MySQL，本地集成验证使用 SQLite 和测试模型替身，以及实际的 Qdrant 本地持久化。

### 助手设置和对话

打开 `/#/assistant` 设置助手名称、头像、欢迎语、推荐问题、提示词、两类模型和知识库。配置保存在数据库中，所有管理端会话共用。模型留空时按 ID 顺序使用第一个对应模型，未配置对话模型时沿用意图模型。首次保存前只有一个知识库时自动使用该库，保存后按所选列表查询，清空列表表示不使用知识库。

在 `/#/chat` 点击推荐问题或按 Enter 发送，Shift + Enter 换行。原先绑定单库的会话保持原有范围。其他会话每轮读取当前设置。每轮先识别意图，仅 knowledge 分支查询 FAQ 和文档。跨库检索时优先选择最高分的合格 FAQ，否则合并文档结果，最多保留 8 条。不同向量模型的相似度分数未做跨模型校准。调试抽屉显示当前页面最近一轮的模型、意图、耗时及引用，刷新后不保留调试状态。

#### 数字包容助手的对话策略

- 分类节点只读取业务范围。问候使用欢迎语，身份介绍、感谢与告别、需求澄清、超出范围均使用固定回复。
- 独立问题直接使用原文。只有 context_dependent 走追问补全，使用最近 4 条消息消解指代，再单独分类一次。没有历史、补全不明确或再次依赖上下文时请求澄清。知识问题依次执行精确 FAQ、语义 FAQ 和文档检索，命中 FAQ 即结束。没有文档命中时返回资料不足文案。
- 生成节点使用独立问题和当前检索资料，不携带历史回答。生成规则包括业务范围、助手角色与回答风格、知识库回答规则。后端自动加入编号、文档名、章节和页码，引用面板按同一顺序显示。索引版本只用于追溯，不代表标准版本。请在文档标题或正文保留标准版本、条款编号和适用条件。
- 设置存储在原有 JSON 列中。读取旧配置时将自定义 prompt 映射到 persona_prompt，补齐缺失的默认值，保存后写入新格式。前后端应同步更新。
- 在 backend 中执行 `uv run python -m unittest discover -s tests` 验证工作流。设置 `RUN_INTENT_EVAL=1` 可同时用本地配置的 Ollama 意图模型运行七分类和多轮对话评估。
- 在「本次对话调试」查看节点顺序、耗时、使用的历史条数、补全问题及命中数量。模型提供用量时显示输入与输出 Token。面板只保留当前页面最近一轮，数据库记录最终意图。

### 知识库 FAQ

已有数据库先在 `backend` 中执行 `uv run alembic upgrade head`。在管理端选择知识库并打开 **FAQ** 标签，即可维护标准问题、相似问法和答案，启停条目并测试命中。启用或编辑已启用的条目会将每条问法分别向量化并写入独立的 FAQ collection，使用该知识库的 Embedding 模型。

对话进入知识问答分支后，先匹配当前问题；有历史时也会用补全后的问题匹配。FAQ 对标准问题及相似问法优先做精确匹配，语义匹配的最低余弦相似度为 0.85。命中直接返回标准答案及 FAQ 来源。未命中继续检索文档。停用和编辑即时影响后续检索，历史对话保留当时的回答和引用快照。

### 在线新建和编辑文档

在知识库的 **文档** 标签点击「新建文档」，输入名称和正文后保存。已有的 UTF-8 TXT 与 Markdown 文档支持在线编辑。PDF 和 DOCX 可通过上传管理。选中知识库后可通过「编辑知识库」修改名称和描述。

### 分块、重建与检索测试

升级已有安装时在 `server/backend` 执行 `uv run alembic upgrade head` 并重启服务。迁移保留已有切片，不会自动重建。前端生产构建也需要更新。

- 「知识库设置」管理默认策略、最大字符数、重叠长度、是否保留上级标题和文档检索参数。单份文档可以跟随知识库或覆盖默认值。
- 智能分块按同级标题判断。至少 3 个有正文的标题中有 70% 以上符合问题特征时，使用问答分块。其他文档按标题、段落或递归长度处理。手动模式还支持字面分隔符。PDF 按页解析，扫描件需要先提取文字。
- 新建、上传、编辑和重新分块时可先预览。预览只解析内容，不调用向量模型。问答切片参与文档检索，不会自动生成 FAQ。
- 「重新分块」按当前设置重新解析原件。「重新索引」只重新向量化已有切片。后台任务成功后一次性切换数据库中的有效切片 ID，失败时原切片仍可检索。因此编辑正文后，重建完成前可能仍召回旧内容。
- 「检索测试」可限定文档、已启用的 FAQ 或两者。测试参数不保存，返回的是候选匹配结果，不经过意图识别、历史改写和回答生成。实际对话仍优先匹配 FAQ。
- 在 `server/backend` 运行 `uv run python -m unittest discover -s tests` 可执行分块和索引回退测试。

### 同源部署和登录

生产环境先在 `server/frontend` 执行 `bun install` 和 `bun run build`，再启动或重启 FastAPI。访问后端地址（本地为 http://127.0.0.1:8000），FastAPI 会提供构建后的页面和 `/api/v1` 接口。页面和登录接口共用同一个域名，登录 Cookie 也保留在该域名下。

开发时，Vite 和 Vite Preview 都会把 `/api` 转发给 FastAPI。后端端口有变化时，可以用 `API_PROXY_TARGET=http://127.0.0.1:8001 bun run dev` 指定地址。如果用 Nginx 或其他静态服务器部署前端，需要把同域 `/api/` 原样反代到 FastAPI，保留 POST 方法以及完整路径。可以在浏览器网络面板检查 `POST /api/v1/auth/login` 是否到达后端。接口收到错误密码时返回 401，路由或代理配置错误可能返回 405。

### 知识库列表与删除

「知识库」页面直接显示所有知识库、描述以及各自的文档和 FAQ 数量。点击知识库名称或「打开」进入详情。文档是可供检索的资料，FAQ 是人工维护的标准问答。对话在选中的知识库内优先匹配 FAQ，未命中时检索文档。

知识库列表和详情都提供整库删除。确认后删除该库的文档、FAQ 和索引，历史对话及引用快照保留，会话解除与已删知识库的关联。正在执行对话或建立文档索引的知识库需等待任务结束再删除。只删除一项时，在「文档」或「FAQ」列表点击该行的「删除」。
