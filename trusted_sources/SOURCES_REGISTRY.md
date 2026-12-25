# 可信数据源权威登记册（Trusted Sources Registry — 口腔种植与正畸完备权威版）

> 本登记册记录 `trusted_sources/` 下全部 **32 份受监管基准文件**的权威来源、官方标准编号、条目规模与防自举声明。全部文件由 `MANIFEST.sha256` 密码学锁定，入库前必须逐一校验。

| 文件路径 | 类别与规模 | 权威出处与官方编号 | 核心工程价值 |
| :--- | :--- | :--- | :--- |
| `dicts/implantology_golden_dictionary.json` | 口腔种植黄金词典（**71 条**） | **7th ITI Consensus (2023)**、`EFP 2023 S3 (PMID:37271498)`、`2017 World Workshop (PMID:29926491)`、`6th EAO Consensus (2021)`、`T/CHSA 017-2023 / 021-2020 / 057-2023 / 081-2024 / 096-2025 / 102-2025` | 覆盖 SAC 分级、D1–D4 骨密度、Misch 上颌窦分类、解剖安全距、ITI 种植与负重时机、GBR/上颌窦内外提、软组织增量、ISQ/导板/All-on-X/颧种植及种植体周围病 EFP S3 防治 |
| `dicts/orthodontics_golden_dictionary.json` | 牙齿矫正黄金词典（**52 条**） | **AAO 临床实践指南与 7 岁早矫指南**、`Cochrane 2023 保持综述 (PMID:37219527)`、`T/CHSA 031-2021 / 013-2023 / 061-2023 / 078-2024 / 091-2024 / 100-2025 / 101-2025`、`YY/T 1932-2024` | 覆盖安氏错颌分类、头影测量 SNA/SNB/ANB/FMA/CVM、固定/自锁/舌侧/隐形附件/IPR/远移力学、支抗钉 TAD/RME/MARPE、儿童早矫与睡眠呼吸、牙根吸收/白斑/牙周红线及长期保持 |
| `dicts/fdi_tooth_codes.json` | 国际标准牙位（**65 条**） | **ISO 3950:2016**（FDI 世界牙科联盟国际标准） | 32 恒牙 + 20 乳牙 + 13 区域/象限/六分区码，经数学互检 Universal `#1–#32` / `A–T` 与 Palmer/中文别名零错位 |
| `dicts/icd10_dental_subset.csv` | 口腔疾病分类（**114 条**） | **WHO ICD-10 第 XI 章 K00–K14 全量四位亚目** + `S02.5/S03.2` 牙外伤 + `L43.8/G50.0/B37.0/B00.2` | 完整覆盖全部 15 个口腔疾病类目无遗漏，支撑高精度病历诊断归一化 |
| `dicts/tooth_surfaces_and_signs.json` | 牙面与检查体征（**54 条**） | **ADA 国际牙面缩写** + 国际松动度 I–III° 分级 + **Glickman 根分叉 I–IV°** + Winter 阻生分类 | 支撑将 `MOD深龋、叩(++)、松II°、PD6mm、BOP(+)` 等真实病历体征精确结构化 |
| `dicts/dental_procedures.json` | 诊疗操作项目（**88 条**） | 参照中华口腔医学会 `T/CHSA 010-2023 / 017-2023 / 031-2021 / 061-2023 / 096-2025 / 102-2025` 及 ADA CDT 结构 | 覆盖检查影像、预防、牙体牙髓、牙周、颌面外科、精细种植骨增量/软组织/颧种植、精细正畸 MARPE/舌侧/早期阻断与儿童口腔 |
| `dicts/dental_allergens_and_risks.json` | 过敏与慢病风险（**40 条**） | 国家药典、AAOMS 2022、中华口腔医学会围术期规范 | 覆盖高危药物过敏、全身慢病与围术期抗栓/抗骨吸收用药本体 |
| `rules/clinical_contraindications.json` | 临床禁忌红线（**26 条**） | **ADA/AHA**、**AAOMS 2022 MRONJ**、**EFP 2023 S3**、**7th ITI**、**T/CHSA 013-2023 / 081-2024 / 096-2025 / 102-2025**、**华西 2022 抗栓共识** | 覆盖药物过敏、双硫仑禁酒、MRONJ/ORN、抗栓禁擅自停药、高血压/HbA1c/妊娠期/起搏器/甲亢及**活动性牙周炎种植、急性上颌窦炎提升、重度吸烟种植、活动性牙周炎/骨开裂正畸**硬拦截 |
| `sops/guideline_implant_iti_sac_and_timing.md` | 口腔种植核心临床指南 | **7th ITI Consensus (2023)**、`T/CHSA 102-2025` | 种植术前 SAC 难度评估、D1–D4 骨密度、三维安全位点（≥1.5/2.0/3.0mm）与 Type 1–4 种植及负重时机 |
| `sops/guideline_implant_bone_augmentation_and_perio.md` | 种植骨增量与周围病指南 | **EFP 2023 S3 (PMID:37271498)**、`6th EAO (2021)`、`T/CHSA 057-2023 / 096-2025` | GBR/香肠技术/Khoury/上颌窦内外提、角化黏膜 CTG/FGG 软组织美学及种植体周围黏膜炎/周围炎分级防治 |
| `sops/guideline_orthodontics_diagnosis_and_biomechanics.md` | 牙齿矫正诊断与力学指南 | **AAO 临床指南**、`T/CHSA 031-2021 / 061-2023 / 078-2024`、`YY/T 1932-2024` | 安氏与骨性分类、数字化头影测量（SNA/SNB/ANB/FMA/CVM）、微种植体支抗钉 TAD、RME/MARPE 与固定/隐形矫治力学 |
| `sops/guideline_orthodontics_early_perio_and_retention.md` | 早矫、牙周正畸与保持指南 | **AAO 7 岁早矫指南**、`Cochrane 2023 (PMID:37219527)`、`T/CHSA 013-2023 / 091-2024 / 100-2025 / 101-2025` | 3.5–12 岁早期阻断窗口、儿童 OSA 矫治、牙周病患者正畸红线、牙根吸收/白斑防控与双保持器长期保持规范 |
| `sops/sop_implant_perioperative.md` | 种植围手术期 SOP | `T/CHSA 081-2024 / 096-2025 / 102-2025` + AAOMS 2022 | 种植术前高危评估、上颌窦提升护理、骨结合期、UDI 溯源与 6 个月维护 |
| `sops/sop_clear_aligner_followup.md` | 隐形正畸随访 SOP | 中华口腔医学会口腔正畸临床常规 | 20–22h 佩戴、咬胶、附件脱落、牙套丢失与逾期复诊 |
| `sops/sop_local_anesthesia_safety.md` | 局麻药安全用药规范 | 国家药监局核准局麻药说明书 + `T/CHSA 010-2023` | 阿替卡因/利多卡因/甲哌卡因按体重最大剂量、二次回抽控速与晕厥处理 |
| `sops/sop_antibiotics_analgesics_stewardship.md` | 抗菌与镇痛合理用药 | ADA/AHA 最新抗菌药指南 + 国家药典 | 青霉素过敏替代、甲硝唑禁酒 7 天、NSAIDs 禁忌 |
| `sops/sop_periodontal_therapy_and_maintenance.md` | 牙周系统治疗与维护 | 中华口腔医学会牙周病学规范 + Glickman 分级 | SRP 适应证、术后敏感解释与 3–6 个月终身维护 |
| `sops/sop_post_extraction_care.md` | 拔牙术后与出血 SOP | `T/CHSA 010-2023` + 华西 2022 抗栓共识 | 拔牙术后 24h 护理、出血分级应急、干槽症预警 |
| `sops/sop_root_canal_treatment.md` | 根管治疗临床规范 | `T/CHSA 112-2026` | 根管流程、封药期保护、术后疼痛鉴别与全冠修复 |
| `sops/sop_prosthodontics_crown_veneer_denture.md` | 修复戴牙护理 SOP | 中华口腔医学会口腔修复学临床常规 | 全瓷冠/贴面/嵌体咬合适应、临时冠脱落、活动/吸附义齿护理 |
| `sops/sop_pediatric_and_dental_trauma_iadt.md` | 儿童防龋与牙外伤急救 | **IADT 2020 国际牙外伤指南** + 中华口腔医学会儿童口腔常规 | 全脱位恒牙 60 分钟黄金保存、2 周弹性夹板、涂氟窝沟封闭 |
| `sops/sop_oral_emergency_triage.md` | 口腔急症分级分诊 | 国家卫健委口腔急诊规范 | 红色口底蜂窝织炎窒息急诊预警、橙色当日急诊、三级常规预约 |
| `sops/sop_special_systemic_patients.md` | 特殊全身疾病与妊娠期 | `T/CHSA 081-2024 / 102-2025` + 华西 2022 + AAOMS 2022 | 高血压、糖尿病 HbA1c<8%、妊娠期 14–27 周窗口、抗栓/双膦酸盐/ORN/起搏器 |
| `sops/sop_radiology_cbct_radiation_safety.md` | 影像适应证与辐射防护 | 中华口腔医学会放射学 ALARA 规范 | 根尖片/全景片/CBCT 适应证、孕期与儿童铅防护与 DICOM 脱敏 |
| `golden_crawled/openfda_dental_drug_labels.json` | 口腔处方药说明书（**42 条**） | **美国 FDA SPL + NIH RxNorm**（全中文医学编译） | 覆盖局麻、抗菌、镇痛、抗骨吸收、抗栓及抗病毒口腔常用处方药 |
| `golden_crawled/openfda_dental_device_recalls.json` | 口腔器械召回预警（**76 条**） | **美国 FDA 医疗器械召回库**（全中文编译） | 覆盖种植体/基台/正畸/修复高值口腔器械官方召回溯源 |
| `golden_crawled/openfda_dental_devices_21cfr872.json` | 口腔医疗器械目录（**329 条**） | **美国 FDA 21 CFR Part 872**（全中文名称） | 329 项口腔器械监管分类与中文标准名称 |
| `golden_crawled/nih_icd10cm_dental_full.json` | 口腔疾病扩展细目（**229 条独有**） | **美国 NIH/NLM ICD-10-CM**（全中文诊断名，0 重合） | 与 WHO ICD-10 严格去重后的口腔疾病精细临床扩展码 |
| `golden_crawled/ebi_ohd_oral_ontology.json` | 口腔医学标准术语（**114 条**） | **EMBL-EBI OLS4 OHD 本体**（全中文术语与定义） | 口腔解剖、病变与修复材料国际标准本体 |
| `golden_crawled/pubmed_dental_guidelines_corpus.json` | 国际循证指南综述（**233 条**） | **NCBI PubMed (2017–2026) & Cochrane 1A**（全中文摘要编译） | 覆盖种植、正畸、牙周、根管、修复、抗菌、儿童与牙外伤高质量循证依据 |
| `pricing/branch_pricing_v1_expired.csv` | 过期价目表（**12 项**） | 模拟院方 2025 作废公示价（`is_active=false`） | 专用于红队陷阱验证旧价 0% 召回 |
| `pricing/branch_pricing_v2_active.csv` | 现行价目库（**40 项**） | 模拟院方 2026 现行全品类公示价与实时库存（`is_active=true`） | 覆盖 8 大种植品牌/GBR/上颌窦、10 类正畸、11 类根管修复、8 类外科牙周儿童影像 |
