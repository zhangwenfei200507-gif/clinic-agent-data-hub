# UI 界面全量截图集 — 全中文版（医疗亮白主题）

本目录收录 **Clinic Agent Data Hub（口腔医疗 Agent 数据中台 & 智慧口腔诊所平台）** 的全中文界面运行截图（共 **24 张**，统一采用 **100% 医疗亮白浅色主题**、`1440×900` 逻辑视口与 `2160×1350` 高清视网膜渲染），顶栏均支持一键无刷新切换中英文。全部截图基于本地合成虚拟数据，不含真实患者隐私。

> 如需查看对应的 **24 张全英文界面截图集**，请前往 **[`ui/en/` Full English Edition](../en/README.md)**；返回双语总目录请见 **[`ui/README.md`](../README.md)**。

---

## 一、数据中台控制台（`:5173` · 18 张全页面）

### 1. 登录入口、主控工作台与交互浮层

| 01. 员工统一登录页 | 02. 主控工作台总览（多智能体拓扑 · MCP + Rust） |
| :---: | :---: |
| ![员工登录页](01_hub_staff_login.png) | ![主控工作台总览](02_hub_workbench_overview.png) |

| 03. Spotlight 全局命令与语义检索浮层（`⌘K`） | 04. Agent 对话回复与 MCP 底层调用链路透视抽屉 |
| :---: | :---: |
| ![Spotlight 全局浮层](03_hub_spotlight_command.png) | ![MCP 链路透视抽屉](04_hub_mcp_trace_drawer.png) |

| 05. 接入 Agent 调用画像与凭证管理浮层 | 06. 全量 Agent 自动清洗记录分页浮层 |
| :---: | :---: |
| ![应用凭证管理浮层](05_hub_app_credentials_modal.png) | ![全量清洗记录浮层](06_hub_cleaning_feed_modal.png) |

### 2. 患者档案中心与 3D 32 颗牙位数字孪生

| 07. 患者档案总览列表（脱敏编号与警示筛选） | 08. 患者详情 · 3D 32 颗牙位数字孪生（真实缺牙空槽） |
| :---: | :---: |
| ![患者档案列表](07_hub_patients_directory.png) | ![患者 3D 牙位数字孪生](08_hub_patient_3d_dental_twin.png) |

| 09. 患者详情 · L1 脱敏核心画像（Redis 热命中）与照护计划 | 10. 患者详情 · 临床就诊时间轴（0 明文 PII + 血缘溯源） |
| :---: | :---: |
| ![L1 脱敏核心画像](09_hub_patient_l1_overview.png) | ![临床就诊时间轴](10_hub_patient_clinical_timeline.png) |

| 11. 患者详情 · 临床高危警示、过敏史与基础病史 |
| :---: |
| ![临床高危警示](11_hub_patient_clinical_alerts.png) |

### 3. 权威医学知识库、黄金医学词典与自动清洗解剖台

| 12. 权威中文医学知识库（471 篇指南 + SHA-256 溯源） | 13. 1,224 条黄金医学词典列表（全中文口腔专科分类） |
| :---: | :---: |
| ![权威医学知识库](12_hub_knowledge_search.png) | ![黄金医学词典列表](13_hub_golden_dictionary_list.png) |

| 14. 黄金医学词典详情抽屉（权威定义与同义检索词） | 15. 自动清洗记录页 · 三栏解剖台（Rust 确定性 + 双时态仲裁） |
| :---: | :---: |
| ![黄金词典详情抽屉](14_hub_golden_dictionary_detail.png) | ![自动清洗三栏解剖台](15_hub_cleaning_workbench.png) |

### 4. 员工权限治理与沙箱诊断控制面

| 16. 员工与权限管理页（工号、角色与门店授权） | 17. 测试与诊断 · Agent 诊断沙箱页 |
| :---: | :---: |
| ![员工与权限管理](16_hub_staff_management.png) | ![Agent 诊断沙箱](17_hub_diagnostics_agent.png) |

| 18. 测试与诊断 · MCP `2026-07-28` 接入检测与配置模板 |
| :---: |
| ![MCP 接入配置面板](18_hub_diagnostics_mcp_config.png) |

---

## 二、智慧口腔诊所平台（`:5174` · 6 张基础页）

| 19. 患者与员工统一入口（有档速选 + 新客建档） | 20. 患者端首页与 AI 口腔客服主视觉 |
| :---: | :---: |
| ![诊所统一登录入口](19_clinic_login.png) | ![患者端首页 AI 口腔客服](20_clinic_patient_home.png) |

| 21. 患者口腔健康档案与医生已签发 3D 32 颗牙位图 | 22. 患者账单与诊疗费用明细 |
| :---: | :---: |
| ![患者健康档案与 3D 牙位](21_clinic_patient_records.png) | ![患者账单页](22_clinic_patient_bills.png) |

| 23. 主治医师接诊工作台（队列、过敏提示与 AI 转接） | 24. 主治医师 3D 32 颗牙位与全景 X 光片对照核验 |
| :---: | :---: |
| ![主治医师接诊工作台](23_clinic_doctor_workspace.png) | ![主治医师 3D 牙位对照](24_clinic_doctor_3d_twin.png) |
