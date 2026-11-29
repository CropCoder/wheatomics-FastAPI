# HomologFinder 水稻基因名更新（2026-11-29）

用 [FunRiceGenes](https://funricegenes.github.io/) 的已克隆/已鉴定水稻基因名录
（`geneInfo.table.txt`，4,567 条，最后整理 2023-05-26）刷新
HomologFinder 后端表 `Comparative_Genomics_db.WheatRiceArabidopsis_tbl` 的水稻
`Name1` 列，并统计更新前后的变化。

- 目标端点：`GET /api/homologs/wheat-rice-arabidopsis`（页面 `/HomologFinder/`）
- 源文件快照：`docs/homologfinder/data/geneInfo.table.txt`
  （sha256 `42780812a525bb97dc6a7e5d231b3c1052326297bdc40dd5c80d79b72648b5b3`）
- 迁移脚本：`scripts/import_rice_geneinfo_names.py`（幂等，可重跑）
- 逐位点变更明细：`docs/homologfinder/rice_name_changes_20261129.tsv`
- 未覆盖的收录基因：`docs/homologfinder/curated_not_in_homolog_table_20261129.tsv`

## 1. 结论速览（更新前后）

| 指标 | 更新前 | 更新后 | 变化 |
| --- | ---: | ---: | ---: |
| 表总行数（水稻+拟南芥同源对） | 1,189,295 | 1,189,295 | 0 |
| 水稻同源行 | 678,993 | 678,993 | 0 |
| 其中有正式基因名 | 208,640（30.7%） | **226,903（33.4%）** | **+18,263（+8.8%）** |
| 其中仍是占位符 `null` | 470,353（69.3%） | 452,090（66.6%） | −18,263 |
| 水稻不同基因名个数 | 8,764 | **9,640** | **+876** |
| 收录基因对应的位点行 | 89,647 行 / 4,207 位点 | 89,647 行 / 4,207 位点 | 0 |
| 收录位点中有名的比例 | 71,384 / 89,647（79.6%） | **89,647 / 89,647（100%）** | +18,263 行 |
| 单位点多名冲突（一致性） | 7 个位点 | **3 个位点**（均为收录列表之外的旧数据） | −4 |
| 平均名称长度（有名行） | 6.95 字符 | 8.84 字符 | +1.89（别名合并所致） |
| 拟南芥行 | 510,302 | 510,302（**0 行改动**） | 0 |

> 实际写入 **64,516 行**，涉及 **2,874 个水稻位点**、**39,986 个小麦查询基因**。

## 2. 为什么要更新

`WheatRiceArabidopsis_tbl.Name1` 是多年前用混合命名体系填的：既有一批出自各类基因家族
论文的系统名（`ONAC003`、`Pib-H8`、`OsRLCK162`），也有 FunRiceGenes 收录过的正式名；同时
678,993 行水稻记录中有 470,353 行（69.3%）的 `Name1` 是字面字符串 `null`——包括 18,263 行
"其实已经有正式基因名、只是当时没收录"的记录（例如 `LOC_Os02g18370` = `TAP|TSD1`，涉及
1,345 行同源对，此前全部显示 `null`）。

## 3. 匹配与命名规则

1. 水稻靶基因先按 **MSU 位点号**（`LOC_Os…`）匹配收录列表，再按 **RAP-DB 号**
   （`Os…g…`）兜底；源文件中 `|` 分隔的多 ID 会展开，`None`/空值忽略。
2. 位点的标准名 = 收录列表 `Symbol` 列原文（本身可能就是多别名，如
   `SNAC3|ONAC066|OsNAC006`）。
3. 表里原有、但**不在**收录别名中的旧名**追加到末尾**，不丢信息：
   `ONAC003` → `SNAC3|ONAC066|OsNAC006|ONAC003`。
4. 占位符 `null` 用收录名替换；不在收录列表中的位点保持原样（API 侧已把字面 `null`
   映射为 JSON `null`，页面显示 `-`）。
5. **一个水稻位点在全表只有一个名称**：先按位点汇总，再统一回写，避免同一基因在不同
   同源对里显示不同名字。

源文件自身有 19 处同一 ID 对应两个符号的冲突（如 `LOC_Os05g06350`: `alpha1b` / `Imp3`），
按"首次出现优先"处理，完整清单见脚本 `--show-conflicts`。

## 4. 逐类统计（行级，按写入动作）

| 动作 | 说明 | 行数 |
| --- | --- | ---: |
| `fill_null` | `null` → 收录名 | 18,263 |
| `append` | 旧名不在收录别名中，追加保留 | 29,862 |
| `alias_norm` | 旧名已是收录别名之一，刷新为标准多别名串 | 16,391 |
| **合计** | | **64,516** |

位点级视角（总共 4,207 个收录位点 / 89,647 行）：

| 类别 | 位点数 | 改动行数 | 示例 |
| --- | ---: | ---: | --- |
| 仅补空值 `filled_from_null` | 777 | 18,141 | `LOC_Os02g18370` `null` → `TAP\|TSD1` |
| 合并旧符号 `merged_legacy` | 1,341 | 29,880 | `LOC_Os01g09550` `ONAC003` → `SNAC3\|ONAC066\|OsNAC006\|ONAC003` |
| 别名刷新 `alias_refresh` | 750 | 16,403 | `LOC_Os10g35240` `Rf4` → `Rf4\|PPR782a` |
| 本来已一致 `unchanged` | 1,339 | 92（其中部分行为补空值） | `LOC_Os01g58240` `RSP1` |

改动最多的 5 个位点：`LOC_Os02g18370`（1,345 行）、`LOC_Os12g06010`（1,158 行，
`null` → `osZIP-2b`）、`LOC_Os01g09550`（752 行）、`LOC_Os11g14380`（277 行）、
`LOC_Os08g42700`（252 行，`Pib-H8` → `PIBH8|Pib-H8`）。

## 5. 收录列表覆盖情况

- 4,567 条收录基因中，**4,216 条（92.3%）**能在表的 26,560 个水稻靶位点中找到对应
  （按 MSU 或 RAP 号），集中在 **4,207 个位点**上（个别位点对应两条收录记录）。
- 剩余 **351 条（7.7%）** 收录基因没有出现在任何小麦基因的同源结果中（多为非小麦同源
  家族或在 BLASTP 阈值外），清单见 `curated_not_in_homolog_table_20261129.tsv`。
- 4,207 个位点中 2,036 个名称含多别名，1,341 个额外保留了旧符号。

## 6. 一致性检查

- 拟南芥 510,302 行：**0 行改动**（本次只动水稻）。
- 表总行数、水稻行数、拟南芥行数更新前后完全一致，无增删行。
- 所有改动行都能在变更计划表里找到来源，计划外改动 **0 行**。
- 名称丢失检查：原来有名、更新后变回 `null` 的行 = **0**；
  "旧符号未出现在新名称中"的行 = **0**（即没有任何旧符号被覆盖，符合合并规则）。
- 单位点多名位点 7 → 3；剩余 3 个（`LOC_Os03g12940`、`LOC_Os06g16160`、
  `LOC_Os09g23650`）是收录列表之外的历史遗留，本次未动。
- 被替换的旧名均以"追加"方式保留，**没有任何旧符号消失**。
- 名称格式：无逗号、无首尾空格；最长 63 字符；单个名称最多 8 个别名
  （7 个收录别名 + 1 个旧符号）。

## 7. 顺带的性能修复

该表原本只有主键索引，端点每次查询都全表扫描 164 MB：

```
ALTER TABLE Comparative_Genomics_db.WheatRiceArabidopsis_tbl
  ADD INDEX idx_query (Query(40)), ADD INDEX idx_target (Target1(40)),
  ALGORITHM=INPLACE, LOCK=NONE;
```

- 单基因查询：**0.696 s → 0.005 s**（约 140×）
- `GET /api/homologs/wheat-rice-arabidopsis` 端到端：**0.012 s**
- 索引体积：`idx_query` 38.6 MB + `idx_target` 29.6 MB = 68 MB（表数据 163.7 MB，
  加索引后整表 231.8 MB）；服务器剩余 92 GB，无压力。

## 8. 代码改动

| 文件 | 改动 |
| --- | --- |
| `app/api/routers/comparative.py` | 新增 `_clean_optional_text()`：`null`/`NULL`/`None`/`NA`/`-` 等占位符统一返回 JSON `null`（页面显示 `-`），`Name1`、`Description1` 同时生效 |
| `app/static/HomologFinder/index.html` | 信息卡补充数据来源与刷新日期；`Gene Name` 列限宽折行 + `title` 悬浮显示完整别名；表格下方加多别名 `|` 说明 |
| `scripts/import_rice_geneinfo_names.py` | 新增可重跑导入脚本（默认 dry-run，`--apply` 写库，`--backup` 先备份，`--ensure-indexes` 补索引） |

站点 News（`/var/www/html/V2.0/news.json`）已用 `scripts/add_news.py` 追加一条
2026-11-29 的数据更新公告（幂等、自动备份）；首页与 `/help/news.html` 直接读取该文件，
无需改页面。

## 9. 回滚

```sql
-- 全表回滚（2026-11-29 快照，1,189,295 行）
UPDATE Comparative_Genomics_db.WheatRiceArabidopsis_tbl t
JOIN Comparative_Genomics_db.WheatRiceArabidopsis_tbl_bak_20261129 b ON b.ID = t.ID
SET t.Name1 = b.Name1
WHERE BINARY t.Name1 <> BINARY b.Name1;
```

备份表 `Comparative_Genomics_db.WheatRiceArabidopsis_tbl_bak_20261129` 保留更新前全部
1,189,295 行；确认无误后可执行 `DROP TABLE` 释放约 164 MB。

## 10. 复现 / 下次更新

```bash
# 1) 下载最新名录（覆盖仓库内快照）
curl -sL https://funricegenes.github.io/geneInfo.table.txt \
     -o docs/homologfinder/data/geneInfo.table.txt

# 2) 在生产节点上 dry-run 看影响面（DDL 账号）
WHEATOMICS_DDL_USER=root \
python3 scripts/import_rice_geneinfo_names.py \
    --geneinfo docs/homologfinder/data/geneInfo.table.txt \
    --password-file ~/.wmx/db_ddl.env --dry-run

# 3) 备份 + 写入 + 补索引
python3 scripts/import_rice_geneinfo_names.py \
    --geneinfo docs/homologfinder/data/geneInfo.table.txt \
    --password-file ~/.wmx/db_ddl.env --apply --backup --ensure-indexes

# 4) 重启 API（Python 改动生效）
sudo systemctl restart wheatomics-api
```

脚本幂等：重复执行会输出 `rows to change: 0`（本次上线后已实测）。

## 11. 附：源文件统计

| 项 | 值 |
| --- | ---: |
| 收录基因条目 | 4,567 |
| 可作为 MSU 匹配键的 ID | 4,417 |
| 可作为 RAP-DB 匹配键的 ID | 4,480 |
| 多别名条目（`Symbol` 含 `\|`） | 1,030 |
| 单个基因最多别名数 | 7 |
| 源文件内部 ID 冲突 | 19 |
