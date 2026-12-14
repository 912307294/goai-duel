# 围棋 · 双 AI 对弈

两个 AI 各执一边自动对弈，实时展示每一步的思考过程：候选着法、访问次数、胜率、目差、预想的后续变化。

**零第三方 Python 依赖**，只用标准库；前端原生 Canvas，零构建。引擎（KataGo / GNU Go）按需接入。

## 前置：准备引擎

`engines/` 不进版本库（权重组 5 GB）。三种玩法按需选：

| 想要 | 需要准备 | 命令 |
|---|---|---|
| 强 AI 对弈（推荐） | KataGo + 权重 | `python server.py` |
| 纯算法兜底 | 什么都不用装 | `python server.py --mcts` |
| 传统引擎对照 | GNU Go WASM | 见下方「GNU Go 是怎么接进来的」 |

KataGo 准备步骤：

1. 取 KataGo v1.16.4 的 CUDA 预编译包（conda-forge `katago-1.16.4-cuda_129`），解压到 `engines/katago/`
2. 权重 `kata1-b18c384nbt.bin.gz` 放进 `engines/katago/`，analysis 配置参考仓库内的 `katago_engine.py` 头部注释
3. 确认 cublas / cudnn / cudart 的 DLL 与可执行文件同目录 —— **不需要安装 CUDA Toolkit**

## 运行

双击 `run.bat`，或命令行：

```
python server.py              # 默认用 KataGo（CUDA），双 AI 对弈
python server.py --mcts       # 切回自研 MCTS（不依赖 GPU）
python server.py --vs-me      # 9 路人机对局：黑方等我落子，白方 KataGo
python server.py 8800         # 换端口
```

浏览器自动打开 `http://127.0.0.1:8770/`。**零第三方 Python 依赖**，只用标准库。

首次启动会加载 KataGo 模型，约 5 秒。

## 换模型（随时可换）

右上角「设置」→ 对局双方，黑白各自独立挑，改完点「应用并重开」。三个快捷组合在面板顶部。

| 分组 | 模型 | 说明 |
|---|---|---|
| KataGo（神经网络） | b28c512 (400v) | 最大的网络，259MB，同 visits 下比 b18 更准，显存吃得更多 |
| | b18c384 (1200v / 400v / 100v / 20v) | 主力网络，改 visits 就是改强度 |
| 其他开源引擎 | **GNU Go 3.8** | 1989 年起的经典引擎，模式匹配 + 局部死活搜索，WASM 版，不用 GPU |
| 自研 / 手动 | 林晚 bot / 自研 MCTS / 我手动落子 | 我写的启发式、纯 Python MCTS、以及人工落子 |

换模型不用重启服务；对局中换会直接重开一局。换到 b28 首次要等十几秒加载权重。

### GNU Go 是怎么接进来的

GNU Go 只有 release 二进制在 GitHub 上，这台机器下不到，于是走 npm 镜像上的
`gnugo.js`（GNU Go 3.8 用 Emscripten 编成的 WASM）。它没有 GTP，导出的是 C 风格全局函数，
所以加了一层 `engines/gnugo/server.js` 边车进程：

- 注入 `Module` 以等待 `onRuntimeInitialized`（直接 require 会在 WASM 就绪前调用而崩）
- 坐标映射：`getBoard/moveTo` 的索引是（列，行-1），GTP 坐标要转
- 局面靠重放维持（gnugo 没有 undo），新请求是已缓存历史的延长才增量落子
- 它不输出候选/PV/胜率，胜率和地盘统一交给 KataGo 事后评估（60 visits），保证曲线是真数据

已知限制：GNU Go 的 ASCII 接口没有「停一手」，历史里一旦出现 pass 就无法重放，
这时它会停手，对局按双 pass 结束。

## 人机模式（--vs-me）

9 路棋盘，黑方由外部通过接口落子，白方 KataGo 400 visits。网页上会显示「轮到林晚落子」，等外部提交。

```bash
# 落子（坐标 + 这一手的想法，想法会显示在思考记录里）
curl -X POST http://127.0.0.1:8770/api/human_move \
  -H "Content-Type: application/json" \
  -d '{"coord":"E5","thought":"9 路天元是制高点，先占中央"}'

# 重建局面（把别处下的棋搬进网页）
curl -X POST http://127.0.0.1:8770/api/load_moves \
  -H "Content-Type: application/json" \
  -d '{"moves":[["B","E5"],["W","D4"]],"size":9}'

# 认输
curl -X POST http://127.0.0.1:8770/api/control \
  -H "Content-Type: application/json" \
  -d '{"action":"resign","color":1}'
```

每一手落完后会用 KataGo 评估局面，所以胜率曲线和地盘数据仍然是真实的（不是我编的）。

## 引擎

### KataGo（默认）

| 项 | 值 |
|---|---|
| 版本 | KataGo v1.16.4，**CUDA 后端** |
| 权重 | kata1-b18c384nbt（94MB） |
| 实测速度 | **700-770 visits/秒**（RTX 4060 Laptop） |
| 黑方 | 1200 visits，约 1.7s/步 |
| 白方 | 400 visits，约 0.5s/步 |
| 棋力 | 黑方约业余 6 段以上，白方约业余 4-5 段 |

两边算力故意拉开 3 倍，棋局才有故事——不然两个同水平 AI 会一路平推到收官，胜率曲线是条直线。

来源：conda-forge 的预编译包（`katago-1.16.4-cuda_129`），CUDA 运行库（cublas/cudnn/cudart）一起解压在 `pkg/Library/bin/`。**不需要装 CUDA Toolkit**，全部 DLL 都在目录里。

### 自研 MCTS（`--mcts`）

纯 Python 无神经网络，实测业余 25-30 级。保留它是因为**零依赖兜底**——GPU 出问题、换机器、想对比纯算法思考过程时用。

## 界面上能看到什么

| 区域 | 内容 |
|---|---|
| 棋盘 | 落子、最后一手标记、候选点提示（橘色圆点，越大访问越多） |
| 候选着法 | 每个候选的访问次数、占比、胜率条；点一下在棋盘上预览后续变化 |
| 思考记录 | 第一人称解说：局面判断、选择理由、自我怀疑、预想变化 |
| 胜率曲线 | 黑方胜率随手数变化 |
| 控制 | 开始 / 暂停 / 单步 / 重开 / **地盘** / **解说** / 节奏 / 棋盘尺寸 |

**地盘按钮**：显示 KataGo 判断的归属，黑地染深、白地染白，深浅表示确定程度。看的是「它认为哪块已经是它的了」。

**解说按钮**（默认关闭）：开启后每手用本地 qwen2.5:7b 生成第一人称独白，替换模板文案。关闭时显示由搜索数据拼的模板解说。开启后每手会多占 0.3~1 秒，模型第一次加载要 7 秒。

幽灵子（半透明带数字的棋子）是 AI 预想的后续，来自 KataGo 的真实主变化。

注意候选列表按**KataGo 的推荐顺序**排，不是按访问次数排——KataGo 综合胜率、目差、稳定性选最佳手，偶尔会出现「第二名访问更多」的情况，这是正常的。

## 解说（可选）

用本地 ollama 上的 `qwen2.5:7b`，不联网、不花钱。

```
# 前提：ollama 跑着，且有 qwen2.5:7b
ollama serve
```

启动加 `--llm` 可直接开启，或在界面上点「解说」按钮随时切换。

生成失败（ollama 没跑、超时）时静默回退模板解说，不会卡住对局。

## 目录

```
goai/
  rules.py          规则引擎：提子、自杀禁手、打劫、数目
  mcts.py           自研 MCTS：候选裁剪、启发式先验、影响力评估
  katago_engine.py  KataGo 接入：analysis 模式常驻进程，一个进程服务黑白
  engine.py         对局调度 + 解说生成
  server.py         标准库 HTTP + SSE 推送
  static/           前端（原生 Canvas，零构建）
  games/            历史对局记录（JSON），可在界面回看
  engines/          引擎目录，需本地准备，不入库（见「前置：准备引擎」）
  tests_rules.py    规则自检：python tests_rules.py
  bench.py          MCTS 测速
  strength.py       棋力评估：python strength.py 19 4 0.2
  train.py          自对弈训练脚本
```

## 性能调优记录

调这几个参数花了最久，记下来避免重复踩：

- `numAnalysisThreads = 1` —— 黑白轮流下，不需要并发分析线程
- `numSearchThreadsPerAnalysisThread = 16` —— GPU 靠多搜索线程填满 batch。这个值乘上分析线程数超过物理核数会**严重超订**（曾配成 16×16=256 线程，速度掉到 4 n/s）
- `nnMaxBatchSize = 32` —— 批量越大 GPU 利用率越高
- 请求里 `maxTime` 是无效字段，只能用 `maxVisits` 控制思考量
- **`moveInfos[0].visits` 是单个候选的访问数，总搜索量看 `rootInfo.visits`**。这一条坑得最惨，曾把 770 n/s 误判成 66 n/s

## 踩过的坑

**胜率曲线锯齿**：`reportAnalysisWinratesAs = BLACK` 会让 KataGo 一律返回黑方视角的胜率，
但前端按「落子方视角」又反转一次，白棋每手就翻错，曲线变成 0.37/0.63 上下跳。
改成 `SIDETOMOVE`，并且让后端直接算好 `black_winrate` 输出，前端不再推算。

## 下一步

1. **流式思考**：KataGo 的 analysis 支持 `isDuringSearch` 增量返回，可以让候选点边想边长，而不是一次性出现。
2. **解说记忆**：现在每手独立生成，模型不知道前面说过什么。带上最近两三句能避免重复。

## License

MIT
