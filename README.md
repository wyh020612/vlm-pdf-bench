# vlm-pdf-bench

> 4 大旗舰 VLM × 5 份真实 PDF = 20 组实测,**评分细则全部公开**。
> 视频:**[B 站链接 — 待发布后回填]**

## 模型阵容(均为 2026-04 各家最新)

| 提供方 | 模型 | 发布 | 价(USD/M tokens, in/out) |
|---|---|---|---|
| OpenAI | `gpt-5.5` | 2026-04-23 | 1.25 / 10.0 |
| Google | `gemini-3.1-pro-preview` | 2026-04 | 1.25 / 10.0 |
| ByteDance | `doubao-seed-2-0-pro-260215` | 2026-02-15 | 0.47 / 2.37 |
| Alibaba | `qwen3-vl-plus-2025-12-19` | 2025-12-19 | 0.5 / 2.0 |

全部走 OpenAI 兼容 chat.completions API,prompt 完全一致。

## 测试集 (5 份真实 PDF · 各取 2 页)

| # | 类型 | 来源 |
|---|------|------|
| ① 公式密集 | Carroll · Lecture Notes on General Relativity (1997) | arXiv `gr-qc/9712019` |
| ② 手写扫描 | Newton's Chemical Notebook (~1660-1727) | Internet Archive |
| ③ 金融报表 | BIS Quarterly Review 2024-12(表格 + 折线) | bis.org |
| ④ 图表研报 | McKinsey Global Institute · 2025 in Charts | mckinsey.com |
| ⑤ 中文年报 | 中国平安 2022 年报摘要 | finance.qq.com |

URL + sha256 全在 [`assets/test_pdfs/manifest.json`](assets/test_pdfs/manifest.json)。

## 实测结果(满分 25)

| 模型 | 总分 | 总成本 ¥ | 备注 |
|---|---|---|---|
| **gemini-3.1-pro-preview** | **15.4** | 0.239 | 唯一识别金融表格 |
| qwen3-vl-plus-2025-12-19 | 15.1 | **0.109** | 价格最低 · 性价比之王 |
| doubao-seed-2-0-pro-260215 | 15.0 | 0.182 | 国内中等价位 |
| gpt-5.5 | 14.7 | 0.559 | 最贵但中文领先 0.2 分 |

**核心发现**:质量整体趋同(差 0.7 分),价格 5 倍差。

## 评分维度(0-5 分)

| 维度 | 方法 |
|---|---|
| 文字准确 | `SequenceMatcher.ratio()` 与 `pdftotext -layout` 基线 |
| 公式还原 | LaTeX `$...$` / `$$...$$` 标记数 — 仅适用 math_formula |
| 表格还原 | markdown pipe-table 单元格数 — 仅适用 bis / ping_an |
| 图表理解 | 斜体 caption + Chart/Figure 标签数 — 仅适用 bis / mckinsey |
| 速度/成本 | latency + RMB cost 联合归一 |

完整规则在 [`bench/score_and_sync.py`](bench/score_and_sync.py)。
**注**:本期分数总分采用"维度平均后 × 5"方式,跳过 n/a 维度(score = -1),
所以 4 模型在不同样本上的"被打分维度集合"不同,总分仍可比。

## 已知 caveat

1. **PDF 各取 2 页**(成本控制) — 完整版本可改 `manifest.json` 自己跑
2. **VLM 公式输出多用 Unicode 而非 LaTeX** — 当前 formula_recovery 都是 0,真实质量比这分高
3. **Chart caption 多用 plain text 而非 italic** — chart_understanding 也低估了
4. **Newton 手稿全员翻车** — 真扫描手写仍是 VLM 的硬骨头
5. **Gemini 3.1 Pro 费率为预估**(尚未公开正式价目表),按 GPT-5.5 同档位算

## 复现

```bash
# 0. Python 3.12 + uv
uv venv .venv && source .venv/bin/activate
uv pip install openai

# 1. 准备 .env(本仓库不带 key)
cat > .env <<EOF
OPENAI_API_KEY=sk-...
GOOGLE_API_KEY=AIza...
ARK_API_KEY=...
DASHSCOPE_API_KEY=sk-...
EOF

# 2. 拿 PDF
mkdir -p assets/test_pdfs && cd assets/test_pdfs
# 按 manifest.json 下载 5 份,确保 sha256 对得上(2 页版)

# 3. 跑 bench(20 调用,~10 min,~¥3-8)
python bench/run_bench.py

# 4. 打分 + 出表
python bench/score_and_sync.py
cat bench/scores.json | jq '.totals,.cost_per_model'
```

## 提名 / 反馈

- 想看下一个模型? 开 [issue](https://github.com/wyh020612/vlm-pdf-bench/issues),贴上 API 端点 + 一句你为什么觉得它值得测。
- 觉得评分规则不公平? 改 `bench/score_and_sync.py` 提 PR,聊聊更合适的算法。

## 相关

姊妹仓库 [pdf-to-md-bench](https://github.com/wyh020612/pdf-to-md-bench) — 上一期 6 个开源解析器横评。

## License

代码 MIT。测试 PDF 各自来源版权归原作者(我们只放下载链接 + sha256,不重发文件)。
