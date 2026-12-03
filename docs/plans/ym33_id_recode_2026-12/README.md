# YM33 基因 ID 重编码（2026-12-03）

## 背景
YM33（扬麦 33，T2T 基因组，Mol Plant 2025，DOI 10.1016/j.molp.2025.12.022）原注释基因 ID 为
`GWHTGEPG000001.1` … `GWHTGEPG124930.1`（全基因组连续流水，无法从 ID 读出染色体）。

## 新命名规则（对齐 Keumkang 约定，去掉 HC/LC）
```
TraesYM33 + <染色体> + 01G + <7 位流水号> + .1
例：TraesYM331A01G0000100.1   （Chr1A 第 1 个基因）
    TraesYM337D01G0710500.1   （Chr7D 最后一个基因）
```
- 流水号每条染色体独立，从 `0000100` 起、步长 `100`
- 基因按染色体坐标（Start1）升序编号；染色体顺序 1A→7D
- 转录本后缀统一 `.1`（YM33 每基因单转录本）
- 共 124,930 个基因 / 21 条染色体

## 映射表
- MySQL：`Genefuncdb.Genefunc_AABBDD_YM33_idmap`
  （old_tx, new_tx, new_gene, old_gene_acc, chrom, start1, end1, strand）
- 文件：`ym33_idmap.tsv.gz`（本目录；同源副本在服务器
  `/var/www/data/masw_data/AABBDD_YM33/ym33_idmap.tsv`）
- 旧基因 accession（`GWHGGEPG…`）保留在 GFF 的 `Accession` / `Parent_Accession` 属性中，可回溯

## 已同步修改的位置
1. 注释：`/var/www/data/tiantian_data/wheat_genome/{gff,cds,pep}/YM33.*`
   - GFF 的 `gene`/`mRNA` ID、`Parent`、mRNA `Accession` 全部改为新 ID
2. 平台基因表：`Genefuncdb.Genefunc_AABBDD_YM33_table.Gene`（124,930 行）
3. BLAST CDS/PEP：`/var/www/html/getfasta/blastdb/AABBDD_YM33.add_Description.{cds,pep}`
   头部 ID 已替换，并用 `makeblastdb -parse_seqids` 重建索引
4. JBrowse：`/var/www/html/jbrowse-1.12.3-release/YM33/tracks/all_gene/*/lf-*.json`
   （2,492 个文件中的 `GWHTGEPG…` / `GWHGGEPG…` 已替换）
5. OrthoFinder：
   - `/var/www/html/orthefind/Results_Jul24/Orthogroups/Orthogroups.txt`
   - `orthofinder_n.{sequence_ids, gene_to_og, gene_positions, orthogroups}`（gene_hash 重算为 MD5(新 ID)）

## 验证
- Genefunc/BLAST/JBrowse/Orthogroups 中 `GWHTGEPG` 残留 = 0
- `blastdbcmd -entry TraesYM331A01G0000100.1` 可取出 CDS/PEP
- `/api/genes/functions/interval?ID=Chr1A:40000-50000&table=Genefunc_AABBDD_YM33_table` 返回新 ID
- `/api/orthofinder/search?q=TraesYM331A01G0000100.1` 返回 OG0000631
- `/api/jbrowse/datasets/YM33/trackList` 正常（Reference + all_gene）

## 回滚
备份在 `/var/www/data/masw_data/AABBDD_YM33/backup_20261203/`：
- `YM33.gff3` / `YM33.cds` / `YM33.pep`
- `Genefunc_AABBDD_YM33_table.sql`（旧表 dump）
- `blastdb/`（旧 FASTA，索引需重建）
- `jbrowse/YM33_all_gene.tar.gz`
- `Orthogroups.txt`
