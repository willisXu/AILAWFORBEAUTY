# 法規文件上傳功能 Regulation File Upload Feature

## 概述 Overview

本系統已升級為支援直接上傳法規文件進行解析，無需依賴自動爬蟲。此功能允許用戶手動上傳 PDF、JSON 或 HTML 格式的法規文件，系統將自動解析並更新法規數據庫。

This system has been upgraded to support direct regulation file upload and parsing, without relying on automatic scrapers. This feature allows users to manually upload PDF, JSON, or HTML regulation files, which the system will automatically parse and update the regulation database.

## 功能特點 Features

- ✅ 支援多種文件格式：PDF, JSON, HTML
- ✅ 支援所有法規辖區：EU, ASEAN, CN, JP, CA
- ✅ 對於 EU 和 ASEAN 支援選擇附錄 (Annex II-VI)
- ✅ 自動版本控制
- ✅ 完整的錯誤處理和狀態反饋
- ✅ 處理完成後自動提交到 GitHub
- ✅ 支援並發處理多個文件

## 使用方法 How to Use

### 1. 前端上傳 Frontend Upload

1. 訪問應用的 "法規更新中心" (Regulation Update Center)
2. 點擊 "上傳文件" (Upload File) 標籤
3. 選擇法規辖區 (Jurisdiction)
4. 選擇文件類型 (File Type)
5. 對於 EU/ASEAN，選擇附錄編號 (可選)
6. 輸入版本標識 (可選，留空則使用時間戳)
7. 選擇要上傳的文件
8. 點擊 "上傳並處理" (Upload & Process)

### 2. 處理流程 Processing Flow

```
用戶上傳文件
    ↓
API 接收文件 (/api/upload-regulation)
    ↓
文件上傳到 GitHub (data/raw/[jurisdiction]/uploads/)
    ↓
觸發 GitHub Actions 工作流 (process-uploaded-regulation.yml)
    ↓
Python 腳本處理文件 (process_uploaded_file.py)
    ↓
解析並生成規則 (使用對應的 parser)
    ↓
保存結果到 GitHub (data/rules/[jurisdiction]/)
    ↓
自動提交更改
```

### 3. 命令行使用 Command Line Usage

您也可以直接使用命令行處理已上傳的文件：

```bash
cd scripts

# 處理 PDF 文件
python process_uploaded_file.py path/to/file.pdf EU --type pdf --annex II

# 處理 JSON 文件
python process_uploaded_file.py path/to/file.json CN --type json

# 指定版本並輸出結果
python process_uploaded_file.py path/to/file.pdf ASEAN \
  --type pdf \
  --annex III \
  --version 2024-12 \
  --output result.json
```

## 文件格式要求 File Format Requirements

### PDF 文件 PDF Files

- 應包含表格數據
- 系統使用 pdfplumber 提取表格內容
- 建議使用標準化的法規文件格式

### JSON 文件 JSON Files

JSON 文件應遵循以下結構：

```json
{
  "jurisdiction": "EU",
  "version": "2024-12",
  "metadata": {
    "source": "Official Source",
    "published_at": "2024-12-06",
    "effective_date": "2024-12-06",
    "regulation": "Regulation Name"
  },
  "raw_data": {
    "annexes": {
      "annex_ii": {
        "ingredients": [
          {
            "ingredient_name": "Ingredient Name",
            "inci_name": "INCI Name",
            "cas_no": "CAS Number",
            "conditions": "Conditions",
            "rationale": "Rationale"
          }
        ]
      }
    }
  }
}
```

### HTML 文件 HTML Files

- 應包含結構化的表格數據
- 系統將提取表格並解析內容

## API 端點 API Endpoints

### POST /api/upload-regulation

上傳法規文件

> **部署注意 Deployment note:** 此端點為 Vercel Serverless Function（`api/upload-regulation.js`）。
> GitHub Pages 為純靜態站點，**無法**提供此 API；若前端部署於 GitHub Pages，請在
> `app/src/config/api.ts` 的 `API_CONFIG.UPLOAD_ENDPOINT` 填入 Vercel 部署的完整 URL
> （例如 `https://your-project.vercel.app/api/upload-regulation`）。留空時前端會呼叫同源 `/api/upload-regulation`。
>
> This endpoint is a Vercel Serverless Function. GitHub Pages is static and cannot serve it; when the
> frontend is hosted on GitHub Pages, set `API_CONFIG.UPLOAD_ENDPOINT` in `app/src/config/api.ts` to the
> full URL of your Vercel deployment. When left empty, the frontend calls the same-origin `/api/upload-regulation`.

**請求參數 Request Parameters:**

- `file` (File, required): 要上傳的文件
- `jurisdiction` (String, required): 法規辖區 (EU, JP, CN, CA, ASEAN)
- `fileType` (String, optional): 文件類型 (pdf, json, html), 默認: pdf
- `annex` (String, optional): 附錄編號 (for EU/ASEAN)
- `version` (String, optional): 版本標識

**響應 Response:**

```json
{
  "success": true,
  "message": "File uploaded and processing triggered",
  "data": {
    "jurisdiction": "EU",
    "filename": "20241206120000_II.pdf",
    "file_path": "data/raw/EU/uploads/20241206120000_II.pdf",
    "timestamp": "20241206120000"
  }
}
```

## 目錄結構 Directory Structure

```
data/
├── raw/
│   └── [jurisdiction]/
│       └── uploads/          # 上傳的原始文件
│           ├── [timestamp]_[annex].pdf
│           └── [timestamp]_[annex].json
└── rules/
    └── [jurisdiction]/
        ├── [version].json    # 版本化的規則
        └── latest.json       # 最新規則
```

## GitHub Actions 工作流 GitHub Actions Workflow

### process-uploaded-regulation.yml

此工作流處理上傳的法規文件：

**觸發方式 Triggered by:**
- workflow_dispatch (手動觸發或 API 調用)

**輸入參數 Inputs:**
- `jurisdiction`: 法規辖區
- `file_type`: 文件類型
- `annex`: 附錄編號 (可選)
- `version`: 版本標識 (可選)
- `file_path`: 文件在倉庫中的路徑

**執行步驟 Steps:**
1. 檢出倉庫
2. 設置 Python 環境
3. 安裝依賴
4. 運行處理腳本
5. 讀取處理結果
6. 提交更改
7. 生成摘要
8. 失敗時創建 Issue

## 解析器 Parsers

系統使用以下 V2 解析器處理不同辖區的法規（基於多表架構）：

- **EU**: `EUParserV2` - 處理 EU Regulation (EC) No 1223/2009
- **ASEAN**: `ASEANParserV2` - 處理 ASEAN Cosmetic Directive
- **CN**: `CNParserV2` - 處理中國化妝品安全技術規範
- **JP**: `JPParserV2` - 處理日本化妝品基準
- **CA**: `CAParserV2` - 處理加拿大 Cosmetic Ingredient Hotlist

每個解析器都繼承自 `BaseParserV2`，並實現特定於辖區的解析邏輯。V2 解析器支持多表架構（Prohibited, Restricted, Preservatives, UV_Filters, Colorants, Whitelist）。

## 錯誤處理 Error Handling

系統提供完整的錯誤處理：

- 文件驗證失敗
- 解析錯誤
- GitHub API 錯誤
- 處理超時 (20 分鐘)

錯誤信息將顯示在前端，並在 GitHub Actions 中創建 Issue。

## 環境變量 Environment Variables

在 Vercel 專案設定中配置以下環境變量（不要寫進倉庫；`vercel.json` 不再引用 `@secret`）：

```bash
# GitHub Personal Access Token (需要 contents 與 actions 的寫入權限)
GITHUB_TOKEN=your_github_token

# 上傳授權碼（必填）。前端以 x-upload-token 標頭送出；未設定時 API 回 503，不符時回 401
UPLOAD_TOKEN=a-long-random-secret

# 提交與觸發工作流的分支（必填其一）。未設定時使用 Vercel 的 VERCEL_GIT_COMMIT_REF
# （本次部署所建置的分支）；兩者皆無時 API 回 503，不會回退到倉庫預設分支
GITHUB_BRANCH=claude/knowledge-base-onedrive-01GxfSqHywkuYBxiFwVUxszS

# 允許跨網域呼叫的站點來源（可選，逗號分隔；預設 https://willisxu.github.io）
UPLOAD_ALLOWED_ORIGINS=https://willisxu.github.io
```

> 此 API 會以 `GITHUB_TOKEN` 直接提交檔案到倉庫並觸發工作流，因此必須以 `UPLOAD_TOKEN` 保護。
> 分支刻意不回退到倉庫預設分支：預設分支可能落後、且其工作流版本可能與部署的 API 不一致。
> The API commits straight into the repository with `GITHUB_TOKEN`, so it is closed until `UPLOAD_TOKEN`
> is set. It deliberately does not fall back to the repository default branch, which may be stale and carry
> a different workflow version than the deployed API.

## 注意事項 Notes

1. **文件大小限制**: 應用層限制為 50MB（前端與 API 皆會驗證）。**但 Vercel Serverless Function 的請求主體上限為 4.5MB**，超過時 API 會回傳 HTTP 413；更大的檔案請直接提交到 `data/raw/<jurisdiction>/uploads/` 後手動觸發工作流。
   Application-level limit is 50MB, but Vercel Serverless Functions cap the request body at 4.5MB (HTTP 413 above that). For larger files, commit them to `data/raw/<jurisdiction>/uploads/` and trigger the workflow manually.
2. **處理時間**: 通常需要 1-3 分鐘
3. **並發限制**: GitHub Actions 有並發限制
4. **版本控制**: 系統自動為每次上傳創建版本
5. **數據驗證**: 上傳前請確保文件格式正確

## 疑難排解 Troubleshooting

### 上傳失敗

- 檢查文件大小是否超過限制
- 確認文件格式是否正確
- 檢查網絡連接

### 處理失敗

- 查看 GitHub Actions 日誌
- 檢查文件內容是否符合格式要求
- 確認解析器是否支援該文件格式

### 結果未顯示

- 等待 2-3 分鐘後刷新頁面
- 檢查 GitHub Actions 是否完成
- 查看是否有錯誤 Issue 創建

## 相關文件 Related Files

- `scripts/process_uploaded_file.py` - 文件處理腳本
- `api/upload-regulation.js` - API 端點
- `app/src/components/RegulationFileUpload.tsx` - 前端上傳組件
- `.github/workflows/process-uploaded-regulation.yml` - GitHub Actions 工作流
- `scripts/parsers/` - 解析器目錄

## 未來改進 Future Improvements

- [ ] 支援批量上傳
- [ ] 添加文件預覽功能
- [ ] 實時處理進度顯示
- [ ] 支援更多文件格式
- [ ] 添加文件校驗功能
- [ ] 支援增量更新
- [ ] 添加回滾功能

## 支援 Support

如有問題或建議，請在 GitHub Issues 中提出。

For questions or suggestions, please create a GitHub Issue.
