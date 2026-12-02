# TubeGet - YouTube動画ダウンローダーサイト一式

YouTube動画のURLを貼ると、MP4（360p/480p/720p/1080p）またはMP3（128kbps/320kbps）で保存できるダウンローダーサイトのデプロイ用パッケージです。自分のVPS＋独自ドメインで公開し、広告で収益化することを想定しています。

## 構成

```
youtube-downloader-site/
├── index.html          # トップページ（ダウンローダーUI＋使い方＋FAQ）
├── privacy.html        # プライバシーポリシー
├── terms.html          # 利用規約（著作権に関する注意書き含む）
├── contact.html        # お問い合わせ案内
├── style.css           # 共通スタイル
├── app.js              # フロントエンドの動作（/api/info, /api/download 呼び出し）
├── README.md           # 本ファイル
└── server/
    ├── app.py                      # FastAPI + yt-dlp バックエンド（静的ファイルも配信）
    ├── requirements.txt
    ├── youtube-downloader.service  # systemd ユニット例
    └── nginx-site.conf.example     # nginx リバースプロキシ設定例
```

## 仕組み

- `GET /api/info?url=` — yt-dlpで動画メタデータ（タイトル、投稿者、長さ、サムネイル）と、選択可能な形式の一覧をJSONで返す
- `GET /api/download?url=&format=` — yt-dlpでファイルを取得（MP4は映像+音声を結合、MP3はffmpegで音声抽出）し、`Content-Disposition: attachment` で返す。一時ファイルは送信後に自動削除
- 許可ドメインはYouTube関連のみ。IP単位の簡易レート制限つき（info: 30回/分、download: 10回/10分）

## デプロイ手順（Ubuntu/Debian VPS想定）

### 1. サーバー準備

```bash
sudo apt update
sudo apt install -y python3 python3-venv ffmpeg nginx certbot python3-certbot-nginx
sudo useradd -r -s /usr/sbin/nologin tubeget   # 専用ユーザー（任意だが推奨）
```

- **ffmpeg は必須**です（MP3抽出とMP4の映像・音声結合に使用）。

### 2. 配置とPython環境

```bash
sudo mkdir -p /opt/tubeget
# このフォルダ一式を /opt/tubeget にコピー（scp/rsync等）
sudo cp -r youtube-downloader-site/* /opt/tubeget/
cd /opt/tubeget
python3 -m venv venv
./venv/bin/pip install -U pip
./venv/bin/pip install -r server/requirements.txt
sudo chown -R tubeget:tubeget /opt/tubeget
```

### 3. systemdで常駐

```bash
sudo cp server/youtube-downloader.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now youtube-downloader
sudo systemctl status youtube-downloader   # active (running) を確認
curl http://127.0.0.1:8000/api/health      # {"status":"ok"} が返ればOK
```

### 4. nginx＋ドメイン＋HTTPS

1. ドメインのDNS（Aレコード）をVPSのIPに向ける
2. `server/nginx-site.conf.example` の `example.com` を自分のドメインに書き換え、`/etc/nginx/sites-available/tubeget` に配置して有効化

```bash
sudo ln -s /etc/nginx/sites-available/tubeget /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
```

3. Let's EncryptでHTTPS化

```bash
sudo certbot --nginx -d example.com -d www.example.com
```

4. `https://自分のドメイン/` にアクセスして動作確認

### 5. ファイアウォール

```bash
sudo ufw allow 'Nginx Full'
sudo ufw enable
```

8000番ポートは外部に開けないこと（nginx経由の127.0.0.1のみ）。

## 運用上の注意（重要）

- **yt-dlpの定期更新が生命線です。** YouTube側の仕様変更で突然動かなくなります。月1回程度、次を実行してください：
  ```bash
  /opt/tubeget/venv/bin/pip install -U yt-dlp && sudo systemctl restart youtube-downloader
  ```
  cronで自動化する場合は `@monthly` で十分です。
- **YouTube側のブロック対策には限界があります。** データセンターIPからのアクセスはbot判定されやすく、時期によっては「Sign in to confirm you're not a bot」エラーで全滅します。回避策としてCookie利用やPO Tokenといった手法が議論されていますが、いずれも公式に認められた方法ではなく、安定運用の保証はありません。個人〜小規模トラフィック前提のツールと割り切ってください。
- **ディスクと帯域：** 変換は一時ファイル経由です。同時ダウンロード数が増えるとディスクI/Oと転送量が膨らみます。VPSの転送量上限（従量課金）に注意してください。アプリ側で3GiBのファイルサイズ上限を設けています。
- **レート制限：** アプリ内の制限はプロセス単位の簡易実装です。ワーカーを増やす場合はnginx側の `limit_req`（設定例に含む）を併用してください。
- **法的注意：** ダウンローダーの運営自体と、利用者による著作物のダウンロードは法域によって扱いが異なります。少なくとも、利用規約で「権利を持つコンテンツのみ」と明示し、権利者からの申告窓口（contact.html）を用意してあります。サイトの内容を変える場合はこの2点を維持してください。

## 広告と収益化について

### 本命：Adsterra（ダウンローダー系サイトの定番ネットワーク）

方針決定（2026-12-02）：AdSenseではなく、ダウンローダー系サイトが実際に使っているネットワークを使う。

- 流れ：サイトを公開 → Adsterraでパブリッシャー登録 → サイトを登録して承認（通常数分）→ 広告コードを発行 → `index.html` の指定位置に貼る。
  - `<head>` のコメント位置：Popunder / Social Bar のコード
  - 広告スロット1（ヒーロー直下）・スロット2（FAQ直前）：バナー広告（728×90等）のコード
- 特徴：アクセス数の最低条件なし、承認が速い、最低支払額 $5（Paxum／WebMoney。PayPalは$25〜）。広告の形式はポップアンダーやSocial Barが中心で、単価と広告品質はAdSenseより落ちるのが一般的。アダルト広告の有無は登録時に選択できる（オフ推奨）。
- 注意：サイト登録はドメイン単位の審査。無料サブドメイン（○○.onrender.com）が通らない場合は、独自ドメイン（年¥1,500前後）を取得して登録し直す。
- 予備：Monetag（旧PropellerAdsのパブリッシャー部門。ポップアンダー中心、最低支払額 $5／PayPal）、PopAds（ポップアンダー専業）。

### Google AdSense（採用しない）

- ダウンローダー系サイトはAdSenseの審査で落とされる可能性が高い。Googleのポリシーでは「著作権侵害を助長するコンテンツ」が禁止されており、動画ダウンローダーはこのカテゴリで否認されるケースが多く報告されている。

## ローカルでの動作確認

```bash
cd youtube-downloader-site
python3 -m venv venv && ./venv/bin/pip install -r server/requirements.txt
./venv/bin/uvicorn app:app --app-dir server --host 127.0.0.1 --port 8000
# ブラウザで http://127.0.0.1:8000/ を開く（ffmpeg が PATH に必要）
```

## ライセンス・商標

- 本パッケージのコードは自由に改変・利用して構いません。
- 「YouTube」はGoogle LLCの商標です。本サイトはYouTube LLC / Google LLCとは無関係です。
- yt-dlp、FastAPIは各プロジェクトのライセンスに従います。
