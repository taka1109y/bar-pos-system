# 予備機（bar-pos-standby）の手引き（オーナー向け）

メイン機のレジが止まったときに、予備の Raspberry Pi（予備機）で営業を続けるための仕組みの説明です。
予備機を新しく作る手順・スタッフ向けの紙の手順は、別の計画（③）で書きます。ここでは「入れたあとの使い方」を書きます。

このファイルの `MAIN_IP`・`STANDBY_IP`・`<export-user>` は見本の書き方です。本当の値は予備機の `/etc/bar-pos-standby/standby.conf` にだけ書きます（公開のリポジトリには書きません）。

コマンドはすべて予備機で、`sudo bar-pos-standby <名前>` の形で使います。

## 1 何をしているか

```
 メイン機（MAIN_IP）                          予備機（STANDBY_IP）
 ┌──────────────┐   毎分、DB と画像を写す    ┌──────────────────────────┐
 │ レジ（本番）  │ ───────────────────────▶ │ 写し（世代ごと）            │
 └──────────────┘   （tick）                │  ・毎時、戻せるか確認       │
        ▲                                    │  ・毎朝、店の外へ送る       │
        │ 3回続けて応答なし                   └─────────────┬────────────┘
        └─────────  Discord に通知  ◀───────────────────────┤
                                                            │ 店の人が切り替えページで
                                                            │ 暗証番号を入れる
                                                            ▼
                                          予備機が MAIN_IP を名乗り、レジを起動
```

- 毎分（tick）: メイン機のレジが生きているか見て、DB と画像の写しを取ります。
- 毎時30分（restore-check）: 最新の写しを確認用の DB に実際に戻して、戻せることを確かめます。本番中（予備機で営業中）は、営業中の DB に負担をかけないよう、この毎時の確認を止めます（毎日の店の外へのバックアップは続きます）。
- 毎朝7:30（offsite）: 最新の写しを店の外（restic）へ送ります。
- 切り替え（failover-run）: 店の人が切り替えページ（`http://STANDBY_IP:8080/`）で暗証番号を入れると始まります。メイン機がいないと確かめられないときは、何があっても切り替えません（同じ IP が2台にあると店が止まるため）。
- 起動時（boot）: 予備機が本番中に再起動したら、IP とレジを戻します。リンクが上がるのを待ってから、メイン機がいないと続けて2回確かめられたときだけ戻します（メイン機がいれば「ぶつかっています」と知らせます。確かめられなければ戻さず、毎分の見張りが3分後に知らせます）。

## 2 置き場所と権限

| 何 | 場所 | 権限 |
|---|---|---|
| コマンド | `/usr/local/sbin/bar-pos-standby` | 0755 root |
| 写し出しスクリプト（本番中の写し取りが自分の DB から写すのに使う） | `/usr/local/sbin/bar-pos-export` | 0755 root |
| コード | `/usr/local/lib/bar-pos-standby/barstandby/` | root が書ける・他は読むだけ |
| 設定のフォルダ | `/etc/bar-pos-standby` | 0750 root:barstandby（切り替えページが中の `standby.conf` を読むため） |
| 設定 | `/etc/bar-pos-standby/standby.conf` | 0640 root:barstandby（切り替えページが読む） |
| 秘密（Discord と見張りサービス） | `/etc/bar-pos-standby/secrets.conf` | 0600 root |
| 暗証番号（ハッシュだけ） | `/etc/bar-pos-standby/pin.json` | 0600 root |
| 店の外のバックアップの設定 | `/etc/bar-pos-standby/offsite.env` | 0600 root |
| restic のパスワード | `/etc/bar-pos-standby/restic-password` | 0600 root |
| SSH の鍵のフォルダ | `/etc/bar-pos-standby/ssh` | 0700 root |
| SSH の鍵 | `/etc/bar-pos-standby/ssh/id_ed25519` | 0600 root |
| メイン機のホスト鍵 | `/etc/bar-pos-standby/ssh/known_hosts` | 0644 root（他の人が書けないこと） |
| 写し・画像・状態 | `/var/lib/bar-pos-standby/{snapshots,incoming,uploads,state}` | root |
| sudoers | `/etc/sudoers.d/bar-pos-standby-web` | 0440 root |

切り替えページは `barstandby` というログインできないユーザーで動き、秘密のファイルは読めません。切り替えページが root の処理を呼ぶときは、sudoers の1行（`root-probe` と `root-failover` だけ）を通ります。

設定（`standby.conf`）の `db_container`・`db_user`・`db_name` は、既定のまま（見本の `standby.conf.example` のとおり）にしてください。本番中の写し取りは、写し出しスクリプト（`/usr/local/sbin/bar-pos-export`）が自分の既定の値で予備機の DB から写します。ここだけ変えると、切り替えで戻す DB と本番中に写す DB が食い違い、本番中の写しが取れなくなるか、別の DB を写します。

### 安全の確かめ

予備機を作ったとき・直したときに、次を確かめます。

1. `sudo -l -U barstandby` を見て、許されているのが sudoers の1行（`root-probe` と `root-failover`）だけであること。
2. `sudo -V` や `/etc/sudoers` で、`env_reset` が有効で、`env_keep` に `BARPOS_*`・`PYTHON*` が入っていないこと。
3. メイン機の sshd の `AcceptEnv` が `LANG LC_*` だけであること（写し出しの受け口が環境変数で動かされないように）。
4. 予備機が途中で切った DB の書き出しのあと、メイン機の postgres に `pg_dump` が残っていないこと。メイン機で `pg_stat_activity` を見ます（計画③の試験で確かめます）。

   ```
   docker exec bar-pos-postgres psql -U bar -d bardb -c "SELECT pid, state, query_start, left(query, 40) FROM pg_stat_activity WHERE (query ILIKE '%pg_dump%' OR application_name = 'pg_dump') AND pid <> pg_backend_pid();"
   ```

### 毎時の「戻せるか」の確認について

確認は、権限を絞った DB ユーザー（既定 `barstandby_check`・パスワードなし・コンテナの中のソケットだけ）で戻します。POS に拡張・関数・トリガを足すと、この確認が失敗することがあります（そのときは通知が出ます）。その場合は、足した機能に必要な権限を確認用ユーザーに合わせて見直します。

## 3 通知の一覧

Discord に出る文面です。「念押し」は、直らないあいだ同じ知らせを繰り返す間隔、「メンション」は設定した相手を呼び出すかどうかです。

| 場面 | 文面 | 念押し | メンション |
|---|---|---|---|
| メイン機が止まった | `メイン機のレジが止まっています（{since} から）。店では手順書を見て、切り替えページを開いてください。` | 60分ごと（`メイン機のレジはまだ止まっています（{since} から）。`） | 付ける |
| メイン機が戻った | `メイン機のレジが戻りました（{now}）。` | — | — |
| 写し取りの失敗 | `予備機への写し取りが {since} から失敗しています。` | 60分ごと（同じ文） | — |
| 写し取りが戻った | `予備機への写し取りが戻りました。` | — | — |
| 戻せる確認の失敗 | `予備機の写しを戻す確認に失敗しました（{now}）。` | — | — |
| 戻せる確認が通った | `予備機の写しを戻す確認が通りました。` | — | — |
| 店の外へのバックアップの失敗 | `店の外へのバックアップに失敗しました（{now}）。` | — | — |
| 店の外へのバックアップが戻った | `店の外へのバックアップが戻りました。` | — | — |
| ディスクの空きが少ない | `{machine}のディスクの空きが少なくなっています（残り {pct}%）。`（machine は `メイン機`／`予備機`） | 24時間ごと | — |
| ディスクの空きが戻った | `{machine}のディスクの空きが戻りました。` | — | — |
| SD カードの異常 | `予備機の SD カードに異常が出ています（{now}）。予備機の交換を検討してください。` | 24時間ごと | — |
| IP のぶつかり | `店内で IP アドレスがぶつかっています（{which}）。オーナーに連絡してください。`（which は `予備機の IP`／`メイン機の IP`） | 60分ごと | 付ける |
| IP のぶつかりが解消 | `IP アドレスのぶつかりが解消しました。` | — | — |
| 予備機で営業中なのに、予備機がメイン機の IP を持っていない（3回続いたとき） | `予備機で営業中ですが、予備機がメイン機の IP を持っていません（店の端末がレジにつながりません）。メイン機が LAN から外れていることを確かめてから、予備機の電源を抜いて挿し直してください。` | 60分ごと（同じ文） | 付ける |
| 予備機がメイン機の IP を持った | `予備機がメイン機の IP を持ちました（店の端末がレジにつながります）。` | — | — |
| 待機中なのに、予備機がメイン機の IP を持ったまま（切り替えの最中を除いて3回続いたとき） | `予備機は待機中ですが、メイン機の IP を持ったままです（メイン機とぶつかります）。オーナーは手順書の「切り替えが失敗したとき」を見て外してください。` | 60分ごと（同じ文） | 付ける |
| 予備機がメイン機の IP を外した | `予備機がメイン機の IP を外しました。` | — | — |
| アプリの版が違う | `予備機のアプリの版がメイン機と違います。デプロイの手順に沿って予備機も更新してください。` | 24時間ごと | — |
| 版が同じに戻った | `予備機のアプリの版がメイン機と同じに戻りました。` | — | — |
| PostgreSQL が古い | `予備機の PostgreSQL がメイン機より古いため、写しを戻せない可能性があります。` | 24時間ごと | — |
| PostgreSQL の問題が解消 | `予備機の PostgreSQL の版の問題が解消しました。` | — | — |
| 切り替えが終わった | `予備機に切り替えました（写しの時刻 {snapshot_at}）。抜いたメイン機は、つながずにそのまま置いておいてください。` | — | 付ける |
| 切り替えの失敗 | `予備機への切り替えに失敗しました（{step_label}）。オーナーに連絡してください。` | — | 付ける |
| 本番中の再起動のあと、復帰の途中で失敗した | `予備機を再起動しましたが、レジを戻せませんでした。オーナーに連絡してください。` | — | 付ける |
| 切り替えページで暗証番号のまちがいが続き、締め出しが始まった | `切り替えページで暗証番号のまちがいが続いたため、{until} まで切り替えを受け付けません。店の人が入れたものでなければ、店の LAN に知らない端末がつながっていないか確かめてください。` | — | 付ける |
| 予備機で営業中 | `予備機で営業中です（{since} に切り替え）。メイン機を戻す作業が残っています。` | 24時間ごと（初回は送らない） | — |
| 待機へ戻した | `予備機を待機に戻しました。` | — | — |

切り替えの完了と失敗、本番中の再起動のあとの復帰の失敗、暗証番号の締め出しは、一時停止中でも必ず送ります。

## 4 通知を一時停止する

メイン機のデプロイ・再起動の前は、メイン機が一時的に止まって誤報が出ます。先に止めておきます。

```
sudo bar-pos-standby pause 60     # 60分だけ止める（1〜1440分）
sudo bar-pos-standby resume       # 作業が終わったらすぐ再開
```

止めているあいだも、見張りと写し取りは動いています。切り替えの完了・失敗と、本番中の再起動のあとの復帰の失敗の通知だけは止まりません。

## 5 状態を見る

```
sudo bar-pos-standby status         # 今の状態（JSON）
sudo bar-pos-standby check-config   # 設定がそろっているか
```

`check-config` は項目ごとに `OK` か `NG（理由）` だけを出します（URL・鍵・パスワード・IP の値は出ません）。1つでも NG なら終了コード 1 です。見るのは、設定ファイル・秘密ファイルの権限・Discord・見張りサービス・暗証番号・店の外のバックアップの設定・SSH の鍵・メイン機のホスト鍵です。

暗証番号を決める・変えるとき:

```
sudo bar-pos-standby set-pin     # 4〜8桁の数字を2回聞かれる（画面には出ません）
```

暗証番号は6〜8桁を勧めます（4桁は当てられやすいため）。切り替えページは、メイン機が動いている・いるかもしれないあいだは、暗証番号を照合も数えもしません（間違えていても「暗証番号が違います」とは出ません）。メイン機がいないと確かめられたときだけ照合し、5回続けて間違えると5分間は受け付けません。締め出しが始まると、Discord にメンション付きで知らせます（節3）。急ぐときは、予備機で root になって失敗の記録のファイルを消すと、すぐに解けます（`standby.conf` の `data_dir` を変えていなければ、場所は次のとおりです）。

```
sudo rm /var/lib/bar-pos-standby/state/pin_failures.json
```

### 切り替えが失敗したとき

切り替えが失敗したら、IP とレジは巻き戻されます。それでも IP が予備機に残っていたら、外します。**外す前に必ず** `sudo bar-pos-standby status` を見て、`mode` が `standby`（本番中ではない）で、かつ `failover_running` が `false`（切り替えが走っていない）ことを確かめてください。本番中（`active`）に外すと営業中のレジにつながらなくなります。切り替えのやり直しが走っている最中は、IP を名乗ったあとでも `mode` は `standby` のままなので、`failover_running` も見ます。

```
sudo bar-pos-standby status
ip -o -4 addr show dev eth0
sudo ip addr del MAIN_IP/24 dev eth0     # MAIN_IP が表示され、status の mode が standby かつ failover_running が false のときだけ
```

`eth0` と `/24` は、`standby.conf` の `interface`・`prefix_len` に合わせます。

巻き戻しは、先に IP を外し、そのあとレジ（server・client）を止めます。巻き戻しの途中で止められると、レジが動いたまま残ることがあります。確かめて、残っていたら止めます。**止めるのは、`sudo bar-pos-standby status` で `mode` が `standby`、かつ `failover_running` が `false` のときだけです。** 本番中（`mode` が `active`）に止めると、予備機で営業中のレジが止まります。切り替えの最中（`failover_running` が `true`）に止めると、その切り替えが失敗します。（`/opt/bar-pos-system` は `standby.conf` の `repo_dir`、`bar-pos-system` は `compose_project`）。

```
docker compose -p bar-pos-system --project-directory /opt/bar-pos-system ps
docker compose -p bar-pos-system --project-directory /opt/bar-pos-system stop server client
```

切り替えページの「前回の切り替えは失敗しました」の表示は `/run` にあるので、予備機を再起動すると消えます。

### 予備機で営業中に再起動して戻らないとき

予備機で営業中（本番中）に予備機が再起動すると、起動のときに `MAIN_IP` とレジを自動で戻します。メイン機が LAN にいるとき・いるか確かめられないときは戻しません。戻らないと「予備機で営業中ですが、予備機がメイン機の IP を持っていません…」（3分続いたとき）か「予備機を再起動しましたが、レジを戻せませんでした…」の通知が出ます。次の順に確かめます。

1. `sudo bar-pos-standby status` を見て、`mode` が `active`（本番中）であることを確かめます。
2. `ip -o -4 addr show` を見て、`MAIN_IP` が無いことを確かめます（あれば IP は戻っています。レジ画面が開けるかを見ます）。
3. メイン機が LAN から外れている（LAN ケーブルか電源が抜けている）ことを確かめます。メイン機が `MAIN_IP` のまま LAN にいると、戻したときに IP がぶつかります。
4. `sudo bar-pos-standby boot` を実行するか、予備機の電源を抜いて挿し直します。どちらも、メイン機がいないと確かめてから IP とレジを戻します。

```
sudo bar-pos-standby status
ip -o -4 addr show
sudo bar-pos-standby boot
```

`boot` は最後に `起動時の復帰: restored`（戻した）・`conflict`（メイン機がまだ LAN にいる）・`unknown`（メイン機がいるか確かめられなかった）のどれかを出します。`restored` 以外なら、メイン機が外れていることをもう一度確かめてからやり直します。途中で失敗すると `起動時の復帰に失敗しました（…）` と出て、通知も届きます。

## 6 世代から戻す（誤操作の前の状態へ）

店の外ではなく、予備機の中の世代から戻します。誤ってデータを消したときなどに、その直前の写しへ戻す方法です。メイン機の DB を書き換えるので、デプロイ条件（営業時間外・バックアップとリストアの確認・ロールバック手順の承認・1コマンドずつ承認）に従います。

作業の前に通知を止めます（終わったら再開）。

```
sudo bar-pos-standby pause 60
```

1. 予備機で写しを選びます。写しのフォルダは root だけが読めるので `sudo` を付けます。名前は時刻順です。

   ```
   sudo ls -l /var/lib/bar-pos-standby/snapshots/
   ```

2. 選んだ写しを、自分のホームへ写します。`sudo scp` は使えません（root の鍵は写し出し専用に絞ってあり、メイン機の管理ユーザーとしては入れません）。

   ```
   sudo install -m 0600 -o "$USER" /var/lib/bar-pos-standby/snapshots/<選んだ写し> ~/restore.dump
   scp ~/restore.dump <admin-user>@MAIN_IP:/tmp/restore.dump
   ```

3. メイン機で、アプリを止めてから `pg_restore` で戻します（事前に現在の DB のバックアップを取ること）。コマンドの細部は計画③で実機に合わせて確かめます。

   ```
   docker compose stop server
   docker compose exec -T postgres pg_restore -U bar -d bardb --clean --if-exists < /tmp/restore.dump
   docker compose start server
   ```

4. 動作を確かめたら、予備機の `~/restore.dump` とメイン機の `/tmp/restore.dump` の両方を消します。通知を再開します。

   ```
   rm ~/restore.dump
   sudo bar-pos-standby resume
   ```

## 7 店の外のバックアップから戻す

メイン機も予備機も使えないときの最後の手段です。店の外（restic）に毎朝7:30の写しがあります。

**事前の準備**: restic の保存先・鍵・パスワードは、予備機のほかに、オーナーのパスワード管理（または封をした紙）にも控えておきます。予備機が壊れたときに、予備機の `/etc/bar-pos-standby/offsite.env` と `restic-password` は読めません。値そのものはこのファイルには書きません。

予備機が使えないときは、手元の PC に restic を入れ、その控えから環境変数を作って使います（`RESTIC_REPOSITORY` と `RESTIC_PASSWORD_FILE` またはパスワード、保存先の鍵の変数。名前は `offsite.env` と同じです）。

写しのファイル名は日ごとに違うので、先に名前を確かめます。

```
restic snapshots                         # 世代の一覧（id と日時）
restic ls <id>                           # その世代の中のファイル名を確かめる
restic restore <id> --target ./restore --include <確かめたファイルの道>
```

予備機がまだ動いていて自分で戻すだけなら、root で `set -a; . /etc/bar-pos-standby/offsite.env; set +a` と打てば、同じ変数を読み込めます。

取り出した DB の写しを、6 と同じ要領で `pg_restore` します。画像は `uploads` のフォルダごと戻せます。

## 8 メイン機へ戻す

予備機で営業を続けたあと、メイン機へ戻す流れです。**閉店後**にやります。順番を変えると、IP がぶつかる・データが抜けるので、必ずこの順で行います。実機で確かめる所は計画③で確かめます。

作業の前に通知を止めます（終わったら再開）。一時停止中は「予備機を待機に戻しました」は送られません。

```
sudo bar-pos-standby pause 120
```

1. 直した（または替えた）メイン機を、`MAIN_IP` ではない仮の IP（`MAIN_TEMP_IP`）で用意します。LAN につないでよいのは、仮の IP のときだけです。`MAIN_IP` のまま LAN につなぐと、予備機と IP がぶつかります。
2. 予備機の最新のデータ（DB と画像）を、仮の IP のメイン機へ移します。
   - DB: 予備機の写しの最新を使うか、予備機の DB から書き出します（6 の要領。移す先は `MAIN_TEMP_IP`）。営業が終わったあとの最新の状態を使ってください。
   - 画像: `/var/lib/bar-pos-standby/uploads` の中身を、メイン機の `uploads` に写します。
   - LAN で写せないときは、USB メモリで運んでもかまいません。
3. 予備機で、レジを止めて `MAIN_IP` を外します。`--yes` は「メイン機へ戻す準備ができた」ことの確認で、付けないと何もせず終了コード 2 で終わります。

   ```
   sudo bar-pos-standby demote --yes
   ```

   これがやるのは、レジの停止・`MAIN_IP` の解除・本番中の印の移動だけです。メイン機をつなぐ作業はしません。失敗したら理由が出ます。本番中の印は残るので、直してもう一度実行できます。
4. メイン機の IP を `MAIN_TEMP_IP` から `MAIN_IP` に直して起動し、レジが動くことを確かめます（手順3のあとにやってください。先にやると IP がぶつかります）。
5. 予備機で `sudo bar-pos-standby status` を見て、待機に戻っていること（`mode` が `standby`）と、写し取りが通っていること（`last_pull_ok_at` が新しいこと）を確かめます。最後に通知を再開します。

   ```
   sudo bar-pos-standby resume
   ```

注意:

- メイン機を作り直したときは、メイン機のホスト鍵が変わっています。予備機の `/etc/bar-pos-standby/ssh/known_hosts` を新しいホスト鍵に直してください。直さないと写し取りが止まり、「写し取りが失敗しています」の通知が出ます。`check-config` の「メイン機のホスト鍵」は `MAIN_IP` の行があるかだけを見ます。鍵が正しいかは、写し取りが通ること（`status` の `last_pull_ok_at` が新しいこと）で確かめます。
- メイン機を作り直した・替えたときは、ホスト鍵と一緒に、メイン機の写し出しの受け口も入れ直してください。入れ直すのは次の3つです。入れ直さないと、写し取りが止まり、5分後から「写し取りが失敗しています」の通知が出続けます（60分ごと）。
  - 写し出し用ユーザー（`<export-user>`）の `~/.ssh/authorized_keys` の1行（見本は `deploy/standby/main/authorized_keys.example`。予備機の公開鍵を入れます）
  - `/usr/local/sbin/bar-pos-export`（このリポジトリの `deploy/standby/main/bar-pos-export`。0755 root）
  - `/etc/sudoers.d/bar-pos-export`（見本は `deploy/standby/main/sudoers.example`。0440 root）
- 切り替え中は、開発機から `fetch-prod-snapshot.sh` を流さないでください。`MAIN_IP` を予備機が名乗っていて、ホスト鍵が違うため止まります。
