# Boost 上线 + Timstein 注释 v2.0 升级（2026-12-23）

## 数据来源
- figshare dataset: [10.6084/m9.figshare.33201099](https://doi.org/10.6084/m9.figshare.33201099) v3（2026-09-29，59 files，10.26 GB）
- 关联 preprint: "Divergent immune trajectories distinguish resistance and susceptibility to bacterial leaf streak in wheat"
  bioRxiv 2026-11-24，[10.64898/2026.11.19.767916](https://doi.org/10.64898/2026.11.19.767916)
- figshare 被 WAF 拦截 → 用 ego-browser 浏览器下载读取文件（ReadME 见本目录说明）

## Boost（新基因组，v1.0）
- 组装：**GCA_062045534.1**（Boost_v1.0，chromosome，haploid）
  - 14,575,251,071 bp；2,331 条序列 = 21 条染色体 + 2,310 条 scaffold
- 注释：`Boost_v1.0.gff3` / cds / pep
  - **202,755 基因 / 222,703 mRNA**
  - 基因 ID 保留作者原命名 `TraesBO1A01G0000100`（= 平台风格，无需再改）
- 规范化：`1A→Chr1A`、`scaffold_22→ChrUn_22`（与 G3 要求的 `ChrUn_*` 约定一致）
- G0 元数据：DOI 10.64898/2026.11.19.767916（bioRxiv preprint），accession GCA_062045534.1，
  species Triticum aestivum，cultivar Boost，journal bioRxiv (preprint)，year 2026
- 分类关键词：`boost` 加入 blast.py hexaploid_wheat（commit `52a3bf6`）

## Timstein v2.0（升级，同一 GCA_058774805.1 组装）
- 旧（v1.0，仅 HC，21 条染色体）：105,381 基因 / 129,211 mRNA，`TraesTS…01G…`
- 新（v2.0，全部）：**203,792 基因 / 224,140 mRNA**，`TraesTS…02G…`
  - 21 条染色体基因 200,561 + 3,231 个 scaffold 基因；GFF seqid 1827 条
  - 使用完整组装 GCA_058774805.1：14,753,609,593 bp / **3,109 条序列**（21 chr + 3,088 scaffold）
- 规范化：`1A→Chr1A`、`scaffold_###→ChrUn_###`；基因 ID 不改（新 ID 自带 02G 版本号）
- 替换流程：
  1. 备份旧目录 → `/var/www/data/masw_data/timstein_v1_backup_20261223/`
     （含旧数据集目录、旧 JBrowse 目录、旧 BLAST DB 257 个文件、Genefunc dump `Timstein_v1_genefunc.sql.gz`）
  2. 旧 JBrowse 目录移走；旧 BLAST DB 文件移走；`Genefunc_AABBDD_Triticum_aestivum_Timstein_table` 用 root DROP
  3. 新数据目录就地改名（`…_Timstein`），重跑 G0 → G3（SUCCESS）→ G4（失败 0）
  4. rebuild 中新增 `chromosome_count=21` 的 _hard override（.fai=3109 条序列），species 保持 `Triticum aestivum`
- 结果：Genefunc **224,140** 行；JBrowse refSeqs 3109、all_gene 更新为新 ID；BLAST genome 2,109→3,109 seqs
- 旧→新基因映射（坐标 overlap）：`timstein_v1v2_idmap.tsv.gz`
  - 76,950 个旧基因与 v2 基因有 ≥50% 旧基因长度 overlap，8,004 弱重叠，20,427 无对应
  - 列：old_gene, new_gene, chrom, old_start, old_end, overlap_frac_old, overlap_frac_new

## 完成记录（2026-12-23）
- Timstein v2.0：G3 SUCCESS → G4 0 失败；Genefunc 224,140；JBrowse refSeqs 3,109；BLAST genome 3,109 seqs / 14,753,609,593 bp；
  registry gene_count 203,792、chromosome_count 21、species Triticum aestivum；rebuild --diff 0
- Boost：G3 SUCCESS → G4 0 失败；Genefunc 222,703；JBrowse refSeqs 2,331；BLAST genome 2,331 seqs / 14,575,251,071 bp；
  registry gene_count 202,755、chromosome_count 21、species Triticum aestivum；DOI 10.64898/2026.11.19.767916（bioRxiv preprint）；
  rebuild --diff 0
- 平台：registry 355 行；stats total 353
- News 2026-12-23 已发（公网 56 条）
- 备注：改号旧 Timstein v1 的基因 ID（TraesTS…01G…）已不在任何检索体系（Genefunc/JBrowse/BLAST 全部换成 02G 新 ID），
  旧 ID→新 ID 对照用 `timstein_v1v2_idmap.tsv.gz`（按坐标 overlap，76,950 个旧基因 ≥50% 重叠可映射）
- 备份：`/var/www/data/masw_data/timstein_v1_backup_20261223/`
