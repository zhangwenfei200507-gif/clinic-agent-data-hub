# 虚拟患者多源测试沙箱目录 (`mock_sources`)

本目录用于存放固定种子的虚拟患者生成器 (`generator.py`) 及其生成的 4 套独立模拟上游源（EMR / Billing / Inventory / PACS DICOM）与 `ground_truth.json` 验收基准。
所有数据均带 `is_synthetic = TRUE` 水印，仅用于本地真实流程测试。
