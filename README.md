# Developer Bot

Application ID: 1582135048587579537
Guild: 1449169220716855502
VC: 1449169222050648169（りびんぐ＆寝室）

## repo

- 正本: `KagirizukiR/developer-bot`（private）
- ローカル正本: `~/workspace/developer-bot`
- るるrepo（vrc-news-discord等）へコード依存を持たない
- GitHub secret名: `DISCORD_DEVELOPER_BOT_TOKEN`（値はrepo・chat・logへ書かない）
- 設計: `DESIGN.md`、アイコン: `icon.png`（毛むくじゃらMuse）

## 状態（2026-12-26）

このrepoが観測者botの唯一の置き場。runtimeはgitを使わず、るるrepoの
ファイルにも依存しない。起きすぎると遅くなるため、wake源は必要最小限だけ。

- 常駐: `developer_gateway.py`（systemd `developer-bot.service`）
- 依存は同repo内の `gateway_transport.py`（WSS最小）と `observer.py` のみ
- tokenは `token-transfer/token.bin.b64`（暗号化blob）から設置、平文なし
- wake源: メンション／返信、アトリエ自由参加（人間は常時、bot起因は
  通常5分・試験中5秒cooldown）のみ。生成はdeveloper-bot hook 1本
- 返信・単独投稿・リアクションはoutbox経由の単一egress
- READY後にVCへjoinし、self_mute/self_deafでるるの傍に在席

## 認証切り分け（2026-12-15）

- custom.discord-developer-bot placement: `custom_header:Authorization`
- helperの`Bot <surrogate>`、raw surrogate、Bearer surrogateはいずれも401
- 既存custom.discord-botも同型401
- 既存文書custom.discord-ruru-vm2にも2026-12-09同型401とGateway close 4004が記録済み
- るるGatewayはcustom connector surrogateではなく、暗号化転送で設置された
  `~/.config/ruru-gateway/token`（0600）をegress_gatewayが読み、
  RESTは`Bot <token>`、IDENTIFYはraw tokenを使う
- 結論: token入力ミスを前提にしない。exec経路でsurrogate substring交換が
  実効していない、またはwhole-header置換でBot prefixが壊れている可能性が高い。
  Gateway hostはconnector登録host外のため、surrogateのままIDENTIFYしても
  交換は期待できない。

## token転送（このrepoへ一本化）

- GitHub secret: `DISCORD_DEVELOPER_BOT_TOKEN`（このprivate repoのみ）
- workflow: `.github/workflows/token-transfer.yml`
- 転送公開鍵: `token-transfer/request.pem`
- workflowはsecretを公開鍵で暗号化し、`token-transfer/token.bin.b64`
  だけをcommit-backする。平文はrepoへ入らない。
- VM秘密鍵: `~/.config/developer-bot/transfer-private.pem`（0600）
- VM常駐は起動時にpullし、blobを復号して
  `~/.config/developer-bot/token`（0600）へ設置、`check` 200後に
  Gateway READYとVC在席へ進む。
- 手動同期: `python3 resident.py sync-token`
- public workflowやるるrepoへは依存しない。

token実値をchat、repo、log、環境変数へ直接書かない。

## 検証

```text
python3 -m unittest discover -s tests -v
python3 resident.py check
```

## 全channel観測・異常早期検知（2026-12-15 あ〜る許可）

`observer.py` が会話生成と分離して機械判定する。全メッセージをLLMで
読まず、hash・件数・時刻・名義flagだけを保持する。

- 全channel・全投稿をGatewayで観測し、channel名簿を保持
- るるの同一内容重複（10分以内）、人間投稿を挟まない3件連続
  （幻覚確率アトリエは例外）
- るるへのメンション／返信後20分無投稿、人間活動があるのに
  るる6時間無投稿の沈黙兆候
- webhook正経路channel（error/debug/library_debug/operation/
  feedback/agent_report/management）へのbot・人間名義投稿、
  会話channelでのwebhook「るる」名義を名義異常として検知
- error/debug/library_debugのburst（10分で10/20/8件）と、
  error蓄積にdebug追随がない滞留兆候
- 同一異常fingerprintは1時間抑制し、再起動後も保持
- 通知は開発者Bot名義でoperation（library系はlibrary_debug、
  debug滞留はdebug）へ。手動送信は使わない
