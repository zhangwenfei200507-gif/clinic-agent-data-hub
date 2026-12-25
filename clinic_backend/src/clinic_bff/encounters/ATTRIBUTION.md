# 3D 口腔解剖模型开源署名说明

本目录包含的 `dental_arch_core.glb` 与 `dental_landmarks.json` 改编自以下开源项目与解剖数据库：

- **Dental Scope** (https://github.com/Yoosseph/dental-scope) — 代码协议 MIT，解剖整理内容协议 CC BY-SA 4.0
- **BodyParts3D / Anatomography** (© The Database Center for Life Science) — 3D 解剖模型协议 CC BY-SA 2.1 Japan
- **Z-Anatomy** (https://github.com/Z-Anatomy/Z-Anatomy) — CC BY-SA 4.0

> 本模型仅用于口腔医疗数据中台与诊所可视化展示及医患沟通示意。

teeth.bin 是该模型的逐牙平行投影厚度图集。改编包含沿颊侧观察、方向校正及厚度归一化。沿用 CC BY-SA 4.0（https://creativecommons.org/licenses/by-sa/4.0/）。在项目根目录执行 node clinic_frontend/scripts/build-projections.mjs 可重新计算。
