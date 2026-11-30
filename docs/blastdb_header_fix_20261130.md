# GeneHub CDS/蛋白序列坐标错误：排查与修复（2026-11-30）

## 1. 现象

用户报告 `/GeneHub/gene.html?gene=TraesCS5A02G426100`：

- 基因组位置：`Chr5A_Chinese_Spring1.0:611339186-611342238`（+ strand，与 IWGSC RefSeq v1.1 一致）
- CDS 头：`>TraesCS5A02G426100.1 loc=chr5A:506708154-506708425 strand=-`

两者相差 105 Mb 且链相反。核实结论：**CDS/蛋白头是错的**，序列本身正确。

`506,708,154-506,708,425` 是**同一位置的 LC 基因**（`TraesCS5A02G426100LC`）在
RefSeq **v2.1** 坐标系下的位置（v1.1 下该 LC 基因为 `506,138,365-506,138,637`）。

## 2. 根因：两个缺陷叠加

### 2.1 用错了注释表（坐标系不对）

2026-10-27 的 BLAST FASTA header 补注释（`scripts/enrich_all_blast_dbs.py`）把
`AABBDD_Chinese_Spring1.1`（RefSeq **v1.1**，02G 转录本）映射到了
`Genefunc_CS_IWGSC03G_table`，而该表存的是 RefSeq **v2.1**（03G）坐标。

v2.1 重装了多条染色体（5A 整体偏移约 100 Mb），于是 CS 1.1 库的每条 `loc=` 都落在
另一个坐标系里：

| 基因 | 库中头部（错） | RefSeq v1.1 真实位置 |
| --- | --- | --- |
| TraesCS5A02G426100.1 | chr5A:506708154-506708425 (−) | chr5A:611339186-611342238 (+) |
| TraesCS5A02G391700.1 | chr5A:479931811-479932091 (−) | chr5A:587411454-587423416 (−) |
| TraesCS1A02G000100.1 | chr1A:11086-42819 (+) | chr1A:40098-70338 (−) |

### 2.2 LC 后缀别名冲突（同一 ID 被 LC 行抢走）

`id_variants()` 会把 `XLC` 末尾的 `LC` 去掉生成 `X`（历史兼容：有些表存 LC 基因时不带
后缀）。表里 LC 行排在前面，`setdefault` 先到先得，于是 **LC 行的坐标写到了非 LC 的 ID 上**。

- 106,937 对 LC/非 LC 兄弟里，102,992 对（**96.3%**）坐标完全相同。
- 叠加 2.1 后，非 LC 基因拿到的是"别的基因 + 别的坐标系"的位置。

## 3. 修复前的量化

与权威表 `Genehub_DB.GenePageIWGSCv1_table`（02G + v1.1 坐标，与 Ensembl
`triticum_aestivum` 完全一致）逐条比较 CS 1.1 CDS 库的 298,773 条转录本：

| 指标 | 修复前 |
| --- | ---: |
| 坐标完全一致 | 1,452（0.5%） |
| 不一致 | 297,321（99.5%） |
| 位移 > 2 Mb | 121,068 |
| 位移 0.1–2 Mb | 9,652 |
| 位移 1–100 kb | 2,242 |
| LC 兄弟同坐标 | 102,992 / 106,937（96.3%） |

## 4. 修复内容

### 4.1 脚本（`scripts/enrich_all_blast_dbs.py`）

1. CS 1.1 改用 **v1.1 GFF**（`IWGSC_v1.1_HC_LC_20170706.gff3`，298,774 条 mRNA，
   ID 与 FASTA 完全对应），不再用 03G 表。
2. LC 后缀写法降级为**兜底键**：只有没有精确 ID 命中时才使用，绝不会覆盖真实基因 ID。
3. GFF 注释视为权威：同时替换过期的 `Description`/`Domain`（避免出现"DnaJ 序列配
   DUF659 结构域"这种混搭）。
4. 额外合并 GeneHub 的 `Description1` / `PAFM`（v1.1 GFF 本身没有功能描述）。
5. CDS 聚合不再覆盖 mRNA 区间（transcript span 优先）。

### 4.2 数据（重建 BLAST 库）

重建 `AABBDD_Chinese_Spring1.1`、`AABBBDD_Chinese_Spring1.1` 的 CDS + 蛋白共 4 个库：

- 序列 checksum 与重建前完全一致（只改 header，不动序列）；
- 旧库移到 `/var/www/html/getfasta/blastdb_backup_20261027/*.rerun-20261130_16*`。

### 4.3 展示（GeneHub 页面读的是聚合库）

GeneHub 的序列区块走 `/api/sequence/by-gene?gene_db=all_genes`，读的是**聚合库**
`all_genes` / `all_proteins`（37.3M 序列 / 34.5 Gbp），其头部是成员库的副本，重建代价大。

因此 `GET /api/sequence/by-gene` 增加了**头部校正**：对 02G（RefSeq v1.1）小麦基因，
`loc=` / `strand=` / `Description=` / `Domain=` 直接取 `GenePageIWGSCv1_table`
（即页面上"基因组位置"的同一数据源），保证同一页面的两处坐标永远一致；01G/03G 与
其他物种不受影响。

## 5. 验证

| 检查项 | 结果 |
| --- | --- |
| 用户基因头部 | `>TraesCS5A02G426100.1 loc=chr5A:611339186-611342238 strand=+ Description=Chaperone protein dnaJ, putative Domain=PF00226: DnaJ domain; PF01556: DnaJ C terminal domain; PF00684: DnaJ central domain` |
| 基因级坐标（转录本并集 vs 权威表） | **269,427 / 269,427 完全一致**（修复前转录本级仅 0.5% 对得上） |
| LC 兄弟同坐标 | **0 / 106,937**（修复前 102,992） |
| 序列条数 / 碱基数 | 298,774 / 279,181,581（CDS）、298,774 / 92,753,119（PEP），与修复前一致 |
| 随机 6 个 02G 基因经 API 校验 | 坐标逐一与权威表相符 |
| CS 1.0 / CS 2.1 抽查 | 无同类问题（CS1.0：0 / 5,617 对 LC 兄弟同坐标） |

## 6. 聚合库重建（2026-11-30 追加）

`all_genes` / `all_proteins` 是 **base + delta** 结构：`all_genes.nal` 里的第一个成员
`all_genes_base` 是合并后的物理库（33,715,539 条 / 30.6 Gbp；蛋白 20,716,274 条 /
7.67 G 残基），CS 1.1 的序列副本就在这个 base 里，所以只修成员库不会改变聚合库的头部。

按成员库重跑一遍（34.4 GB / 10.7 GB 的读取 + makeblastdb）代价高且无必要，实际做法是
**流式重写合并 FASTA 的头部**再重建索引：

```
# 1) 从已修正的 CS1.1 库导出 头部映射（298,774 条）
blastdbcmd -db AABBDD_Chinese_Spring1.1.add_Description.cds -entry all |
  awk '/^>/{h=substr($0,2); split(h,a," "); print a[1]"\t"h}' > cs11_cds_headers.tsv

# 2) 只替换匹配到的头部（序列逐字节不动）
python3 scripts/patch_aggregate_headers.py \
    --fasta  /var/www/html/getfasta/blastdb_migration_20261113/all_genes_base.fa \
    --header-map cs11_cds_headers.tsv \
    --out    /var/www/html/getfasta/aggregate_rebuild_20261130/all_genes_base.fa --apply

# 3) 重建并替换（旧库先移到 blastdb_backup_20261130/）
makeblastdb -in .../all_genes_base.fa -dbtype nucl -parse_seqids -out .../all_genes_base
```

第一次重建后发现：合并 base 里每个 CS 1.1 转录本都有**两份**——原始 ID 和
`m0012_` 命名空间副本（base 合并时对重复 ID 加的前缀，另一份来自 `AABBBDD_Chinese_Spring1.1`）。
只替换原始 ID 时，BLAST 结果里仍会出现一条带旧坐标的 `m0012_...` 命中，因此补丁脚本
增加了前缀变体处理（`mNNNN_<id>` → 保留前缀、替换其余字段），重新出库。

最终结果：

| 项 | 蛋白 | 核酸 |
| --- | --- | --- |
| 替换的头部 | 597,548（298,774 原始 + 298,774 副本），共 20,716,274 | 597,548，共 33,715,539 |
| makeblastdb 耗时 | 8.7 min（每轮） | ~20 min（每轮） |
| base 序列数 / 长度（前后一致） | 20,716,274 / 7,669,825,018 | 33,715,539 / 30,625,311,630 |
| alias 总量（base + delta） | 24,221,877 / 8,959,873,404 | 37,268,273 / 34,548,549,021 |
| `-entry TraesCS5A02G426100.1` / `m0012_…` | 坐标均已修正 | 坐标均已修正 |
| 真实 blastn/blastp 结果标题 | 正确 | 正确 |

旧聚合库整体备份在 `/var/www/html/getfasta/blastdb_backup_20261130/`。

API 层的 02G 头部校正保留：聚合库不在每次数据更新时重建，这层校正保证 GeneHub 页面
的坐标与基因组轨道永远一致。

## 7. 其他遗留

1. 其他基因组的注释表若只存基因级 ID（无转录本 `.N`），LC 兜底仍可能命中 LC 行；
   脚本已改为"精确 ID 优先、兜底只在缺键时使用"，风险大幅降低，但仍建议在新增
   基因组时确认 `gene_table` 的坐标系与 FASTA 一致。
2. 聚合库的 delta 成员表（`all_genes.nal` 里除 base 外的 28 个库）是按需增量；
   以后新增基因组若走 base 重建，需要重新生成 base 才能带上修正后的头部。

## 8. 回滚

```bash
# 旧库备份（每库一个目录，含 .nsq/.nhr/... 全量索引文件）
ls /var/www/html/getfasta/blastdb_backup_20261027/*Chinese_Spring1.1*.rerun-20261130_*
# 回滚 = 把备份目录里的文件移回 /var/www/html/getfasta/blastdb/
```
