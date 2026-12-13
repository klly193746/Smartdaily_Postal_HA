# Smartdaily\_Postal\_HA（智生活）



### 將今網智生活的包裹領取狀態與社區公告串接到 Home Assistant 的工具

## 🙏 特別感謝（Special Thanks）

本專案 Fork 自 **[@andyching168](https://github.com/andyching168)** 所開發的 [andyching168/Smartdaily_Postal_HA](https://github.com/andyching168/Smartdaily_Postal_HA)。  
非常感謝原作者逆向研究智生活 API 並打造這麼實用的開源整合工具，本分支僅在此基礎上擴充原生社區公告與廣告過濾功能。

## 安裝

### 前提條件

- Home Assistant 安裝。
- HACS (Home Assistant Community Store) / Marketplace 安裝。

### 取得 DeviceSn (也就是裝置識別)

為了使用這個組件，你需要取得 DeviceSn。  
別擔心，這非常好取得，可依照以下步驟：

1. 在智生活 APP 首頁，點擊右上角的「條碼」（也就是領取包裹時給管理員掃描的頁面）
2. 將此頁面截圖
3. 到[條碼掃瞄網站](https://online-barcode-reader.inliteresearch.com/)，將截圖上傳到網站辨識。
4. 複製辨識出來的字串（也就是 `DeviceSn(或DeviceCode)` 的值）。

### 通過 HACS 安裝

1. 在 HACS 中，選擇「Integrations」。
2. 點擊右上角的選單按鈕，選擇 `Custom repositories`，將此 repo 貼上，類型選擇 `Integration`。
3. 搜索「**智生活**」並安裝。

### 配置 Home Assistant

1. 重新啟動您的 Home Assistant。
2. 在 Home Assistant 的「設定」>「裝置與服務」頁面上，點擊「新增整合」。
3. 搜索「**智生活**」並選擇它。
4. 在出現的視窗中，輸入先前辨識出來的 `DeviceSn(或DeviceCode)` 值。
5. 點擊「提交」，並選擇自己的社區，完成設置。

## 使用

完成安裝和配置後，整合會自動建立以下感測器（無需額外修改 `configuration.yaml`）：

- **包裹追蹤**（每 **15 分鐘**自動更新）：
  - `My Package Tracker`：顯示最新包裹狀態（未領取／已取件）與待領取數量。
  - `包裹 1` ~ `包裹 4`：個別顯示最多 4 筆未領取包裹詳情。
  - `SmartDaily Postal Image`：顯示最新包裹照片。
- **社區公告**（每 **15 分鐘**自動更新）：
  - 自動抓取最新社區公告標題（狀態）、內文（`content`）、發布／結束日期與附件連結（`attachments`）。
  - 內建自動過濾智生活平台與商業廣告，僅保留社區本身發布的公告。
- **⚙️ 整合選項設定**：
  - 在 Home Assistant 的「設定 → 裝置與服務 → 智生活」點選 **⚙️ 齒輪**，即可隨時調整包裹 Slot 數量（0～20）、包裹與公告更新頻率、是否過濾平台廣告及自訂排除關鍵字（儲存後會自動套用，無需重啟 HA）。

> 💡 若需要使用獨立指令行腳本查詢**寄放物品**、**退貨包裹**或**社區公告**，`collection/` 資料夾內的 `collection_fetch.py`、`return_postal_fetch.py` 與 `bulletin_fetch.py` 仍保留於專案中供進階參考。

## 🔐 給今網的 APP 改善建議

針對目前條碼作為身分驗證憑證（DeviceSn）設計風險，以下為不需修改後端 API 的 UX 層改善提案：

- 條碼顯示前，**推薦使用者啟用 Face ID / 指紋驗證**
- App 預設**禁止螢幕截圖與錄影**（保留使用者手動開啟權限）
- 條碼畫面**加入警語提醒**（例如「此條碼具實際查詢權限，請勿隨意截圖或轉傳」）

上述機制能有效抑制條碼外洩的實務風險，**主要是因現有條碼具過大授權權限（可查詢個資與包裹紀錄）所致。**


## 📜 授權 License

本專案採用 [MIT License](LICENSE) 授權，詳情請見 LICENSE 檔案。

## ⚠️ 免責聲明 Disclaimer

本工具為非官方開發，僅供學術研究與個人自動化用途。  
使用本專案所造成之任何資料損失、帳號問題或法律糾紛，開發者不負任何責任。  
若官方對 API 做出限制或變更，本工具功能亦可能失效。

本專案無與今網智生活有任何關聯或合作。
