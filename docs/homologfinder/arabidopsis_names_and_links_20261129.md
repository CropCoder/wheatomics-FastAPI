# HomologFinder 拟南芥基因名 + 双物种基因页链接更新（2026-11-29）

第二轮更新：用 [funPlantGenes](https://funplantgenes.henau.edu.cn/)（河南农业大学，
"a comprehensive repository of functionally characterized plant genes"）的已鉴定
基因目录刷新 HomologFinder 中**拟南芥**的基因名，并给水稻/拟南芥同源命中加上
指向该站基因页的外链。

第一轮（水稻名，FunRiceGenes 源）见
[rice_names_update_20261129.md](rice_names_update_20261129.md)。

- 目标端点：`GET /api/homologs/wheat-rice-arabidopsis`（页面 `/HomologFinder/`）
- 目录快照：`docs/homologfinder/data/funplantgenes_genes_20261129.tsv`
  （sha256 `0c09bf9b3826c9f28a7fd122481fc1d9712ed07a9e9f15a23b84c5e04fc0dffc`）
- 抓取脚本：`scripts/crawl_funplantgenes.py`
- 入库/改名脚本：`scripts/import_funplantgenes_names.py`（幂等，dry-run 默认）
- 新表：`Comparative_Genomics_db.FunPlantGenes_tbl`（15,181 个 ID → 基因页）

## 1. 结论速览（第一轮更新前 → 现在）

| 指标 | 最初 | 现在 | 变化 |
| --- | ---: | ---: | ---: |
| 有正式基因名的同源行（水稻） | 208,640（30.7%） | **226,903（33.4%）** | +18,263 |
| 有正式基因名的同源行（拟南芥） | 212,778（41.7%） | **239,925（47.0%）** | **+27,147** |
| 有正式基因名的同源行（合计） | 421,418（35.4%） | **466,828（39.3%）** | **+45,410** |
| 仍为占位符 `null` 的行（合计） | 767,877 | 722,467 | −45,410 |
| 不同基因名个数（水稻） | 8,764 | 9,640 | +876 |
| 不同基因名个数（拟南芥） | 9,342 | **11,051** | **+1,709** |
| 带 funPlantGenes 外链的同源行 | 0 | **209,482（17.6%）** | +209,482 |
| 带外链的靶位点 | 0 | **9,778**（水稻 4,197 + 拟南芥 5,581） | +9,778 |

> 本轮（拟南芥 + 水稻复查）实际写入 **84,265 行**：拟南芥 82,138 行 / 4,121 个位点，
> 水稻 2,127 行 / 97 个位点（水稻主要是补别名，named 总数不变）。

## 2. 数据源与规模

| 项 | 值 |
| --- | ---: |
| funPlantGenes 拟南芥基因页 | 6,384 |
| funPlantGenes 水稻基因页 | 4,549（其中 102 个只有基因符号、无位点号，无法按 ID 关联） |
| 可关联的水稻基因页 | 4,447 |
| 入库 ID 数（位点号 + RAP-DB 号） | 15,181（拟南芥 6,384 + 水稻 8,797） |
| 能对上的 HomologFinder 靶位点 | 9,778（拟南芥 5,581 / 21,687 = 25.7%；水稻 4,197 / 26,560 = 15.8%） |
| 目录里但表中没有同源命中的基因页 | 拟南芥 803、水稻 250（另有 102 页无位点号） |

拟南芥覆盖率低是预期内的：表里 21,687 个拟南芥靶点包含大量未鉴定基因，而
funPlantGenes 只收"已克隆/已鉴定功能"的 6,384 个。

## 3. 规则（与第一轮一致，可叠加、可重跑）

1. 靶基因按**位点号**匹配目录（拟南芥 `AT1G01010`，水稻 `LOC_Os01g09550`，
   以及同一页面的 RAP-DB 号），大小写不敏感。
2. 位点标准名 = 目录 `Gene Symbol` 列表（`|` 连接）。
3. 名称里原有、但不在目录列表中的旧符号**追加到末尾**，不丢信息。
4. 占位符 `null` 用目录名替换；不在目录中的位点保持原样。
5. **一个位点在整张表只有一个名称**。
6. 目录页 HTML 会把 `OsPAL2;3` 这类含分号的别名拆成 `OsPAL2` + `3`，把
   `&gamma;` 截断成 `&gamma`。抓取脚本按"有其它别名就丢弃碎片、只剩碎片则保留"
   处理，保证基因不丢名字和外链。

## 4. 逐类统计（本轮）

### 拟南芥

| 指标 | 更新前 | 更新后 |
| --- | ---: | ---: |
| 同源行 | 510,302 | 510,302 |
| 有基因名 | 212,778（41.7%） | **239,925（47.0%）** |
| 占位符 `null` | 297,524（58.3%） | 270,377（53.0%） |
| 不同名称 | 9,342 | **11,051** |
| 命中目录的位点 | — | 5,581（120,066 行位于这些位点） |
| 实际改写行 | — | **82,138**（4,121 个位点） |
| ├ 其中 `null` → 目录名 | — | 27,147 行 / 1,660 个位点 |
| └ 旧名补全别名 | — | 54,991 行 / 2,461 个位点 |
| 位点内多名冲突 | 0 | **0** |

示例（`前 → 后`）：

| 位点 | 前 | 后 |
| --- | --- | --- |
| AT4G29230 | `NAC075` | `anac075\|NAC075\|SND4` |
| AT4G28500 | `NAC073` | `ANAC073\|NAC073\|SND2` |
| AT5G11490 | `null` | `AP4B\|GFS4` |
| AT5G05410 | `DREB2A` | `DREB2\|DREB2A` |
| AT1G01490 | `null` | `AtHMP01` |

### 水稻（用 funPlantGenes 复查）

| 指标 | 更新前 | 更新后 |
| --- | ---: | ---: |
| 同源行 | 678,993 | 678,993 |
| 有基因名 | 226,903（33.4%） | 226,903（33.4%，不变） |
| 不同名称 | 9,640 | 9,640 |
| 命中目录的位点 | — | 4,197（89,416 行） |
| 实际改写行 | — | 2,127 行（97 个位点，均为补别名/大小写统一，无 `null` 填充） |

水稻名已由第一轮 FunRiceGenes 补齐，本轮 funPlantGenes 目录与之一致度极高，
只补了 97 个位点的缺失别名（例如 `OsPAL2;3|OsPAL05` → `OsPAL2|OsPAL2;3|OsPAL05`）。

## 5. 基因页链接

- 每个命中新增 `gene_url`（JSON 字段），指向
  `https://funplantgenes.henau.edu.cn/genes/<species>/<locus>/`；
- 前端 `Gene Name` 变成外链（新标签打开，`rel="noopener"`），导出的 TSV/CSV 新增
  `Gene Link` 列；
- 覆盖面：**209,482 / 1,189,295 行（17.6%）**，**9,778 个靶位点**，
  **87,287 / 199,668 个小麦查询基因（43.7%）** 至少有一个带外链的同源基因；
- 抽检 3 个外链均返回 HTTP 200；未收录的基因不渲染链接（不会给出 404 链接）。

## 6. 一致性检查

- 行数不变：总计 1,189,295、水稻 678,993、拟南芥 510,302。
- 名称丢失检查：原来有名、更新后变 `null` 的行 = **0**；旧符号未出现在新名中的行 = **0**。
- 拟南芥单位点多名冲突 = **0**；水稻仍有 3 个（第一轮已说明，属目录之外的历史数据）。
- 名称格式：无首尾空格，最长 63 字符，单个名称最多 8 个别名。
- 重复执行脚本输出 `rows to change: 0`（幂等，已实测）。

## 7. 代码与部署

| 文件 | 改动 |
| --- | --- |
| `scripts/crawl_funplantgenes.py` | 新增：抓取分类页 + 基因页，输出 `gene_id species symbols url` TSV，含符号清洗 |
| `scripts/import_funplantgenes_names.py` | 新增：建表/装载目录 + 按位点改写 `Name1`（默认 dry-run，`--apply`，`--backup`，自动 GRANT） |
| `app/api/routers/comparative.py` | 新增 `_funplantgenes_urls()`，命中结果带 `gene_url`（表缺失时自动降级为无链接） |
| `app/schemas/comparative.py` | `HomologHit.gene_url` |
| `app/static/HomologFinder/index.html` | 名称变外链（深绿、点线下划线）、导出加 `Gene Link` 列、信息卡补数据来源 |

部署：代码已 push 到 gitee 并 `git pull` 到 `/var/www/FastAPI_backend_Port8000`，
`sudo systemctl restart wheatomics-api` 后 `/api/docs` 200；前端多宽度渲染检查
（360–1920，真实点击查询并等待外链出现）**PASS**，无对比度告警。

## 8. 备份与回滚

| 备份表 | 内容 |
| --- | --- |
| `WheatRiceArabidopsis_tbl_bak_20261129` | 两轮更新前的原始表（1,189,295 行） |
| `WheatRiceArabidopsis_tbl_bak_20261129_pre_ath` | 水稻更新后、拟南芥更新前（1,189,295 行） |

```sql
-- 回滚本轮（拟南芥 + 水稻复查）
UPDATE Comparative_Genomics_db.WheatRiceArabidopsis_tbl t
JOIN Comparative_Genomics_db.WheatRiceArabidopsis_tbl_bak_20261129_pre_ath b ON b.ID = t.ID
SET t.Name1 = b.Name1
WHERE BINARY t.Name1 <> BINARY b.Name1;

-- 彻底回到最初状态：改用 _bak_20261129
```

`FunPlantGenes_tbl` 可随时用脚本重建；确认无误后两张备份表可 `DROP`（各约 164 MB）。

## 9. 复现 / 下次更新

```bash
# 1) 重新抓取目录（约 5 分钟，4.5k 个基因页）
python3 scripts/crawl_funplantgenes.py --out docs/homologfinder/data/funplantgenes_genes_YYYYMMDD.tsv

# 2) 在生产节点 dry-run / 入库（DDL 账号）
WHEATOMICS_DDL_USER=root python3 scripts/import_funplantgenes_names.py \
    --tsv docs/homologfinder/data/funplantgenes_genes_YYYYMMDD.tsv \
    --password-file ~/.wmx/db_ddl.env --dry-run
WHEATOMICS_DDL_USER=root python3 scripts/import_funplantgenes_names.py \
    --tsv docs/homologfinder/data/funplantgenes_genes_YYYYMMDD.tsv \
    --password-file ~/.wmx/db_ddl.env --apply --backup

# 3) 重启 API（仅 Python 改动时）
sudo systemctl restart wheatomics-api
```

## 10. 可直接写进论文的数字

- 数据来源：funPlantGenes（河南农业大学；6,384 个拟南芥 + 4,549 个水稻已鉴定基因页）
  与 FunRiceGenes（4,567 个已克隆水稻基因）。
- HomologFinder 现有 1,189,295 条小麦–水稻/拟南芥同源关系（水稻 678,993、拟南芥 510,302）。
- 更新后 **466,828 条（39.3%）** 带有已鉴定基因名，较更新前的 421,418 条（35.4%）
  增加 **45,410 条**；其中拟南芥由 41.7% 提升到 47.0%，水稻由 30.7% 提升到 33.4%。
- 不同基因名 20,691 个（水稻 9,640、拟南芥 11,051），更新前 18,106 个。
- **209,482 条（17.6%）** 同源关系带有指向 funPlantGenes 基因页的可点击链接，
  覆盖 9,778 个靶基因位点与 87,287 个小麦基因。
