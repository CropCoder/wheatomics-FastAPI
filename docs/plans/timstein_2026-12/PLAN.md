# Timstein 基因组上线（2026-12）

## 论文
- **A reference-grade chromosome-level genome assembly of a historically important U.S. bread wheat cultivar Timstein**
- Scientific Data 2026, DOI [10.1038/s41597-026-07930-9](https://doi.org/10.1038/s41597-026-07930-9)
- 14.76 Gb，21 条染色体（1A–7D），~105K 高置信基因；~85% TE；BUSCO 97.4–99.6%，LAI >13
- 组装：PacBio HiFi + Hi-C（hifiasm/YaHS），GenBank `GCA_058774805.1`（Timstein_v1.0）

## 数据来源
- **主数据（已采用）**：GrainGenes JBrowse 数据目录
  - 组装：`https://graingenes.org/ggds/whe-timstein/tracks/seq/dna.fa.gz`（bgzip, 3.84 GB）
  - 注释：`https://graingenes.org/ggds/whe-timstein/tracks/hc.s.gff.gz`（bgzip, 25.5 MB）
- figshare（`10.6084/m9.figshare.31633780`）被 AWS WAF 拦截，脚本无法下载；其内容（GFF/protein/CDS/repeat）与 GrainGenes 同源
- GenBank 备用：`GCA_058774805.1`

## 规范化
- 目录：`/var/www/data/masw_data/AABBDD_Triticum_aestivum_Timstein/`
- FASTA 头 `1A` → `Chr1A`（21 条）
- GFF 第 1 列 `1A` → `Chr1A`；基因 ID 保留原注释 `TraesTS1A01G0000100` 体系
- CDS/PEP 用 gffread（`/home/fei/mambaforge/bin/gffread`）从 GFF+FASTA 提取

## 计数
| 项目 | 数量 |
|---|---|
| 基因 | 105,381 |
| mRNA | 129,211 |
| CDS/PEP | 129,210（`TraesTS7B01G0448400.1` 只有 exon+3'UTR，无 CDS） |
| 基因组 | 14,682,095,228 bp，21 条 |

## 上线步骤
- G0：通过（`name_plan.json`）；`AABBDD_Triticum_aestivum_Timstein`
- 分类修复：`app/api/routers/blast.py` 的 hexaploid_wheat keywords 加 `timstein`（commit `0715acd`），API 已重启
- G3：`add_wheat_genome.sh Triticum_aestivum_Timstein <dir> AABBDD`（运行中）
- G4：`finish_genome_integration.sh AABBDD Triticum_aestivum_Timstein 10.1038/s41597-026-07930-9 ...`
- News：待 G4 后统一公告

## 完成记录（2026-12-07）
- **G3 成功**：`[SUCCESS] Triticum_aestivum_Timstein 全部完成`，完成时间 2026-12-07 23:07
  - 产物：`.genome` 14.68 GB、`.add_Description.{cds,pep}`、`.add_eggnog_ChineseSpring02G.gff3`、miniprot GFF3
- **G4 成功**：11 步 0 失败（Genefunc 129,211 行、JBrowse 卡片、BLAST 库、alias、API、分类 `Hexaploid wheat`）
- **registry**：`AABBDD_Triticum_aestivum_Timstein`；DOI 10.1038/s41597-026-07930-9；Scientific Data 2026；gene_count 105,381；chromosome_count 21
- **species 钉死**：rebuild 的修正映射新增 `species` 字段支持，Timstein 固定为 `Triticum aestivum`（commit `40e9689`）
- **news**：2026-12-07 已发布；公网 `news.json` 48 条，含 Timstein
- 平台计数：351 个基因组 / 248 JBrowse / 249 gene_function

## TE（Repeat）轨道（2026-12-08）
- 来源：figshare `10.6084/m9.figshare.31633780` 的 `Timstein_TEs.gff3.zip`（122.57 MB）
  - figshare 被 WAF 拦截，用 ego-browser 通过浏览器下载事件取得（file id 62733808）
- 内容：`clariTE` 注释，**4,601,227 个 repeat_region**，21 条染色体；seqid `1A` → `Chr1A`
- 转换：JBrowse 1.12.3 GFF3Tabix 只支持 TBI（≤512 Mb），小麦染色体超限；改用
  `flatfile-to-json.pl` 生成 NCList（conda perl），产出 `tracks/TE` **769 MB**
- trackList.json 增加 `TE`（key=TE, category=Repeats, NCList）；`jbrowse_meta` 已重新导入
- 浏览器验证：Chr1A:74–86 kb 正常显示 `RLG_famc1.2` 等 TE 特征
- 原始 `TE.gff.gz`/`.csi` 与中间 `TE.simple.gff3` 已清理；`trackList.json.bak-20261208` 为回滚备份
