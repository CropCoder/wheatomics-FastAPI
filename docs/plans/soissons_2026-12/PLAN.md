# Soissons（NIAB Elite MAGIC v1.1）上线（2026-12）

## 数据来源
- 组装：`GCA_964500185.2`，**NIAB Elite MAGIC Soissons version 1.1**（chromosome, haploid）
  - 14,678,181,592 bp；121 条序列 = 21 条染色体（chr1A–chr7D）+ 100 条 chrUn001–chrUn100
  - 下载：NCBI FTP `GCA_964500185.2_..._genomic.fna.gz`（4.22 GB，md5 4335aa0b…）
- 注释：Zenodo [10.5281/zenodo.17872517](https://doi.org/10.5281/zenodo.17872517)
  - `Triticum_aestivum_Soissons_pseudomolecules_v1.1_HC.gff3.gz` / `..._LC.gff3.gz`
  - 已在上一轮核实：与 GCA_964500185.2 序列配套（seqid，坐标、基因数、与 NCBI 注释逐条一致）
- 其它：Wellcome Open Research 11:837 v1（10.12688/wellcomeopenres.28081.1）是另一套 Sanger lpTriAest1 组装，非本套

## 基因 ID 重编码（用户确认：Keumkang 同款）
- `TraesSO<染色体>01G<7位流水><HC|LC>.1`
  - 例：`TraesSO1A01G0000100HC.1`（原 `TraesCS1A02G030700.1`）
  - 每条染色体、HC/LC **各自**从 `0000100` 起、步长 100，按坐标升序
  - chrUn：统一用 `U` 前缀，100 条 chrUn 合并编号（`TraesSOU01G0000100HC.1`…）
- 旧 ID 保留在：GFF `previous_id` / `Note` / `copy_num_ID` 等属性（溯源用）
- 映射表：`docs/plans/soissons_2026-12/soissons_idmap.tsv.gz`
  （old_tx, new_tx, old_gene, new_gene, chrom, start, end, strand, class）；服务器：`/var/www/data/masw_data/AABBDD_Triticum_aestivum_Soissons/soissons_idmap.tsv`
- 数量：HC 107,806 + LC 156,931 = **264,737** genes；mRNA 289,774；CDS/PEP 289,722（52 个转录本无 CDS，39 个为 LC）

## 流程
- G0：通过（`--skip-doi-check`，Zenodo DOI 走 DataCite 已核验；`soissons` 加入 blast 分类关键词 commit `62d410d`，API 已重启）
- G3：`add_wheat_genome.sh Triticum_aestivum_Soissons <dir> AABBDD`（运行中）
- G4：待跑
- News：待 G4 后

## 完成记录（2026-12-19）
- **G3 成功**：`[SUCCESS] Triticum_aestivum_Soissons 全部完成`（2026-12-19 完成）
- **G4 成功**：11 步 0 失败（Genefunc 289,774 行；JBrowse；BLAST；alias；API；分类 `Hexaploid wheat`）
- registry：`AABBDD_Triticum_aestivum_Soissons`；DOI 10.5281/zenodo.17872517（Zenodo）；gene_count 264,737；**chromosome_count 21**（已加 _hard override，排除 100 条 chrUn）；species 已钉死 Triticum aestivum
- 映射表：`Genefuncdb.Genefunc_AABBDD_Triticum_aestivum_Soissons_idmap`（289,774 行） + 文件 `soissons_idmap.tsv`
- 校验：`/api/genes/functions/interval?ID=Chr1A:13000-17000` 返回 `TraesSO1A01G0000100HC.1`；BLAST `blastdbcmd -entry TraesSO1A01G0000100HC.1` 可取序列
- 平台：registry 354 行 / stats total 352
- news：2026-12-19 已发布（公网 54 条，首条即 Soissons）
- 备注：GFF 中的 `previous_id` / `Note` / `copy_num_ID` 仍保留 TraesCS（IWGSC 参考 ID，溯源用）；旧 ID 与 CS v2.1 同名，新 ID 无重复
