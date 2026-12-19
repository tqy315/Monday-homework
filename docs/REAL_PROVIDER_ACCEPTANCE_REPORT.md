# CITY QUEST 真实 Provider 配置验收报告

验收日期：2026-12-16（Asia/Shanghai）

本次只进行配置检查、服务启动和少量真实 Provider 请求。没有修改业务代码、数据库结构、依赖或配置文件。本报告不包含任何 Key、密钥或完整环境变量值。

## 配置文件与密钥保护

| 文件 | 存在 | 必需变量状态 |
| --- | --- | --- |
| 根目录 `.env` | 是 | 下列 7 个变量均已配置且非空 |
| `frontend/.env` | 是 | 下列 2 个变量均已配置且非空 |

根目录变量：

| 变量名 | 状态 |
| --- | --- |
| `CITYQUEST_PLACES_PROVIDER` | 已配置 |
| `CITYQUEST_ROUTING_PROVIDER` | 已配置 |
| `CITYQUEST_AMAP_WEB_SERVICE_KEY` | 已配置 |
| `CITYQUEST_LLM_PROVIDER` | 已配置 |
| `CITYQUEST_OPENAI_API_KEY` | 已配置 |
| `CITYQUEST_OPENAI_MODEL` | 已配置 |
| `CITYQUEST_OPENAI_BASE_URL` | 已配置 |

前端变量：

| 变量名 | 状态 |
| --- | --- |
| `VITE_AMAP_JS_KEY` | 已配置 |
| `VITE_AMAP_SECURITY_CODE` | 已配置 |

后端 `Settings` 使用 `CITYQUEST_` 前缀，并从项目根目录 `.env` 加载上述 Provider 配置。前端 `AmapView` 直接读取 `VITE_AMAP_JS_KEY`，并在插入 SDK 脚本之前将 `VITE_AMAP_SECURITY_CODE` 设置为 `window._AMapSecurityConfig.securityJsCode`。

项目根目录 `.gitignore` 包含 `.env` 规则。该无路径分隔符的规则匹配任意目录下名为 `.env` 的文件，因此覆盖根目录 `.env` 和 `frontend/.env`。当前工作目录不是 Git working tree，`git check-ignore` 和已跟踪文件状态无法由 Git 实际确认。配置规则本身符合忽略要求，但该目录目前没有可用的 Git 元数据用于核验提交状态。

## 启动与 HTTP 健康检查

按项目 README 中的命令启动并重启服务，以使更新后的环境变量进入进程：

```powershell
uv run uvicorn city_quest.main:app --host 127.0.0.1 --port 8000
```

```powershell
cd frontend
npm run dev
```

后端服务监听 `127.0.0.1:8000`，前端服务监听 `127.0.0.1:5173`。两个根页面均返回 HTTP 200。`GET /health/ready` 返回 HTTP 200，数据库状态为 `ready`。

## 真实服务验收

| 项目 | 结果 | 实际验证 |
| --- | --- | --- |
| 高德 Web Service POI 搜索 | 通过 | `POST /api/v1/places/search` 查询长沙岳麓山，HTTP 200，Provider 为 `amap_web_service`，返回 2 条结果，`is_mock=false`，结果有坐标。另对橘子洲执行了 1 次搜索以获取真实路线端点，HTTP 200、返回 1 条、`is_mock=false`。 |
| 高德步行路线 | 通过 | 使用数据库中两处高德 Provider 返回的真实地点坐标，直接调用配置的 AMap Routing Provider 一次。返回 `route_status=available`、`is_mock=false`、距离和耗时存在、路线几何 73 点，坐标系为 GCJ-02。 |
| OpenAI 中转站结构化调用 | 通过 | 使用项目 `OpenAIProvider` 对配置的兼容 API 发起 1 次最小结构化请求。返回 HTTP 调用成功，Provider 为 `openai`，`is_mock=false`，一次尝试，输出符合 Pydantic Schema。输入 3,517 tokens，输出 13 tokens。 |
| 高德 JS API SDK 请求 | SDK 加载通过，地图界面失败 | Vite 进程在加载新的 `frontend/.env` 后重启。Edge 浏览器实际打开 `/explore`，检测到高德 SDK 请求资源且 `window.AMap` 存在。页面仍停留在“正在连接地图”，没有生成地图容器或图层。因此 JS API SDK 已被浏览器加载，但完整地图渲染未通过。 |

POI 查询使用 CITY QUEST 正常搜索端点，真实结果通过既有 Place Service 写入项目配置的 SQLite 数据库。没有创建或变更数据库结构。路线验收直接调用现有 Routing Provider，没有经由一个新建或猜测的 HTTP 路由。

真实 POI 和路线请求没有返回 Provider 错误，因此没有 HTTP 错误状态或错误类别需要记录。OpenAI 结构化请求成功。首个 OpenAI 验收脚本曾在调用成功后、事件循环关闭时触发连接池清理异常。随后在同一个异步事件循环重新验收成功，退出码为 0。报告采用第二次干净验收结果。

## 地图渲染验收与后续复验

首次 2026-12-16 Provider 验收发现 `AmapView` 在 `loading` 时没有挂载 `.map-canvas`，导致 `element.current` 为空并提前返回，页面卡在 loading。本缺陷在 Phase 1 修复。

Phase 1 修复后的浏览器复验结果：Edge headless 打开 `/explore`，`window.AMap` 存在、`.map-canvas` 已挂载、loading overlay 已消失，检测到 1 个 AMap layer 和 12 个 AMap/Autonavi tile 资源请求。地图 SDK 载入、地图实例与图层初始化通过。

## 验收汇总

- **通过**：`.env` 文件存在且所列变量非空；后端与前端启动；后端健康检查；高德真实 POI 搜索；高德真实步行路线；OpenAI 中转站真实结构化模型调用；浏览器端高德 JS SDK 请求与全局 API 加载。
- **通过（Phase 1 后续复验）**：高德地图容器、实例、图层和瓦片请求。
- **未能通过 Git 实际确认**：`.env` 和 `frontend/.env` 的忽略模式在 `.gitignore` 中存在并匹配这两个路径，但当前目录没有 Git working tree，无法核对 Git 的实际忽略结果或是否已被索引。
- **未验证**：地图上的 Provider 路线/地点交互行为本次复验没有单独逐项操作；此前真实 POI 和步行路线 Provider 调用另见本报告前文。

没有使用 Mock 结果代替以上任何真实 Provider 调用。POI 搜索各调用一次，步行路线调用一次，OpenAI 结构化模型调用一次。
