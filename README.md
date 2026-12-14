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

## 状態

最小実装済み。認証経路が401のため、常駐はまだ有効化していない。

- Gateway常駐、全channel直近50件リングバッファ
- メンション／返信だけ会話request化（全件LLM読解なし）
- hook workerが生成し、`resident.py reply`でinboxへ戻す
- READY後にVCへjoinし、self_muteでるるの傍に在席
- 返信はreply形式、`allowed_mentions.replied_user=false`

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

## 有効化条件

次のどちらかが必要。

1. surrogate交換がexec経路で実効し、`resident.py check`が200になる
2. るると同じ暗号化転送等の承認経路で0600 token fileを設置し、
   `DEVELOPER_BOT_TOKEN_FILE`を指定する

token実値をchat、file、log、環境変数へ直接書かない。

## 検証

```text
python3 -m unittest discover -s tests -v
python3 resident.py check
```
