# Nightwatch — 公民觀天器材網站（skeleton）

**[繁體中文](README.md) | [English](README.en.md)**

夜空觀測器材的 affiliate 網站：望遠鏡、雙筒望遠鏡、star tracker、配件。
定位：**公民觀天（citizen skywatch）**，為想親眼觀看夜空、並記錄所見的人
提供器材（「自己睇返轉頭」），受眾由 realufo.org 導流而來。

**狀態：已上線，<https://watchthenight.com/>。** 新產品及新 guide 須先經
Hector 批准方可 merge：`main` 上所有內容均會發佈。

## 快速開始

```bash
python3 build.py                    # 產生 dist/
AMAZON_TAG=yourtag-20 python3 build.py
python3 build.py --dump-sql         # 供 D1 gear_picks table 使用的 INSERT
```

## 發佈

修改 `src/` 或 `build.py`，push 至 `main` 即可。排程 job 隨即於乾淨 clone 執行
`bin/publish.sh`：更新當晚夜空資料、重建整個 `dist/`、執行測試並 push，
再由 Cloudflare Pages deploy。每日 Denver 午夜後亦會自動執行一次。
切勿以其他 generator 副本修改或 push `dist/`：下次執行即以本 repo 的 build 取代。

## 目錄結構

- `src/site.json` — 品牌、tagline、分類、domain（**均為 placeholder，上線前須改名**）
- `src/products.json` — 產品 manifest：build 時的 source of truth
- `src/style.css` — 深色夜空主題，mobile-first
- `src/vendor/scroll-reveal-nav/` — `@dawn-studio/scroll-reveal-nav` 0.1.1（npm 原檔，勿手改）：header 隨捲動離開，向上捲即重現
- `src/indexnow.key` — 首次 build 時產生（每個 host 各有一條 key）
- `build.py` — static generator
- `dist/` — 自動產生：index、about、4 個分類頁、6 個產品頁、
  `sitemap.xml`、`robots.txt`、`llms.txt`、`feed.xml`、`<key>.txt`
- `db/migrations/0001_gear_picks.sql` — D1 affiliate table（沿用 realufo `0040_affiliate.sql` 做法）

## 新增產品

在 `src/products.json` 加入一個 entry：

```json
{
  "slug": "brand-model",
  "name": "Brand Model",
  "category": "telescopes",
  "tagline": "One-line hook.",
  "blurb": "2–3 sentences, citizen-skywatch angle.",
  "price_usd": 500,
  "pros": ["..."], "cons": ["..."],
  "specs": {"Aperture": "130 mm"},
  "amazon_query": "Brand Model telescope",
  "retailers": [
    {"name": "High Point Scientific", "url": "TODO: affiliate deep link", "note": "..."},
    {"name": "Amazon", "url": "AMAZON", "note": "..."}
  ]
}
```

- `"url": "AMAZON"` → 帶有 `AMAZON_TAG` 的 Amazon 搜尋 URL（realufo 做法）。
- `"url": "TODO: ..."` → 顯示「Link coming soon」placeholder 按鈕。
- 價格以「around $X」形式顯示，屬約略市價，絕非即時報價。

## Affiliate program 清單（上線前完成）

1. **Amazon Associates** — 設定 `AMAZON_TAG`（現為 `yourtag-20` placeholder）。
   注意：電子產品／相機佣金約 2–3%，cookie 為 24h；宜作後備，不宜作主力。
2. **High Point Scientific** — 申請其 affiliate program；將 `TODO:` URL
   換成 deep link（佣金高於 Amazon）。
3. **Orion Telescopes**（經 CJ/Pepperjam/AvantLink，1–8%，90 日 cookie）。
4. **Levenhuk**（20%，90 日 cookie）/ **Adorama** / **B&H**，視乎適用情況。
5. 重新執行 `build.py --dump-sql`，經 Cloudflare dashboard 將
   `0001_gear_picks.sql` 及 seed INSERT 套用至 D1（在 dashboard 貼上執行；此 VM 上 API 無法使用）。

## 上線首日 SEO 清單（全部由 build.py 產生）

- [x] `sitemap.xml` + `robots.txt`
- [x] `llms.txt`（AI 時代的 discoverability）
- [x] `feed.xml`（RSS）
- [x] IndexNow key 檔案（`<key>.txt`）— deploy 後以 curl 提交新 URL
- [x] 每個產品的 JSON-LD `Product` + `Offer` schema
- [x] Canonical URL、OG tags、FTC affiliate 披露（footer + about）

## 上線之前（由 Hector 決定）

- [ ] 選定最終品牌名稱及 domain（於 `src/site.json` 替換）
- [ ] 聯絡電郵（現為 `hello@watchthenight.com`）
- [ ] realufo.org → 新網站的導流連結（banner／「親自觀測」section）
- [ ] 向 Google Search Console 提交 sitemap，並提交 IndexNow
- [ ] PUBLISH RULE：任何內容上線前，須經 Hector 明確批准

## 聯絡

- 網站：https://watchthenight.com
- hello@watchthenight.com

## 授權

本軟件以 PolyForm Noncommercial License 1.0.0 授權，詳見 [LICENSE](LICENSE)。

如將本軟件用於商業或業務用途，須事先取得 Dawn Studio 書面確認。
