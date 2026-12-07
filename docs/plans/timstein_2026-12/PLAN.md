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
