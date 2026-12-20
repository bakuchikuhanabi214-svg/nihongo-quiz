# にほんごクイズ（Cloudflare Workers 版）

- 一人用：レベルを選んで10問
- ルーム対戦：「部屋をつくる」で5けたの番号が出る → 友だちは番号を入れて参加（最大30人）
  - 部屋をつくった人（👑）がレベルを選んでスタート。進行はサーバーが自動で行う
  - 1問ごとに答え合わせとTOP5、最後に表彰台とTOP5
- 画面の言葉はクメール語／日本語を右上で切り替え

## 構成
- worker.js … サーバー（Durable Object の Room が1部屋）
- public/ … 画面（index.html）と問題データ（qdata.js。サーバーと共用）

## 公開（しごトークと同じ）
Cloudflare ダッシュボード → Workers & Pages → 作成 → Git リポジトリをインポート → このリポジトリを選ぶ → デプロイ
→ 設定 → ドメイン で quiz.emojiclash.com などを追加

## ローカルで試す
npm install && npx wrangler dev
