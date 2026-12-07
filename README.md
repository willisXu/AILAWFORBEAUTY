# 跨國化妝品法規自動稽核與成分風險比對系統

Cross-Border Cosmetics Regulation Compliance Audit System

## 概述 Overview

以各國官方法規文件（PDF）為來源的化妝品成分合規檢查系統，支援 EU / JP / CN / CA / ASEAN 市場。
成分比對完全在瀏覽器端完成。

Ingredient compliance checking for EU / JP / CN / CA / ASEAN, sourced from the official regulation documents (PDF).
All ingredient matching runs in the browser.

線上站點 Live site: <https://willisxu.github.io/AILAWFORBEAUTY/>

## 功能特點 Features

- ✅ 成分表（CSV / Excel）上傳與即時合規比對，依 INCI 名稱與 CAS 號比對 (Ingredient upload and real-time check by INCI name and CAS number)
- ✅ 多市場合規矩陣，可匯出 CSV / PDF (Multi-market compliance matrix with CSV / PDF export)
- ✅ 法規瀏覽：各市場的禁用／限用／准用防腐劑／防曬劑／著色劑清單 (Regulations Browser: prohibited / restricted / preservatives / UV filters / colorants per market)
- ✅ 跨市場比較 (Cross-market comparison)
- ✅ 官方 PDF 擷取管線，結果版本化並提交到倉庫 (PDF extraction pipeline with versioned, committed output)
- ✅ 瀏覽器端處理，成分表不離開使用者裝置 (Browser-side processing; ingredient lists never leave the device)

## 合規判定 Compliance verdicts

| 狀態 Status | 意義 Meaning |
|---|---|
| `banned` | 成分列於禁用清單 Listed as prohibited |
| `non_compliant` | 濃度超過上限或產品類型不允許 Exceeds the concentration limit or product type not allowed |
| `restricted_compliant` | 列於限用清單且符合已知條件 Restricted and within the known conditions |
| `compliant` | 未列於任何清單，或列於准用清單且符合上限 Not listed, or permitted and within the limit |
| `insufficient_info` | 缺少濃度、資料庫無上限資料、或法規資料無法載入——**需人工核對** Missing concentration, no limit data, or rules could not be loaded — **verify manually** |

系統不會把「缺少資訊」判成「合規」：空白濃度、准用／限用清單中沒有濃度上限的條目、以及載入失敗的市場，一律回報 `insufficient_info`。

The checker never turns missing information into a pass: blank concentrations, list entries without a limit in the database, and markets whose rule files failed to load are all reported as `insufficient_info`.

## 系統架構 Architecture

```
官方法規 PDF  ──►  data/raw/<J>/            (上傳或提交 Uploaded or committed)
                     │  scripts/extract_regulations_from_pdfs.py
                     ▼
                  data/extracted/<J>/extracted_latest.json
                     │  scripts/convert_extracted_to_parsed.py --sync
                     ▼
                  data/parsed/<J>/<table>_latest.json   ◄─ 法規瀏覽 / 合規檢查 (Browser reads these)
                  data/rules/<J>/latest.json            ◄─ 舊版條款：濃度上限、產品類型 (legacy clauses: limits, product types)
                     │  .github/workflows/deploy.yml (Next.js static export + data copy)
                     ▼
                  GitHub Pages
```

- **前端 Frontend**：Next.js 14 靜態匯出（`app/`），`basePath` 為 `/AILAWFORBEAUTY`。合規邏輯在 `app/src/lib/complianceChecker.ts`。
- **擷取 Extraction**：`scripts/extractors/<j>_extractor.py`（pdfplumber），每個市場一個擷取器。
- **上傳 API Upload API（選用 Optional）**：`api/upload-regulation.js`，部署於 Vercel；需要 `UPLOAD_TOKEN`，見 `docs/REGULATION_FILE_UPLOAD.md`。

## 快速開始 Quick Start

### 前端開發 Frontend Development

```bash
cd app
npm ci
npm run dev        # http://localhost:3000/AILAWFORBEAUTY/
```

### 更新法規資料 Update regulation data

```bash
pip install -r scripts/requirements.txt

# 1. 把官方 PDF 放到 data/raw/<J>/（J = EU, JP, CN, CA, ASEAN）
# 2. 擷取 Extract
python scripts/extract_regulations_from_pdfs.py --jurisdictions CN EU
# 3. 轉成前端格式並同步到 data/parsed 與 app/public Convert and sync
python scripts/convert_extracted_to_parsed.py --jurisdictions CN EU --sync
```

也可在 [Actions](../../actions) 手動執行 `Extract PDF Regulations` 工作流程。

The `Extract PDF Regulations` workflow can also be run manually from the Actions page.

### 成分表格式 Ingredient list format

```
排序,INCI NAME,CAS.No.,%,Function
1,AQUA,7732-18-5,,SOLVENT
2,SALICYLIC ACID,69-72-7,2,EXFOLIANT
```

必要欄位 `INCI NAME`；`CAS.No.` 可大幅提高命中率（官方清單條目多為描述語句）；`%` 留空則需要濃度的條目會回報 `insufficient_info`。

`INCI NAME` is required; `CAS.No.` greatly improves matching (official entries are often descriptive phrases); a blank `%` makes limit-bearing entries report `insufficient_info`.

## 專案結構 Project Structure

```
.
├── app/                        # Next.js 前端 (static export)
│   └── src/
│       ├── components/         # UploadSection, ComplianceMatrix, RegulationsBrowser, ...
│       └── lib/                # complianceChecker.ts, dataFetcher.ts, basePath.ts
├── api/                        # Vercel serverless functions (upload-regulation, parsed-tables)
├── scripts/
│   ├── extractors/             # PDF 擷取器 (per jurisdiction)
│   ├── extract_regulations_from_pdfs.py
│   ├── convert_extracted_to_parsed.py
│   ├── process_uploaded_file.py
│   ├── parsers/                # V2 多表解析器 (JSON input)
│   └── tests/
├── data/
│   ├── raw/                    # 官方 PDF / 上傳檔
│   ├── extracted/              # 擷取中間結果
│   ├── parsed/                 # 前端讀取的六表 JSON
│   └── rules/                  # 舊版條款 (含濃度上限)
├── docs/
└── .github/workflows/          # deploy, extract-pdf-regulations, process-uploaded-regulation, ...
```

## 支援市場 Supported Markets

| 市場 Market | 資料來源 Data Source |
|------------|---------------------|
| 🇪🇺 EU | Regulation (EC) No 1223/2009 Annexes II–VI |
| 🇯🇵 JP | 化粧品基準 Standards for Cosmetics |
| 🇨🇳 CN | 化妝品安全技術規範（2015 年版）表 2-1 至表 7 |
| 🇨🇦 CA | Health Canada Cosmetic Ingredient Hotlist |
| 🌏 ASEAN | ASEAN Cosmetic Directive Annexes |

資料更新由上傳新版官方文件觸發，不是自動排程抓取；各表的版本與擷取時間記錄在 JSON 的 `version` / `generated_at` 欄位。

Updates are driven by uploading a new official document, not by scheduled scraping; each table records its `version` and `generated_at`.

## 資料模型 Data Model

### 解析表格記錄 Parsed table record（`data/parsed/<J>/<table>_latest.json`）

```json
{
  "INCI_Name": "Salicylic acid",
  "CAS_No": "69-72-7",
  "CN_Name": "水杨酸",
  "Status": "RESTRICTED",
  "Table_Type": "restricted",
  "Max_Conc_Percent": 3.0,
  "Conditions": "Rinse-off hair products 3 %; other products 2 %",
  "Legal_Basis": "Annex III"
}
```

`table` ∈ `prohibited | restricted | preservatives | uv_filters | colorants`。

### 舊版條款 Legacy clause（`data/rules/<J>/latest.json`）

```json
{
  "ingredient_ref": "Salicylic Acid",
  "cas": "69-72-7",
  "category": "restricted",
  "conditions": { "max_pct": 3.0, "product_type": ["rinse-off"] },
  "source_ref": "Annex III"
}
```

## 效能 Performance

實測（Node 環境、規則載入後）：1,000 條成分 × 5 個市場約 10 ms；規則以名稱／CAS 索引，查詢 O(1)。

Measured (Node, after rules are loaded): 1,000 ingredients × 5 markets in about 10 ms; rules are indexed by name and CAS for O(1) lookup.

## 隱私與安全 Privacy & Security

- ✅ 成分比對在瀏覽器端完成，成分表不會上傳到任何伺服器 (Ingredient lists are processed in the browser and never uploaded)
- ✅ 不蒐集使用者行為紀錄 (No analytics or tracking)
- ✅ 法規文件上傳 API 需要授權碼，且只接受明確設定的目標分支 (The regulation upload API requires a token and an explicitly configured target branch)

## 授權 License

MIT License

## 聯絡方式 Contact

如有問題或建議，請開啟 [Issue](../../issues)。

For questions or suggestions, please open an [Issue](../../issues).
