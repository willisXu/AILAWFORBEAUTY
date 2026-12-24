# 跨國化妝品法規自動稽核與成分風險比對系統

Cross-Border Cosmetics Regulation Compliance Audit System

## 概述 Overview

以各國官方法規文件（PDF）為來源的化妝品成分合規檢查系統，支援 EU / JP / CN / CA / ASEAN 市場。
成分比對完全在瀏覽器端完成。

Ingredient compliance checking for EU / JP / CN / CA / ASEAN, sourced from the official regulation documents (PDF).
All ingredient matching runs in the browser.

線上站點 Live site: <https://willisxu.github.io/AILAWFORBEAUTY/>

## 功能特點 Features

- ✅ 成分表（CSV / Excel）上傳與即時合規比對，依 INCI 名稱、別名與 CAS 號比對 (Ingredient upload and real-time check by INCI name, aliases and CAS number)
- ✅ 多市場合規矩陣，可匯出 CSV / PDF (Multi-market compliance matrix with CSV / PDF export)
- ✅ 法規瀏覽：各市場的禁用／限用／准用防腐劑／防曬劑／著色劑清單 (Regulations Browser: prohibited / restricted / preservatives / UV filters / colorants per market)
- ✅ 跨市場比較 (Cross-market comparison)
- ✅ 官方 PDF 擷取管線，結果版本化並提交到倉庫 (PDF extraction pipeline with versioned, committed output)
- ✅ PDF 匯出內嵌 Noto Sans TC 子集，中文與希臘字母正確顯示 (PDF export embeds a Noto Sans TC subset so Chinese and Greek letters render correctly)
- ✅ CI 守門：型別檢查、單元測試、生產依賴稽核、瀏覽器端對端測試與 Python 測試通過後才部署 (CI gate: type check, unit tests, production dependency audit, browser end-to-end tests and Python tests must pass before deploy)
- ✅ 瀏覽器端處理，成分表不離開使用者裝置 (Browser-side processing; ingredient lists never leave the device)

## 合規判定 Compliance verdicts

| 狀態 Status | 意義 Meaning |
|---|---|
| `banned` | 成分列於禁用清單 Listed as prohibited |
| `non_compliant` | 濃度超過上限或產品類型不允許 Exceeds the concentration limit or product type not allowed |
| `restricted_compliant` | 列於限用清單且符合已知條件 Restricted and within the known conditions |
| `compliant` | 列於准用清單且符合上限 Permitted and within the limit |
| `not_listed` | 未列於這個市場的任何清單，**不等於合規**：官方清單的寫法可能和成分表不同，或名稱填錯，請核對名稱與 CAS 號 Not on any list for this market, which is **not a pass**: the official text may name the substance differently, or the name may be misspelt — verify the name and CAS number |
| `insufficient_info` | 缺少濃度、資料庫無上限資料、限量依產品類型而異且濃度介於最嚴與最寬值之間、或法規資料無法載入——**需人工核對** Missing concentration, no limit data, a product-type-dependent limit with the concentration between the strictest and the most permissive case, or rules could not be loaded — **verify manually** |

系統不會把「缺少資訊」判成「合規」：空白濃度、准用／限用清單中沒有濃度上限的條目、以及載入失敗的市場，一律回報 `insufficient_info`；查不到的成分回報 `not_listed`。中國另有《已使用化妝品原料目錄》，資料庫尚未收錄，需另外確認。

The checker never turns missing information into a pass: blank concentrations, list entries without a limit in the database, and markets whose rule files failed to load are all reported as `insufficient_info`, and ingredients no list mentions as `not_listed`. China's inventory of used cosmetic ingredients (IECIC) is not in the database and has to be checked separately.

官方清單常把通用名寫在化學名後面的括號裡，例如中國禁用清單的 `1,4-Dihydroxybenzene (Hydroquinone)`。轉換時括號內外的名稱都會存成別名，用 INCI 名就能查到（規則見 `scripts/convert_extracted_to_parsed.py`）。

Official lists often print the common name in brackets after the chemical name, such as `1,4-Dihydroxybenzene (Hydroquinone)` in China's prohibited list. The converter stores both as aliases, so the INCI name finds the entry (rules in `scripts/convert_extracted_to_parsed.py`).

### 依產品類型而異的限量 Limits that differ by product type

官方清單常為同一成分列出多個限量（例如 EU Annex V 苯甲酸：沖洗式 2.5%、口腔 1.7%、駐留式 0.5%）。資料表以 `Max_Conc_Percent` 記錄上限（最寬鬆的情況），以 `Min_Conc_Percent` 記錄最嚴格的情況：

- 濃度高於上限 → `non_compliant`（任何產品類型都不允許）
- 濃度不高於最嚴格值 → `compliant` / `restricted_compliant`
- 介於兩者之間 → `insufficient_info`（`verify_product_type_limit`），並顯示各情況的條文供人工核對

Official lists often give several limits for one substance (EU Annex V benzoic acid: 2.5 % rinse-off, 1.7 % oral, 0.5 % leave-on). Tables store the ceiling in `Max_Conc_Percent` and the strictest case in `Min_Conc_Percent`: above the ceiling → `non_compliant`; at or below the strictest case → compliant; in between → `insufficient_info` (`verify_product_type_limit`) with the per-case text shown for review. A product type in which the substance is not permitted at all (JP 附表、CA Hotlist 的 "Not permitted in …") makes the floor 0 %, so any concentration asks for verification. A limit restated on another basis ("5.4 % as zirconium") or for a mixture total is not a separate case.

`data/rules` 的舊版條款會併入同一物質的解析表列（以 CAS 或名稱對應）：表列的上下限為準，舊版條款只補充產品類型清單、備註與別名。

Legacy clauses in `data/rules` are folded into the parsed row for the same substance (matched by CAS or name): the row's limits govern, the legacy clause only adds a product-type list, notes and names.

### 同時列於兩張表 Listed in two tables

同一成分可能同時列於限用清單（如 EU Annex III）與特定用途的准用清單（如 Annex V 防腐劑）。檢查器會比對兩列：只超過其中一列的限量時，適用哪一列取決於成分用途，回報 `insufficient_info`（`verify_function_limit`）並列出兩列；兩列都超過 → `non_compliant`；都未超過 → 取較嚴格的結果。

A substance can be listed both as restricted (EU Annex III) and as permitted for a specific function (Annex V preservatives). Both rows are evaluated: exceeding only one of them depends on the ingredient's function and is reported as `insufficient_info` (`verify_function_limit`) with both rows; exceeding both → `non_compliant`; otherwise the stricter conditional verdict stands. A jurisdiction's overall status is `insufficient_info` whenever any ingredient still needs verification.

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

- **前端 Frontend**：Next.js 14 靜態匯出（`app/`），`basePath` 為 `/AILAWFORBEAUTY`。合規邏輯在 `app/src/lib/complianceChecker.ts`；jsPDF、字型與 xlsx 皆延遲載入。
- **擷取 Extraction**：`scripts/extractors/<j>_extractor.py`（pdfplumber），每個市場一個擷取器（EU、JP、CN、CA、ASEAN）。
- **測試與 CI Tests and CI**：`app/src/lib/__tests__`（node:test，`npm test`）、`app/e2e`（Playwright，`npm run test:e2e`，驅動實際的靜態匯出：上傳成分表 → 合規矩陣 → CSV／PDF 匯出、法規瀏覽、跨市場比較）與 `scripts/tests`（pytest）。`.github/workflows/ci.yml` 在每次 Pages 部署前執行型別檢查、單元測試、建置、`npm run audit:prod`、端對端測試與 Python 測試；任一失敗即不部署，端對端失敗時上傳 Playwright 報告。
- **資料更新 Data updates**：擷取器與轉換器只在內容改變時改寫輸出檔（時間戳不算變更），排程擷取沒有新資料時不會產生提交；`data/rules/<J>/<版本>.json` 快照供 `generate-diff.yml` 產生版本間差異。
- **上傳 API Upload API（選用 Optional）**：`api/upload-regulation.js`，部署於 Vercel；需要 `UPLOAD_TOKEN`，見 `docs/REGULATION_FILE_UPLOAD.md`。

## 快速開始 Quick Start

### 前端開發 Frontend Development

```bash
cd app
npm ci
npm run dev           # http://localhost:3000/AILAWFORBEAUTY/
npm test              # 合規檢查器單元測試 checker unit tests
npm run audit:prod    # 生產依賴稽核 production dependency audit
npm run build && npm run test:e2e   # 瀏覽器端對端測試（需先建置；本機需 Playwright 的 Chromium）
```

端對端測試在本機需要與 `@playwright/test` 版本相符的 Chromium：執行一次 `npx playwright install chromium`，或以 `PLAYWRIGHT_BROWSERS_PATH` 指向既有的瀏覽器目錄。報告在 `app/playwright-report/`。

The end-to-end suite needs the Chromium build matching `@playwright/test`: run `npx playwright install chromium` once, or point `PLAYWRIGHT_BROWSERS_PATH` at an existing browser directory. The report lands in `app/playwright-report/`.

`npm audit --omit=dev` 剩下的只有 next@14.2.x 的伺服器端公告（本站為靜態匯出，不執行 Next.js 伺服器），它們列於 `app/audit-allowlist.json`（到期日 2027-06-30）；任何其他 high／critical 公告都會讓 `audit:prod` 與 CI 失敗。

The only remaining `npm audit --omit=dev` findings are server-side Next.js 14.2.x advisories, which do not apply to this static export; they are listed in `app/audit-allowlist.json` (expires 2027-06-30). Any other high/critical advisory fails `audit:prod` and CI.

### 更新法規資料 Update regulation data

```bash
pip install -r scripts/requirements.txt

# 1. 把官方 PDF 放到 data/raw/<J>/（J = EU, JP, CN, CA, ASEAN）
# 2. 擷取 Extract
python scripts/extract_regulations_from_pdfs.py --jurisdictions CN EU ASEAN
# 3. 轉成前端格式並同步到 data/parsed 與 app/public Convert and sync
python scripts/convert_extracted_to_parsed.py --jurisdictions CN EU ASEAN --sync
# 4. 確認結果 Check
cd app && npm test
```

也可在 [Actions](../../actions) 手動執行 `Extract PDF Regulations` 工作流程。

The `Extract PDF Regulations` workflow can also be run manually from the Actions page.

PDF 匯出使用的字型子集（`app/src/lib/fonts/notoSansTC.ts`）涵蓋程式字串與資料檔 `Legal_Basis` 中出現的字元；`npm test` 會檢查每筆資料是否都能印出。若新資料引入新的中文字，請執行 `python app/tools/build-pdf-font.py <NotoSansTC[wght].ttf>` 重建（需 `pip install fonttools brotli` 與 Google Fonts 的 Noto Sans TC 可變字型）。

The PDF font subset covers the characters in the app strings and in the data files' `Legal_Basis`; `npm test` fails if a record cannot be printed. When new data introduces new characters, rebuild it with `python app/tools/build-pdf-font.py <NotoSansTC[wght].ttf>` (needs `pip install fonttools brotli` and the Google Fonts Noto Sans TC variable font).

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
│   ├── src/
│   │   ├── components/         # UploadSection, ComplianceMatrix, RegulationsBrowser, ...
│   │   └── lib/                # complianceChecker.ts, dataFetcher.ts, pdfFont.ts, fonts/, __tests__/
│   ├── tools/                  # build-pdf-font.py (字型子集), audit-gate.mjs (npm run audit:prod)
│   └── audit-allowlist.json    # 已審閱的 Next.js 伺服器端公告
├── api/                        # Vercel serverless functions (upload-regulation, parsed-tables)
├── scripts/
│   ├── extractors/             # PDF 擷取器 (eu, jp, cn, ca, asean)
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
└── .github/workflows/          # ci (test gate), deploy, extract-pdf-regulations, process-uploaded-regulation, ...
```

## 支援市場 Supported Markets

| 市場 Market | 資料來源 Data Source |
|------------|---------------------|
| 🇪🇺 EU | Regulation (EC) No 1223/2009 Annexes II–VI（CosIng 匯出，2024-04-24） |
| 🇯🇵 JP | 化粧品基準 Standards for Cosmetics（附表 1–4） |
| 🇨🇳 CN | 化妝品安全技術規範（2015 年版）表 2-1 至表 7 |
| 🇨🇦 CA | Health Canada Cosmetic Ingredient Hotlist |
| 🌏 ASEAN | ASEAN Cosmetic Directive Annexes II, III, IV, VI, VII（HSA 鏡像，Version 2026-1） |

資料更新由上傳新版官方文件觸發，不是自動排程抓取；各表的版本與擷取時間記錄在 JSON 的 `version` / `generated_at` 欄位。

Updates are driven by uploading a new official document, not by scheduled scraping; each table records its `version` and `generated_at`.

### 比對注意事項 Matching notes

- CN 表 3–7 與 JP 附表不印 CAS 號，只能以名稱比對。CN 以「英文名稱」欄為名（如 `2-Phenoxyethanol`），「INCI 名稱」欄（`Phenoxyethanol`）作為別名；CN 與 EU 的著色劑以 Colour Index 編號（`CI 12085`）為名，通用名（`PIGMENT GREEN 8`）作為別名。
- EU 多名稱條目（`BENZOIC ACID; SODIUM BENZOATE`、對羥基苯甲酸酯群組）的每個名稱都是別名，也可用 CAS 比對。成分表仍建議附 CAS 號。
- ASEAN 2026-1 版 Homosalate（Annex VII）上限為 7.34%；Annex III 第二部分（暫准物質）在該 PDF 中沒有表格。
- CN tables 3–7 and the JP appendices print no CAS numbers, so they match by name only. CN rows are named by the English-name column (`2-Phenoxyethanol`) with the INCI column (`Phenoxyethanol`) as an alias; CN and EU colorants are named by Colour Index number (`CI 12085`) with the generic name (`PIGMENT GREEN 8`) as an alias.
- Every name of an EU multi-name row (`BENZOIC ACID; SODIUM BENZOATE`, paraben groups) is an alias; CAS numbers still match and remain the safest key.
- In ACD 2026-1 the Homosalate (Annex VII) limit is 7.34 %; Annex III Part 2 (provisionally allowed substances) has no table in that PDF.

## 資料模型 Data Model

### 解析表格記錄 Parsed table record（`data/parsed/<J>/<table>_latest.json`）

```json
{
  "INCI_Name": "SALICYLIC ACID",
  "CAS_No": "69-72-7",
  "CN_Name": "",
  "Status": "RESTRICTED",
  "Table_Type": "restricted",
  "Max_Conc_Percent": 3.0,
  "Min_Conc_Percent": 0.5,
  "Conditions": "Maximum concentration: (a) 3.0% (b) 2.0% (c) 0.5% | Other: ...",
  "Legal_Basis": "Annex III - Restricted Substances",
  "Aliases": ["Benzoic acid, 2-hydroxy-"]
}
```

`table` ∈ `prohibited | restricted | preservatives | uv_filters | colorants`。`Max_Conc_Percent` 為上限（最寬鬆情況）；只有限量依產品類型而異時才有 `Min_Conc_Percent`（最嚴格情況）。`Aliases`（選用，最多 20 個）是官方表列為同一物質印出的其他名稱：EU 同一格的多個名稱與化學名、CN 的 INCI 名稱欄與 Colour Index 通用名、ASEAN／CA 的 synonyms；別名比對與 INCI_Name 比對完全等價。

`Max_Conc_Percent` is the ceiling (most permissive case); `Min_Conc_Percent` (strictest case) is present only when the limit differs by product type. `Aliases` (optional, at most 20) are the other names the official row prints for the same substance (EU multi-name cells and chemical names, the CN INCI column and Colour Index generic names, ASEAN/CA synonyms); a match through an alias is the same match as through `INCI_Name`.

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
